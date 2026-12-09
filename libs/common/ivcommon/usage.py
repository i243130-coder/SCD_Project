"""LLM usage of one request or one agent call. LLMClient adds to the active collector; the internal middleware returns
it in a response header, and the orchestrator adds it to the run's budget and trace."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

USAGE_HEADER = "X-LLM-Usage"


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    measured: bool = False  # False: nobody reported usage, so the caller has to fall back on an estimate

    def as_dict(self) -> dict[str, Any]:
        return {"tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "cost_usd": self.cost_usd}


_current: ContextVar[Usage | None] = ContextVar("llm_usage", default=None)


@contextmanager
def collect_usage() -> Iterator[Usage]:
    u = Usage()
    token = _current.set(u)
    try:
        yield u
    finally:
        _current.reset(token)


def add_usage(data: dict[str, Any] | None) -> None:
    u = _current.get()
    if u is None or not isinstance(data, dict):
        return
    u.tokens_in += int(data.get("tokens_in") or 0)
    u.tokens_out += int(data.get("tokens_out") or 0)
    u.cost_usd += float(data.get("cost_usd") or 0.0)
    u.measured = True


def add_usage_header(value: str | None) -> None:
    if value:
        try:
            add_usage(json.loads(value))
        except (ValueError, TypeError):
            pass
