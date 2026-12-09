"""Per-domain token bucket stored in Redis (works with redis.asyncio or fakeredis)."""

from __future__ import annotations

import time
from typing import Any


class TokenBucket:
    def __init__(self, redis: Any, rate_per_s: float, burst: int, prefix: str = "ratelimit:domain") -> None:
        self.r = redis
        self.rate = rate_per_s
        self.burst = burst
        self.prefix = prefix

    async def acquire(self, key: str, now: float | None = None) -> bool:
        # Read and write in one WATCH/MULTI transaction: without it, requests that arrive together all read the
        # same token count and all pass (12 concurrent fetches went through a burst of 5).
        from redis.exceptions import WatchError

        k = f"{self.prefix}:{key}"
        while True:
            t = time.time() if now is None else now
            async with self.r.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(k)
                    data = await pipe.hgetall(k)
                    tokens = float(data.get(b"tokens", data.get("tokens", self.burst)))
                    ts = float(data.get(b"ts", data.get("ts", t)))
                    tokens = min(self.burst, tokens + max(0.0, t - ts) * self.rate)
                    ok = tokens >= 1
                    if ok:
                        tokens -= 1
                    pipe.multi()
                    pipe.hset(k, mapping={"tokens": tokens, "ts": t})
                    pipe.expire(k, 3600)
                    await pipe.execute()
                    return ok
                except WatchError:
                    continue
