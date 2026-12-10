"""Replay a Validate or what-if run from its stored trace (R-G12): no network and no model.

    python scripts/replay_run.py --trace traces/run_90.jsonl

Drives the orchestrator's real state machine with agents whose answers come from the recorded outputs, repeats what
the user did (answers, skips, approvals), and compares the state decisions and the final verdict with the original.
Exit code 0: identical, 1: different, 2: the trace cannot be replayed (Discover run, or recorded before 2026-12-09)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orchestrator"))

from ivcommon.schemas.core import DimensionScore, EvidenceItem, Objection, StudentProfile, Verdict  # noqa: E402
from ivcommon.tracing import Tracer  # noqa: E402
from ivcommon.usage import add_usage  # noqa: E402
from src.machines.validate import ValidateContext, ValidateMachine  # noqa: E402


class CannotReplay(Exception):
    pass


class RecordedFailure(RuntimeError):
    pass


class ReplayAgents:
    """Answers every call with the next recorded output of that agent. The four knowledge-base searches run in
    parallel, so they are told apart by their recorded input."""

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.recs: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in records:
            if r["agent"] not in ("orchestrator", "user", "run_input") and r["output"] != "reused previous score":
                self.recs[r["agent"]].append(r)

    def _next(self, agent: str, starts: str = "") -> Any:
        rec = next((r for r in self.recs[agent] if r["input"].startswith(starts)), None)
        if rec is None:
            raise RecordedFailure(f"the trace has no more recorded outputs for {agent}")
        if rec["error"]:  # fail as often as the original did, then this record is used up
            rec["left"] = rec.get("left", rec["retries"] + 1) - 1
            if rec["left"] == 0:
                self.recs[agent].remove(rec)
            raise RecordedFailure(rec["error"])
        self.recs[agent].remove(rec)
        if not rec.get("cost_estimated_usd"):
            add_usage(rec)
        try:
            return json.loads(rec["output"])
        except ValueError:
            return rec["output"]

    async def input_rail(self, text: str) -> Any:
        return self._next("input_rail")

    async def get_profile(self, user_id: str) -> StudentProfile:
        return StudentProfile.model_validate(self._next("profile"))

    async def create_idea(self, *a: Any) -> Any:
        return self._next("create_idea")

    async def kb_snapshot_id(self) -> Any:
        return self._next("kb_snapshot")

    async def cache_get(self, key: str) -> Any:
        return self._next("verdict_cache")

    async def cache_put(self, *a: Any) -> None:
        return None

    async def extract_fields(self, text: str) -> Any:
        return self._next("extract_fields")

    async def estimate_effort(self, text: str, profile: StudentProfile) -> Any:
        return self._next("effort_estimate")

    async def whatif(self, payload: dict[str, Any]) -> Verdict:
        return Verdict.model_validate(self._next("clarify_whatif"))

    async def search(
        self, query: str, k: int = 10, filters: dict[str, Any] | None = None, relevant_to: str | None = None
    ) -> list[EvidenceItem]:
        group = (filters or {}).get("source") or "all platforms"
        return [EvidenceItem.model_validate(e) for e in self._next("kb_search", f"{group}: ")]

    async def scout(self, *a: Any) -> Any:
        return self._next("scout_on_demand")

    async def niches(self, *a: Any) -> Any:
        return self._next("analyst_niches")

    async def gaps(self, *a: Any) -> Any:
        return self._next("analyst_gaps")

    async def score(self, scorer: str, payload: Any, run_id: str) -> list[DimensionScore]:
        return [DimensionScore.model_validate(s) for s in self._next(f"{scorer}_scorer")]

    async def verdict(self, payload: Any) -> Verdict:
        return Verdict.model_validate(self._next("verdict_engine"))

    async def skeptic(self, payload: Any) -> list[Objection]:
        return [Objection.model_validate(o) for o in self._next("skeptic")]

    async def check_claims(self, claims: Any) -> Any:
        return self._next("critic_check")

    async def suggest_change(self, payload: Any) -> str:
        return str(self._next("suggest_change"))

    async def save_verdict(self, v: Any) -> None:
        return None

    async def persist_run(self, *a: Any) -> None:
        return None

    async def publish(self, *a: Any) -> None:
        return None


def outcome(records: list[dict[str, Any]]) -> dict[str, Any]:
    engine = [r for r in records if r["agent"] == "verdict_engine" and not r["error"]]
    last = json.loads(engine[-1]["output"]) if engine else {}
    return {
        "decisions": [f"{r['input']}->{r['output']}" for r in records if r["agent"] == "orchestrator"],
        "verdict": last.get("verdict"),
        "score": last.get("score"),
    }


async def replay(path: str | Path) -> dict[str, Any]:
    recs = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    start = [r for r in recs if r["agent"] == "run_input"]
    if len(start) != 1 or recs[0]["agent"] != "run_input":
        raise CannotReplay("not the trace of one Validate or what-if run with its recorded start")
    ctx = ValidateContext.model_validate(json.loads(start[0]["output"]))
    tracer = Tracer(f"{ctx.run_id}-replay", send=False, echo=False)
    m = ValidateMachine(ctx, ReplayAgents(recs), tracer=tracer)  # type: ignore[arg-type]
    user = [(r["input"], json.loads(r["output"])) for r in recs if r["agent"] == "user"]
    await m.run()
    while m.paused and user:
        action, data = user.pop(0)
        if action == "answer":
            if not m.answer(data["question_id"], data["answer"]):
                continue  # more answers follow
            m.resume_to(type(m.state).EVIDENCE)
        elif action == "skip":
            m.proceed_with_assumptions()
        else:
            await m.approve(data["approve"])
        await m.run()
    original = outcome(recs)
    replayed = outcome([r.model_dump(mode="json") for r in tracer.records])
    return {"original": original, "replayed": replayed, "identical": original == replayed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", required=True, help="the run's .jsonl file from the M13 trace store")
    try:
        res = asyncio.run(replay(ap.parse_args().trace))
    except CannotReplay as e:
        print(f"cannot replay: {e}")
        return 2
    print(json.dumps(res, indent=2))
    return 0 if res["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
