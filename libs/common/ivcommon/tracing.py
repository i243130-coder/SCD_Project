"""Trace emitter: JSON line to stdout + async POST to M13 /trace (best effort).

Outputs are stored in full, because a replay is driven by them; the stdout line is cut to MAX_TEXT characters."""

from __future__ import annotations

import itertools
import json
import os
import sys
from datetime import UTC, datetime
from typing import Any

import httpx

from ivcommon.config import get_settings
from ivcommon.http import internal_headers
from ivcommon.schemas.core import TraceRecord

MAX_TEXT = 4000


class Tracer:
    def __init__(self, run_id: str, *, send: bool = True, echo: bool | None = None, first_step: int = 1) -> None:
        """`first_step`: a service that adds records to another service's run starts far away from its step ids."""
        self.run_id = run_id
        self.echo = os.environ.get("TRACE_STDOUT", "1") == "1" if echo is None else echo
        self._ids = itertools.count(first_step)
        self.records: list[TraceRecord] = []
        self.send = send
        self._sent = 0

    def record(
        self, agent: str, kind: str, input: Any, output: Any, *, parent_step: int | None = None, **fields: Any
    ) -> TraceRecord:
        rec = TraceRecord(
            run_id=self.run_id,
            step_id=next(self._ids),
            parent_step=parent_step,
            agent=agent,
            kind=kind,  # type: ignore[arg-type]
            input=_s(input)[:MAX_TEXT],
            output=_s(output),
            ts=datetime.now(UTC),
            **fields,
        )
        self.records.append(rec)
        if self.echo:
            line = {**rec.model_dump(mode="json"), "output": rec.output[:MAX_TEXT]}
            sys.stdout.write(json.dumps({"trace": line}) + "\n")
        return rec

    async def flush(self) -> None:
        """Send the records written since the last flush (a run flushes at every pause and at its end).
        The batch is claimed before the request: Discover's child runs share one tracer and finish together, and two
        flushes waiting on the same request used to send the same records twice."""
        start = self._sent
        batch = self.records[start:]
        if not self.send or not batch:
            return
        self._sent = start + len(batch)
        url = f"{get_settings().agentops_url}/trace"
        try:
            async with httpx.AsyncClient() as c:
                body = [r.model_dump(mode="json") for r in batch]
                (await c.post(url, json=body, headers=internal_headers(self.run_id), timeout=10)).raise_for_status()
        except Exception:  # tracing must never break a run; the next flush sends this batch again
            if self._sent == start + len(batch):
                self._sent = start


def _s(v: Any) -> str:
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, default=str)
    except TypeError:
        return str(v)
