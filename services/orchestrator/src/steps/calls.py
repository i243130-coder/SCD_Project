"""call_agent: timeout + exponential back-off retries + trace record + live events for every agent call."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from ivcommon.metrics import LATENCY
from ivcommon.tracing import Tracer
from ivcommon.usage import Usage, collect_usage

from .budget_guard import BudgetGuard

T = TypeVar("T")


class AgentFailed(Exception):
    def __init__(self, name: str, attempts: int, last: BaseException | None) -> None:
        super().__init__(f"{name} failed after {attempts} attempts: {last!r}")
        self.name, self.attempts, self.last = name, attempts, last


class BudgetExceeded(AgentFailed):
    def __init__(self, name: str, caps: list[str]) -> None:
        Exception.__init__(self, f"{name} not called: the run's {' and '.join(caps)} budget is used up")
        self.name, self.attempts, self.last = name, 0, None


def _book(usage: Usage, cost: float, guard: BudgetGuard | None) -> dict[str, Any]:
    """Add the call to the budget: its measured usage, or the estimate if the service reported none."""
    estimated = 0.0 if usage.measured else cost
    if guard is not None:
        tokens = usage.tokens_in + usage.tokens_out
        guard.spend(cost_usd=usage.cost_usd + estimated, tokens=tokens, estimated_usd=estimated)
    return {**usage.as_dict(), "cost_estimated_usd": estimated}


async def call_agent[T](
    name: str,
    factory: Callable[[], Awaitable[T]],
    *,
    tracer: Tracer,
    emit: Callable[[str, dict[str, Any]], Awaitable[None]],
    timeout_s: float = 30.0,
    retries: int = 2,
    kind: str = "tool_call",
    input: Any = "",
    backoff_s: float = 0.2,
    guard: BudgetGuard | None = None,
    cost: float = 0.0,
) -> T:
    """`cost` is an estimate. With a guard, an LLM call that would break a cap is not made (BudgetExceeded)."""
    if guard is not None and kind == "llm_call" and (caps := guard.over(cost)):
        over = BudgetExceeded(name, caps)
        tracer.record(name, kind, input, "", error=str(over), tool=name)
        raise over
    await emit("agent_start", {"agent": name})
    last: BaseException | None = None
    usage = Usage()  # over all attempts
    t0 = time.perf_counter()
    for attempt in range(retries + 1):
        try:
            with collect_usage() as used:
                try:
                    result = await asyncio.wait_for(factory(), timeout=timeout_s)
                finally:
                    usage.tokens_in += used.tokens_in
                    usage.tokens_out += used.tokens_out
                    usage.cost_usd += used.cost_usd
                    usage.measured = usage.measured or used.measured
            ms = int((time.perf_counter() - t0) * 1000)
            LATENCY.labels(name).observe(ms / 1000)
            cache_hit = (
                bool(getattr(result, "cache_hit", False))
                if not isinstance(result, dict)
                else bool(result.get("cache_hit", False))
            )
            tracer.record(
                name,
                kind,
                input,
                _summ(result),
                latency_ms=ms,
                retries=attempt,
                cache_hit=cache_hit,
                tool=name,
                **_book(usage, cost, guard),
            )
            await emit(
                "tool_call",
                {
                    "agent": name,
                    "latency_ms": ms,
                    "retries": attempt,
                    "cache_hit": cache_hit,
                    "input": str(input)[:120],
                },
            )
            await emit("agent_end", {"agent": name, "ok": True})
            return result
        except (TimeoutError, ConnectionError, OSError) as e:
            last = e
        except Exception as e:  # httpx errors etc. are retried as well
            last = e
        if attempt < retries:
            await asyncio.sleep(backoff_s * (2**attempt))
    ms = int((time.perf_counter() - t0) * 1000)
    booked = _book(usage, cost, guard)
    tracer.record(name, kind, input, "", latency_ms=ms, retries=retries, error=repr(last), tool=name, **booked)
    await emit("agent_end", {"agent": name, "ok": False, "error": str(last)})
    raise AgentFailed(name, retries + 1, last)


def _summ(r: Any) -> Any:
    if hasattr(r, "model_dump"):
        return r.model_dump(mode="json")
    if isinstance(r, list):
        return [x.model_dump(mode="json") if hasattr(x, "model_dump") else x for x in r]
    return r
