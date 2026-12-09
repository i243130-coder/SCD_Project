"""M3 Orchestrator API: starts Validate/Discover machines, resumes them on answers/approvals, runs what-if and
challenge. Machines live in memory while active; their state + context are persisted to M2 after every transition,
and after a restart they are rebuilt from M2 (at startup, and on demand for a run this pod does not hold)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, ValidationError

from ivcommon.config import get_settings
from ivcommon.health import health_router
from ivcommon.http import internal_headers
from ivcommon.internal import internal_app
from ivcommon.metrics import APPROVALS, metrics_router
from ivcommon.schemas.core import EvidenceItem

from .machines.discover import DiscoverContext, DiscoverMachine, DState
from .machines.validate import (
    ValidateContext,
    ValidateMachine,
    VState,
    accepted_objections,
    scorer_payload,
    scorer_text,
)
from .steps.agents import SCORER_DIMS, HttpAgents
from .steps.budget_guard import load_budget_config

log = logging.getLogger("orchestrator")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # resume runs cut off by a restart, in the background so the pod becomes ready without waiting on M2
    t = asyncio.create_task(resume_unfinished_runs()) if os.environ.get("RESUME_ON_STARTUP", "1") == "1" else None
    yield
    if t is not None and not t.done():
        t.cancel()


app = FastAPI(title="orchestrator (M3)", lifespan=lifespan)
internal_app(app)
app.include_router(health_router("orchestrator"))
app.include_router(metrics_router())

MACHINES: dict[str, ValidateMachine | DiscoverMachine] = {}
TASKS: set[asyncio.Task[Any]] = set()
DIM_TO_SCORER = {d: s for s, dims in SCORER_DIMS.items() for d in dims}


def agents() -> HttpAgents:
    if getattr(app.state, "agents", None) is None:
        import redis.asyncio as aioredis

        app.state.agents = HttpAgents(redis=aioredis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0")))
    return app.state.agents  # type: ignore[no-any-return]


class StartRun(BaseModel):
    kind: str = Field(pattern="^(validate|discover)$")
    user_id: str
    idea_text: str | None = Field(default=None, max_length=2000)
    idea_id: str | None = None
    version: int = Field(default=1, ge=1)  # of idea_id
    niche: str | None = Field(default=None, max_length=200)
    count: int = Field(default=8, ge=1, le=10)
    run_id: str | None = None


class Answer(BaseModel):
    question_id: str
    answer: str = Field(max_length=500)
    skip: bool = False


class Approve(BaseModel):
    approval_id: str | None = None
    approve: bool


class WhatIfApply(BaseModel):
    user_id: str
    from_version: int
    option_index: int | None = None
    change_text: str | None = Field(default=None, max_length=500)


class Challenge(BaseModel):
    user_id: str
    version: int
    dimension: str
    claim_text: str = Field(max_length=1000)
    evidence_ids: list[str]


async def _create_run_row(
    run_id: str, user_id: str, kind: str, budget: float, idea_id: str | None = None, version: int | None = None
) -> None:
    s = get_settings()
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(
            f"{s.profile_url}/runs",
            headers=internal_headers(run_id),
            json={
                "run_id": run_id,
                "user_id": user_id,
                "kind": kind,
                "budget_usd": budget,
                "idea_id": idea_id,
                "version": version,
            },
        )
        r.raise_for_status()


def _spawn(m: ValidateMachine | DiscoverMachine) -> None:
    t = asyncio.create_task(m.run())
    TASKS.add(t)
    t.add_done_callback(TASKS.discard)


def _budget(kind: str) -> float:
    return float(load_budget_config()["runs"][kind]["max_cost_usd"])


@app.post("/runs", status_code=202)
async def start_run(b: StartRun) -> dict[str, str]:
    if b.kind == "validate" and not b.idea_text:
        raise HTTPException(422, "idea_text required")
    try:
        profile = await _profile_get(f"/profiles/{b.user_id}")
    except httpx.HTTPError as e:
        raise HTTPException(502, "profile unavailable") from e
    if profile is None:
        raise HTTPException(409, "Save your profile first: the verdict depends on your skills and hours")
    run_id = b.run_id or f"run_{uuid.uuid4().hex[:10]}"
    await _create_run_row(run_id, b.user_id, b.kind, _budget(b.kind), b.idea_id)
    m: ValidateMachine | DiscoverMachine
    if b.kind == "validate":
        assert b.idea_text
        m = ValidateMachine(
            ValidateContext(
                run_id=run_id, user_id=b.user_id, idea_text=b.idea_text, idea_id=b.idea_id, version=b.version
            ),
            agents(),
        )
    else:
        m = DiscoverMachine(DiscoverContext(run_id=run_id, user_id=b.user_id, niche=b.niche, count=b.count), agents())
    MACHINES[run_id] = m
    _spawn(m)
    return {"run_id": run_id}


_RESTORE_LOCK = asyncio.Lock()


async def _restore(row: dict[str, Any]) -> ValidateMachine | DiscoverMachine | None:
    """Rebuild a machine from the state + context persisted in M2 (after a pod restart). A waiting run is rebuilt and
    stays paused; a run cut off mid-step continues from that step. Finished runs return None. A run whose context was
    never saved (the pod died before its first transition) cannot be rebuilt, so it is failed visibly."""
    rid, state = str(row["id"]), str(row["state"])
    if state in ("DONE", "FAILED"):
        return None
    async with _RESTORE_LOCK:
        if rid in MACHINES:
            return MACHINES[rid]
        m: ValidateMachine | DiscoverMachine
        try:
            if row["kind"] == "discover":
                m = DiscoverMachine(DiscoverContext.model_validate(row["context"]), agents(), state=DState[state])
            else:  # validate and whatif runs both use the Validate machine
                m = ValidateMachine(ValidateContext.model_validate(row["context"]), agents(), state=VState[state])
        except (ValidationError, KeyError) as e:
            reason = "lost in an orchestrator restart before its first step; please start it again"
            await agents().persist_run(rid, "FAILED", {**(row.get("context") or {}), "error": reason})
            await agents().publish(
                rid,
                {"type": "error", "run_id": rid, "ts": datetime.now(UTC).isoformat(), "payload": {"error": reason}},
            )
            log.warning("run %s not resumable (%s): marked FAILED", rid, e.__class__.__name__)
            return None
        MACHINES[rid] = m
        if not m.paused:
            _spawn(m)
        log.info("resumed run %s in state %s", rid, state)
        return m


async def _profile_get(path: str) -> Any:
    s = get_settings()
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(f"{s.profile_url}{path}", headers=internal_headers())
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()


async def resume_unfinished_runs() -> int:
    """Startup: rebuild every unfinished run M2 knows about (the Deployment uses `Recreate`, so no other pod is
    still running them). Returns how many were resumed; a profile outage only logs (runs resume lazily later)."""
    try:
        rows = await _profile_get("/runs?active=true") or []
    except Exception as e:  # never let the startup sweep crash the pod
        log.warning("could not list unfinished runs: %s", e.__class__.__name__)
        return 0
    resumed = 0
    for r in rows:
        try:
            resumed += await _restore(r) is not None
        except Exception as e:  # one bad row must not stop the others
            log.warning("could not resume run %s: %s", r.get("id"), e.__class__.__name__)
    return resumed


async def _machine(run_id: str) -> ValidateMachine | DiscoverMachine:
    m = MACHINES.get(run_id)
    if m is None:  # not in memory: maybe this pod restarted -> rebuild from M2
        try:
            row = await _profile_get(f"/runs/{run_id}")
        except httpx.HTTPError as e:
            raise HTTPException(502, "profile unavailable") from e
        m = await _restore(row) if row else None
    if m is None:
        raise HTTPException(404, "run not active in this orchestrator")
    return m


@app.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    m = await _machine(run_id)
    c = m.context
    out: dict[str, Any] = {"run_id": run_id, "state": m.state.name, "history": m.history, "budget": m.guard.snapshot()}
    if isinstance(c, ValidateContext):
        out |= {
            "idea_id": c.idea_id,
            "version": c.version,
            "questions": c.questions,
            "pending_approval": c.pending_approval,
            "error": c.error,
            "cache_hit": c.cache_hit,
            "verdict": c.verdict.model_dump(mode="json") if c.verdict and m.done else None,
            "objections": c.objections,
        }
    else:
        out |= {
            "round": c.round,
            "dropped": c.dropped,
            "notice": c.notice,
            "pending_approval": c.pending_approval,
            "error": c.error,
            "results": c.results if m.done else [],
        }
    return out


@app.post("/runs/{run_id}/answer")
async def answer(run_id: str, b: Answer) -> dict[str, Any]:
    m = await _machine(run_id)
    if not isinstance(m, ValidateMachine) or m.state != VState.WAITING_ANSWER:
        raise HTTPException(409, "run is not waiting for an answer")
    complete = True if b.skip else m.answer(b.question_id, b.answer)
    if b.skip:
        m.proceed_with_assumptions()
        _spawn(m)
    elif complete:
        m.resume_to(VState.EVIDENCE)
        _spawn(m)
    return {"accepted": True, "resumed": complete}


@app.post("/runs/{run_id}/approve")
async def approve(run_id: str, b: Approve) -> dict[str, Any]:
    m = await _machine(run_id)
    if m.state not in (VState.WAITING_APPROVAL, DState.WAITING_APPROVAL):
        raise HTTPException(409, "run is not waiting for approval")
    APPROVALS.labels("approved" if b.approve else "declined").inc()
    await _record_approval(run_id, m.context.pending_approval or {}, b.approve)
    await m.approve(b.approve)
    _spawn(m)
    return {"accepted": True}


async def _previous(idea_id: str, version: int) -> ValidateContext:
    """The finished run behind an idea version, from M2 (so it survives restarts and covers Discover results)."""
    row = await _profile_get(f"/ideas/{idea_id}/versions/{version}/run")
    ctx = ValidateContext.model_validate(row["context"]) if row else None
    if ctx is None or ctx.verdict is None:
        raise HTTPException(409, "no finished validate run for this idea version; validate it first")
    return ctx


@app.post("/ideas/{idea_id}/whatif", status_code=202)
async def whatif_apply(idea_id: str, b: WhatIfApply) -> dict[str, Any]:
    prev = await _previous(idea_id, b.from_version)
    assert prev.verdict is not None
    dim: str | None = None
    apply: dict[str, float] = {}
    if b.option_index is not None:
        opts = prev.verdict.what_would_make_go
        if not 0 <= b.option_index < len(opts):
            raise HTTPException(422, "option_index out of range")
        opt = opts[b.option_index]
        change, dim, apply = opt.change, opt.dimension, opt.apply
    elif b.change_text:
        change = b.change_text
    else:
        raise HTTPException(422, "option_index or change_text required")
    if dim == "feasibility" and not apply:
        # "one core feature" is a number (two thirds of the work), not words for the effort estimate to read
        effort = next((s.extra.get("effort_hours") for s in prev.scores if s.dimension == "feasibility"), None)
        apply = {"effort_hours": round(effort * 2 / 3)} if effort else {}
    new_text = f"{prev.idea_text}\nChange applied: {change}"
    a = agents()
    version = await a.add_version(idea_id, new_text, change)
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    await _create_run_row(run_id, b.user_id, "whatif", _budget("whatif"), idea_id, version)
    # An option that is only a number (hours, scope) sends no wording to any scorer: the number is applied instead.
    # An option about one dimension reaches only that scorer. A free-text change, or an option that combines several
    # changes (dimension None), re-runs every scorer with the new text.
    only_number = bool(apply) and not re.search(r"\braise\b", change)
    affected = DIM_TO_SCORER.get(dim) if dim else None
    texts = {s: scorer_text(prev, s) for s in SCORER_DIMS if only_number or (affected and s != affected)}
    ctx = ValidateContext(
        run_id=run_id,
        user_id=b.user_id,
        kind="whatif",
        idea_text=new_text,
        idea_id=idea_id,
        version=version,
        change_applied=change,
        evidence=prev.evidence,
        n_sources=prev.n_sources,
        n_platforms=prev.n_platforms,
        prev_scores=prev.scores,
        prev_score_hashes=prev.score_hashes,
        scorer_texts=texts,
        option_apply={**prev.option_apply, **apply},
        niche=prev.niche,
    )
    m = ValidateMachine(ctx, a)
    MACHINES[run_id] = m
    _spawn(m)
    return {"run_id": run_id, "version": version, "change": change}


@app.post("/ideas/{idea_id}/challenge")
async def challenge(idea_id: str, b: Challenge) -> dict[str, Any]:
    """U8: the critic re-checks the claim; unsupported -> removed and that one scorer re-runs without it."""
    prev = await _previous(idea_id, b.version)
    scorer = DIM_TO_SCORER.get(b.dimension)
    card = next((s for s in prev.scores if s.dimension == b.dimension), None)
    if scorer is None or card is None:
        raise HTTPException(422, "unknown dimension")
    said, claim = " ".join(card.reason.split()), " ".join(b.claim_text.split())
    if len(claim) < 8 or claim not in said or not b.evidence_ids or not set(b.evidence_ids) <= set(card.evidence_ids):
        raise HTTPException(422, "only a claim on the verdict card can be challenged, with the evidence it cites")
    a = agents()
    check = (await a.check_claims([{"text": b.claim_text, "evidence_ids": b.evidence_ids}]))[0]
    turn: dict[str, Any] = {
        "type": "challenge",
        "dimension": b.dimension,
        "claim": b.claim_text,
        "evidence_ids": b.evidence_ids,
        "check": check,
    }
    if check["supported"]:
        turn["result"] = "defended"
        await _conversation(idea_id, turn)
        ev = [e.model_dump(mode="json") for e in prev.evidence if e.evidence_id in set(b.evidence_ids)]
        return {"result": "defended", "check": check, "evidence": ev}
    removed = set(b.evidence_ids)
    evidence: list[EvidenceItem] = [e for e in prev.evidence if e.evidence_id not in removed]
    new_scores = await a.score(scorer, scorer_payload(prev, scorer, evidence), f"challenge-{idea_id}")
    by_dim = {s.dimension: s for s in new_scores}
    scores = [by_dim.get(s.dimension, s) for s in prev.scores]
    n_sources, n_platforms = len({e.card_id for e in evidence}), len({e.source for e in evidence})
    vreq = {
        "idea_id": idea_id,
        "version": b.version,
        "run_id": f"challenge-{idea_id}-{b.version}",
        "scores": [s.model_dump(mode="json") for s in scores],
        "profile": prev.profile.model_dump() if prev.profile else None,
        "n_sources": n_sources,
        "n_platforms": n_platforms,
        "challenge_adjustments": accepted_objections(prev.objections),  # the Skeptic's penalties still count
    }
    verdict = await a.verdict(vreq)
    await a.save_verdict(verdict)
    prev.scores, prev.verdict, prev.evidence = scores, verdict, evidence
    prev.n_sources, prev.n_platforms = n_sources, n_platforms
    await a.persist_run(prev.run_id, "DONE", prev.model_dump(mode="json"))
    turn |= {"result": "removed", "new_verdict": verdict.verdict, "new_score": verdict.score}
    await _conversation(idea_id, turn)
    return {"result": "removed", "check": check, "verdict": verdict.model_dump(mode="json")}


async def _record_approval(run_id: str, pending: dict[str, Any], ok: bool) -> None:
    """One row in M2's `approvals` table per decision; losing it must not block the run."""
    url = f"{get_settings().profile_url}/approvals"
    body = {
        "run_id": run_id,
        "action": pending.get("action", "unknown"),
        "estimated_cost": pending.get("estimated_cost_usd", 0.0),
    }
    try:
        async with httpx.AsyncClient(timeout=5, headers=internal_headers(run_id)) as c:
            r = await c.post(url, json=body)
            r.raise_for_status()
            await c.post(f"{url}/{r.json()['id']}", json={"approve": ok})
    except httpx.HTTPError as e:
        log.warning("approval of %s not recorded: %s", run_id, e.__class__.__name__)


async def _conversation(idea_id: str, turn: dict[str, Any]) -> None:
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(f"{s.profile_url}/ideas/{idea_id}/conversation", json=turn, headers=internal_headers())
    except httpx.HTTPError:
        pass
