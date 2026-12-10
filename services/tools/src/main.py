"""M5 Tool Layer: the single exit to the internet. POST /fetch.

allow-list -> page budget (per X-Run-Id) -> robots.txt -> cache -> rate limit -> fetch -> sanitise.
The hosted LLM and the model file also leave through this service: see egress.py.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from ivcommon.health import health_router
from ivcommon.internal import internal_app
from ivcommon.metrics import FETCH_BLOCKED, INJECTIONS, metrics_router
from ivcommon.tracing import Tracer

from .allowlist import is_allowed
from .connectors import headers_for, host_ok, total_timeout_s
from .egress import read_capped
from .egress import router as egress_router
from .ratelimit import TokenBucket
from .robots import RobotsCache
from .sanitiser import sanitise

USER_AGENT = os.environ.get("USER_AGENT", "IdeaValidatorStudentProject/1.0")
CACHE_TTL_S = int(os.environ.get("FETCH_CACHE_TTL_S", "21600"))
MAX_PAGES = int(os.environ.get("BUDGET_MAX_PAGES", "30"))
RATE = float(os.environ.get("DOMAIN_RATE_PER_S", "1.0"))
BURST = int(os.environ.get("DOMAIN_BURST", "5"))
MAX_BYTES = int(os.environ.get("FETCH_MAX_BYTES", str(32 * 1024 * 1024)))


class FetchRequest(BaseModel):
    url: str
    connector: str = "generic"
    params: dict[str, Any] = {}
    method: Literal["GET", "POST"] = "GET"
    json_body: dict[str, Any] | None = None
    # a scheduled scout asks "what is new since my cursor": an answer from the cache can be hours old and empty
    fresh: bool = False


class FetchResponse(BaseModel):
    status: int
    content: str
    injection_flags: list[str] = []
    from_cache: bool = False
    content_type: str = ""


app = FastAPI(title="tools (M5)")
internal_app(app)


def _redis() -> Any:
    if getattr(app.state, "redis", None) is None:
        import redis.asyncio as aioredis

        app.state.redis = aioredis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    return app.state.redis


def _http() -> httpx.AsyncClient:
    if getattr(app.state, "http", None) is None:
        app.state.http = httpx.AsyncClient(timeout=10, follow_redirects=False)
    return app.state.http


async def _raw_get(url: str) -> tuple[int, str]:
    async with _http().stream("GET", url, headers={"User-Agent": USER_AGENT}) as r:
        return r.status_code, (await read_capped(r, 512 * 1024)).decode(errors="replace")


def _robots() -> RobotsCache:
    if getattr(app.state, "robots", None) is None:
        app.state.robots = RobotsCache(_raw_get, USER_AGENT)
    return app.state.robots


async def _redis_ok() -> bool:
    return bool(await _redis().ping())


app.include_router(health_router("tools", {"redis": _redis_ok}))
app.include_router(metrics_router())
app.include_router(egress_router)
_inflight: dict[str, asyncio.Task[FetchResponse]] = {}


def _block(reason: str, detail: str) -> HTTPException:
    FETCH_BLOCKED.labels(reason).inc()
    return HTTPException(403, detail={"blocked": reason, "detail": detail})


@app.post("/fetch", response_model=FetchResponse)
async def fetch(req: FetchRequest, x_run_id: str | None = Header(default=None)) -> FetchResponse:
    if not is_allowed(req.url):
        raise _block("allowlist", f"domain not allow-listed: {req.url}")
    host = httpx.URL(req.url).host
    if not host_ok(req.connector, host):
        raise _block("connector", f"connector {req.connector} may not call {host}")
    r = _redis()
    if x_run_id:
        pages = await r.incr(f"pages:{x_run_id}")
        await r.expire(f"pages:{x_run_id}", 86400)
        if pages > MAX_PAGES:
            raise _block("budget", f"page budget {MAX_PAGES} exceeded for run {x_run_id}")
    if not await _robots().allowed(req.url):
        raise _block("robots", f"robots.txt disallows {req.url}")

    cache_key = "fetchcache:" + json.dumps([req.method, req.url, req.params, req.json_body], sort_keys=True)
    # One download per request key. It continues when the caller gives up, so a retry joins it or finds it in the cache
    # (the YC file can take longer than a scout waits).
    task = _inflight.get(cache_key) if not req.fresh else None
    if task is None or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.create_task(_download(req, host, cache_key))
        _inflight[cache_key] = task
        task.add_done_callback(lambda t: _forget(cache_key, t))
    out = await asyncio.shield(task)
    if out.injection_flags and x_run_id:
        trace_injection(x_run_id, req.url, out.injection_flags, out.from_cache)
    return out


_trace_tasks: set[asyncio.Task[None]] = set()


def trace_injection(run_id: str, url: str, flags: list[str], cached: bool) -> None:
    """The run's trace shows what the sanitiser did with instructions planted in a page (they reach the run as data).
    Step ids start from the clock so they do not collide with the orchestrator's."""
    tr = Tracer(run_id, first_step=10**9 + time.time_ns() // 1000 % 10**9)
    names = ", ".join(sorted(set(flags)))
    tr.record(
        "sanitiser",
        "decision",
        url,
        f"neutralised {len(flags)} instruction-like passage(s) ({names}); the page is passed on as data only",
        tool="fetch",
        cache_hit=cached,
    )
    t = asyncio.create_task(tr.flush())
    _trace_tasks.add(t)
    t.add_done_callback(_trace_tasks.discard)


def _forget(key: str, task: asyncio.Task[FetchResponse]) -> None:
    if _inflight.get(key) is task:
        del _inflight[key]
    if not task.cancelled():
        task.exception()  # mark as seen: the caller may be gone


async def _download(req: FetchRequest, host: str, cache_key: str) -> FetchResponse:
    r = _redis()
    cached = None if req.fresh else await r.get(cache_key)
    if cached:
        data = json.loads(cached)
        return FetchResponse(**data, from_cache=True)

    if not await TokenBucket(r, RATE, BURST).acquire(host):
        raise HTTPException(429, detail={"rate_limited": host}, headers={"Retry-After": "1"})

    try:
        async with (
            asyncio.timeout(total_timeout_s(req.connector)),
            _http().stream(
                req.method,
                req.url,
                params=req.params or None,
                json=req.json_body,
                headers=headers_for(req.connector, USER_AGENT),
            ) as resp,
        ):
            raw = await read_capped(resp, MAX_BYTES)
    except (httpx.TimeoutException, TimeoutError) as e:
        raise HTTPException(504, "upstream timeout") from e
    except httpx.TransportError as e:
        raise HTTPException(502, f"upstream error: {e.__class__.__name__}") from e

    ctype = resp.headers.get("content-type", "")
    clean = await asyncio.to_thread(
        sanitise, raw.decode(resp.encoding or "utf-8", "replace"), is_html="html" in ctype
    )  # keep the loop responsive
    if clean.flagged:
        INJECTIONS.labels("tools").inc(len(clean.injection_flags))
    out = FetchResponse(
        status=resp.status_code, content=clean.text, injection_flags=clean.injection_flags, content_type=ctype
    )
    if resp.status_code == 200:
        await r.set(cache_key, out.model_dump_json(exclude={"from_cache"}), ex=CACHE_TTL_S)
    return out


@app.post("/sanitise")
async def sanitise_endpoint(body: dict[str, str]) -> dict[str, Any]:
    res = sanitise(body.get("text", ""))
    return {"text": res.text, "injection_flags": res.injection_flags}
