"""Setup shared by every service behind the gateway: `internal_app(app)`.

* If INTERNAL_TOKEN is set, a request without it (X-Internal-Token, or `Authorization: Bearer`) gets 401 (health, readiness and metrics stay open for the kubelet and
  Prometheus). Without INTERNAL_TOKEN (local development, tests) nothing is checked.
* The response carries the LLM usage of the request (see ivcommon.usage)."""

from __future__ import annotations

import hmac
import json
from typing import Any

from fastapi import FastAPI

from ivcommon.config import get_settings
from ivcommon.usage import USAGE_HEADER, collect_usage

OPEN_PATHS = ("/health", "/ready", "/metrics")


class InternalMiddleware:
    def __init__(self, app: Any, open_paths: tuple[str, ...] = ()) -> None:
        self.app, self.open_paths = app, OPEN_PATHS + open_paths

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        want = get_settings().internal_token
        if want and scope["path"] not in self.open_paths:
            h = dict(scope["headers"])
            got = h.get(b"x-internal-token") or h.get(b"authorization", b"").removeprefix(b"Bearer ")
            if not hmac.compare_digest(got, want.encode()):
                headers = [(b"content-type", b"application/json")]
                await send({"type": "http.response.start", "status": 401, "headers": headers})
                await send({"type": "http.response.body", "body": b'{"detail":"internal token required"}'})
                return
        with collect_usage() as usage:

            async def send_with_usage(message: Any) -> None:
                if message["type"] == "http.response.start":
                    value = json.dumps(usage.as_dict()).encode()
                    message["headers"] = [*message.get("headers", []), (USAGE_HEADER.lower().encode(), value)]
                await send(message)

            await self.app(scope, receive, send_with_usage)


def internal_app(app: FastAPI, open_paths: tuple[str, ...] = ()) -> None:
    app.add_middleware(InternalMiddleware, open_paths=open_paths)
