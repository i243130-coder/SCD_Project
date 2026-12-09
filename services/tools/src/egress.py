"""The two non-scraping ways out of the cluster, so M5 stays the only pod with a route to the internet:

* POST /llm/v1/chat/completions -> LLM_UPSTREAM_URL (the hosted model). Callers send the internal token where an OpenAI
  client puts its API key; M5 replaces it with the provider's key, which no other pod has.
* GET /model -> MODEL_URL (the GGUF release asset), streamed to the model-import Job.

Both targets come from the environment, never from the request, and neither touches the /fetch allow-list."""

from __future__ import annotations

import hmac
import json
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from ivcommon.config import get_settings

MAX_REQUEST = 256 * 1024
MAX_REPLY = 2 * 1024 * 1024
MAX_TOKENS = 4096
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", "40"))
# GitHub redirects release downloads to its own storage hosts
MODEL_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")

router = APIRouter()


def require_internal(x_internal_token: str | None, authorization: str | None) -> None:
    """Enforced whenever INTERNAL_TOKEN is set (always in the cluster)."""
    want = get_settings().internal_token
    got = x_internal_token or (authorization or "").removeprefix("Bearer ")
    if want and not hmac.compare_digest(got.encode(), want.encode()):
        raise HTTPException(401, "internal token required")


async def read_capped(resp: httpx.Response, limit: int) -> bytes:
    buf = bytearray()
    async for chunk in resp.aiter_bytes():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(502, f"upstream reply larger than {limit} bytes")
    return bytes(buf)


@router.post("/llm/v1/chat/completions")
async def chat(
    request: Request,
    x_internal_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> Response:
    require_internal(x_internal_token, authorization)
    base, key = os.environ.get("LLM_UPSTREAM_URL", ""), os.environ.get("LLM_API_KEY", "")
    if not base:
        raise HTTPException(503, "LLM_UPSTREAM_URL not configured")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_REQUEST:
            raise HTTPException(413, "LLM request too large")
    try:
        body: Any = json.loads(bytes(raw))
    except ValueError as e:
        raise HTTPException(422, "body must be JSON") from e
    if not isinstance(body, dict) or body.get("stream"):
        raise HTTPException(422, "body must be a JSON object without streaming")
    model = os.environ.get("HOSTED_MODEL", "")
    if model and body.get("model") != model:
        raise HTTPException(422, f"only {model} may be called")
    for k in ("max_tokens", "max_completion_tokens"):
        if isinstance(body.get(k), int) and body[k] > MAX_TOKENS:
            raise HTTPException(422, f"{k} above {MAX_TOKENS}")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with (
            httpx.AsyncClient(timeout=LLM_TIMEOUT_S, follow_redirects=False) as c,
            c.stream("POST", base.rstrip("/") + "/chat/completions", json=body, headers=headers) as r,
        ):
            content = await read_capped(r, MAX_REPLY)
    except httpx.TimeoutException as e:
        raise HTTPException(504, "LLM timeout") from e
    except httpx.TransportError as e:
        raise HTTPException(502, f"LLM error: {e.__class__.__name__}") from e
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("retry-after", "content-type")}
    return Response(content, r.status_code, headers=keep)


def _model_url_ok(url: httpx.URL) -> bool:
    return url.scheme == "https" and url.port in (None, 443) and url.host in MODEL_HOSTS


@router.get("/model")
async def model_file(
    x_internal_token: str | None = Header(default=None), authorization: str | None = Header(default=None)
) -> StreamingResponse:
    require_internal(x_internal_token, authorization)
    raw = os.environ.get("MODEL_URL", "")
    if not raw:
        raise HTTPException(503, "MODEL_URL not configured")
    url = httpx.URL(raw)
    c = httpx.AsyncClient(timeout=60, follow_redirects=False)
    try:
        for _ in range(4):
            if not _model_url_ok(url):
                raise HTTPException(403, f"model host not allowed: {url.host}")
            r = await c.send(c.build_request("GET", url), stream=True)
            if not r.is_redirect:
                break
            url = url.join(r.headers["location"])
            await r.aclose()
        if r.status_code != 200:
            raise HTTPException(502, f"model download answered {r.status_code}")
    except httpx.HTTPError as e:
        await c.aclose()
        raise HTTPException(502, f"model download failed: {e.__class__.__name__}") from e
    except HTTPException:
        await c.aclose()
        raise

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in r.aiter_raw(1 << 20):
                yield chunk
        finally:
            await r.aclose()
            await c.aclose()

    return StreamingResponse(body(), media_type="application/octet-stream")
