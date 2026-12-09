"""Validate workflow (Section 10.1) as an explicit state machine."""

from __future__ import annotations

import asyncio
import enum
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from ivcommon.cachekeys import cache_key
from ivcommon.metrics import APPROVALS, VERDICT_COST
from ivcommon.schemas.core import DimensionScore, EvidenceItem, StudentProfile, Verdict
from ivcommon.tracing import Tracer

from ..steps.agents import RUBRIC_SET_VERSION, RUBRIC_VERSIONS, SCORER_DIMS, Agents
from ..steps.budget_guard import BudgetGuard
from ..steps.calls import AgentFailed, call_agent
from ..steps.clarify import questions_that_matter
from .base import StateMachine

ENGINE_VERSION = "m11@v1"
WEIGHTS_VERSION = "w1"
# Evidence is searched once over everything and once per kind of platform. Otherwise the long Hacker News posts fill
# every result list and an idea with many competitors on GitHub still looks like it has one platform.
PLATFORM_GROUPS: tuple[list[str], ...] = ([], ["hackernews", "reddit"], ["github"], ["yc", "producthunt"])


COMMON = set("the and for with that this from your their which tool app web use help user new one into".split())
SATURATION = {"saturated": 1.0, "flat": 0.5, "rising": 0.0}


class VState(enum.Enum):
    INTAKE = "INTAKE"
    CLARIFY_CHECK = "CLARIFY_CHECK"
    WAITING_ANSWER = "WAITING_ANSWER"
    EVIDENCE = "EVIDENCE"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    DEEP_SEARCH = "DEEP_SEARCH"
    SCORING = "SCORING"
    VERDICT = "VERDICT"
    CHALLENGE = "CHALLENGE"
    STABILITY = "STABILITY"
    CARD = "CARD"
    DONE = "DONE"
    FAILED = "FAILED"


class ValidateContext(BaseModel):
    run_id: str
    user_id: str
    kind: str = "validate"  # validate | whatif
    idea_text: str = ""
    idea_id: str | None = None
    version: int = 1
    change_applied: str | None = None
    profile: StudentProfile | None = None
    questions: list[dict[str, str]] = []
    answers: dict[str, str] = {}
    assumptions: list[str] = []
    evidence: list[EvidenceItem] = []
    n_sources: int = 0
    n_platforms: int = 0
    deep_search_done: bool = False
    deep_search_declined: bool = False
    budget_declined: bool = False  # the user refused to go over budget: no more scoring calls
    can_ask: bool = True  # False inside Discover, where nobody can answer for one child run
    niche: dict[str, Any] | None = None  # M7: {saturation, trend_slope, gaps} of the closest niche; {} = none fits
    pending_approval: dict[str, Any] | None = None
    scores: list[DimensionScore] = []
    score_hashes: dict[str, str] = {}
    prev_scores: list[DimensionScore] = []
    prev_score_hashes: dict[str, str] = {}
    rerun_scorers: list[str] = []
    scorer_texts: dict[str, str] = {}  # what-if: unaffected scorers keep the previous version's text
    verdict: Verdict | None = None
    preliminary: Verdict | None = None
    objections: list[dict[str, Any]] = []
    cache_hit: bool = False
    error: str | None = None
    budget: dict[str, Any] = {}
    skip_clarify: bool = False
    kb_snapshot_id: str | None = None  # None = unknown: the verdict cache is not used
    option_apply: dict[str, float] = {}  # what-if: numbers the chosen option sets (hours_per_week, effort_hours)
    timeouts: dict[str, float] = {"scorer": 60.0, "search": 15.0, "default": 20.0, "scout": 90.0, "niche": 5.0}


def count_sources(evidence: list[EvidenceItem]) -> tuple[int, int]:
    """Independent sources = distinct cards (one card = one product/discussion); platforms = distinct sources."""
    return len({e.card_id for e in evidence}), len({e.source for e in evidence})


def scorer_input_hash(
    scorer: str, idea_text: str, evidence_ids: list[str], model: str = "scorer", student: Any = None
) -> str:
    """`student`: the profile and effort limit, for the feasibility scorer only (the others do not read them)."""
    rubrics = [RUBRIC_VERSIONS[d] for d in SCORER_DIMS[scorer]]
    raw = json.dumps([scorer, idea_text.strip().lower(), sorted(evidence_ids), rubrics, model, student], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def abstain(dim: str, reason: str) -> DimensionScore:
    return DimensionScore(
        dimension=dim,
        score=None,
        confidence=0.0,
        evidence_ids=[],
        reason=reason,  # type: ignore[arg-type]
        rubric_version=RUBRIC_VERSIONS[dim],
        model="none",
        abstained=True,
    )


CACHED_CONTEXT = (
    "evidence",
    "n_sources",
    "n_platforms",
    "scores",
    "score_hashes",
    "objections",
    "assumptions",
    "niche",
)


def words(text: str) -> set[str]:
    """Whole words, without a plural s, so "event" matches "events" but "art" does not match "startup"."""
    return {w.removesuffix("s") for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in COMMON}


def niche_match(niche: dict[str, Any], wanted: set[str]) -> int:
    return len(wanted & words(" ".join([niche.get("name", ""), *niche.get("keywords", [])])))


def scorer_text(c: ValidateContext, scorer: str) -> str:
    return c.scorer_texts.get(scorer, c.idea_text)


def scorer_payload(c: ValidateContext, scorer: str, evidence: list[EvidenceItem]) -> dict[str, Any]:
    return {
        "idea": {"text": scorer_text(c, scorer)[:2000]},
        "evidence": [e.model_dump(mode="json") for e in evidence],
        "profile": c.profile.model_dump() if c.profile else None,
        "context": {"option_apply": c.option_apply, "niche": c.niche or {}},
    }


def accepted_objections(objections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The score penalties (challenge_adjustments) for the objections the critic accepted."""
    counts = Counter(o["dimension"] for o in objections if o.get("supported"))
    return [{"dimension": d, "accepted_objections": k} for d, k in counts.items()]


def skeptic_evidence(evidence: list[EvidenceItem]) -> list[dict[str, str]]:
    return [
        {"id": e.evidence_id, "source": e.source, "name": e.quote.split("\n")[0][:80], "text": e.quote}
        for e in evidence
    ]


class ValidateMachine(StateMachine[VState, ValidateContext]):
    def __init__(
        self,
        ctx: ValidateContext,
        agents: Agents,
        *,
        tracer: Tracer | None = None,
        guard: BudgetGuard | None = None,
        state: VState = VState.INTAKE,
    ) -> None:
        self.agents = agents
        self.guard = guard or BudgetGuard(
            ctx.kind if ctx.kind in ("validate", "whatif") else "validate", state=ctx.budget or None
        )
        tracer = tracer or Tracer(ctx.run_id)
        transitions = {
            VState.INTAKE: self.intake,
            VState.CLARIFY_CHECK: self.clarify_check,
            VState.EVIDENCE: self.evidence,
            VState.DEEP_SEARCH: self.deep_search,
            VState.SCORING: self.scoring,
            VState.VERDICT: self.verdict_step,
            VState.CHALLENGE: self.challenge,
            VState.STABILITY: self.stability,
            VState.CARD: self.card,
        }
        super().__init__(state, ctx, transitions, emit=self._emit, persist=self._persist, tracer=tracer)

    # ----------------------------------------------------------------- plumbing
    async def _emit(self, type_: str, payload: dict[str, Any]) -> None:
        ev = {"type": type_, "run_id": self.context.run_id, "ts": datetime.now(UTC).isoformat(), "payload": payload}
        await self.agents.publish(self.context.run_id, ev)

    async def _persist(self, state: str, ctx: BaseModel) -> None:
        self.context.budget = self.guard.snapshot()
        await self.agents.persist_run(self.context.run_id, state, self.context.model_dump(mode="json"))

    async def _call(
        self,
        name: str,
        factory: Any,
        *,
        timeout: str = "default",
        input: Any = "",
        retries: int = 2,
        kind: str = "tool_call",
        cost: float = 0.0,
    ) -> Any:
        r = await call_agent(
            name,
            factory,
            tracer=self.tracer,
            emit=self._emit,
            input=input,
            retries=retries,
            timeout_s=self.context.timeouts.get(timeout, 20.0),
            kind=kind,
            guard=self.guard,
            cost=cost,
        )
        await self._emit("spend", self.guard.snapshot())
        return r

    def verdict_cache_key(self) -> str:
        assert self.context.profile is not None
        return cache_key(
            "verdict",
            idea_text=self.context.idea_text,
            profile_version=self.context.profile.profile_version,
            profile=self.context.profile.model_dump(exclude={"user_id", "profile_version"}),
            profile_weights_version=WEIGHTS_VERSION,
            rubric_set_version=RUBRIC_SET_VERSION,
            engine_version=ENGINE_VERSION,
            kb_snapshot_id=self.context.kb_snapshot_id,
        )

    # ----------------------------------------------------------------- states
    async def intake(self) -> VState:
        c = self.context
        start = {**c.model_dump(mode="json"), "budget": self.guard.snapshot()}
        self.tracer.record("run_input", "decision", c.kind, start)  # what scripts/replay_run.py starts from
        rail = await self._call("input_rail", lambda: self.agents.input_rail(c.idea_text), input=c.idea_text[:200])
        if rail["decision"] == "block":
            c.error = f"input blocked: {rail.get('reason', '')}"
            await self._emit("error", {"reason": c.error})
            return VState.FAILED
        if rail["decision"] == "sanitized":
            c.idea_text = rail["text"]
        c.profile = await self._call("profile", lambda: self.agents.get_profile(c.user_id))
        if c.kind == "whatif":
            # version N+1 already created; evidence carried over -> straight to SCORING (re-run only what changed)
            if "hours_per_week" in c.option_apply:
                c.profile = c.profile.model_copy(update={"hours_per_week": c.option_apply["hours_per_week"]})
                c.assumptions.append(f"this version assumes {c.option_apply['hours_per_week']:g} hours per week")
            return VState.SCORING
        if c.idea_id is None:
            idea = await self._call("create_idea", lambda: self.agents.create_idea(c.user_id, c.idea_text))
            c.idea_id, c.version = idea["id"], idea.get("version", 1)
        try:
            c.kb_snapshot_id = await self._call("kb_snapshot", self.agents.kb_snapshot_id, retries=0)
        except AgentFailed:
            c.kb_snapshot_id = None
        if await self._from_cache():
            return VState.DONE
        return VState.EVIDENCE if c.skip_clarify else VState.CLARIFY_CHECK

    async def _from_cache(self) -> bool:
        """The stored card for this exact idea text (answers included), profile and card set, if there is one."""
        c = self.context
        cached = None
        if c.kb_snapshot_id:
            cached = await self._call("verdict_cache", lambda: self.agents.cache_get(self.verdict_cache_key()))
        if cached:
            c.cache_hit = True
            mine = {"idea_id": c.idea_id, "version": c.version, "run_id": c.run_id}
            c.verdict = Verdict.model_validate({**cached["verdict"], **mine, "cache_hit": True})
            # the evidence and scores too, so what-if and challenge work on a cached verdict
            for k, val in ValidateContext.model_validate(
                {**cached["context"], "run_id": c.run_id, "user_id": c.user_id}
            ):
                if k in CACHED_CONTEXT:
                    setattr(c, k, val)
            await self._call("save_verdict", lambda: self.agents.save_verdict(c.verdict))  # type: ignore[arg-type]
            await self._emit("result", {"verdict": c.verdict.model_dump(mode="json"), "cache_hit": True})
            return True
        return False

    async def clarify_check(self) -> VState:
        c = self.context
        assert c.profile is not None
        try:
            fields = await self._call(
                "extract_fields",
                lambda: self.agents.extract_fields(c.idea_text),
                kind="llm_call",
                input=c.idea_text[:200],
                cost=0.0005,
            )
        except AgentFailed:
            return VState.EVIDENCE  # a verdict without questions is better than none
        fields.update({k.removeprefix("q_"): v for k, v in c.answers.items()})
        profile = c.profile

        async def estimate(text: str) -> float | None:
            try:
                hours = await self.agents.estimate_effort(text, profile)
            except Exception:  # an outage only means one question less
                hours = None
            self.tracer.record("effort_estimate", "tool_call", text, hours)
            return hours

        async def whatif(payload: dict[str, Any]) -> Verdict:
            v = await self.agents.whatif(payload)
            self.tracer.record("clarify_whatif", "tool_call", "", v.model_dump(mode="json"))
            return v

        qs = await questions_that_matter(c.idea_text, fields, profile, estimate, whatif)
        if not qs:
            return VState.EVIDENCE
        c.questions = qs
        for q in qs:
            await self._emit("question", q)
        return VState.WAITING_ANSWER

    def _user(self, action: str, **data: Any) -> None:
        """What the user did while the run waited; a replay repeats it."""
        self.tracer.record("user", "decision", action, data)

    def answer(self, question_id: str, answer: str) -> bool:
        """Record an answer; returns True when all questions are answered (the machine can resume)."""
        c = self.context
        self._user("answer", question_id=question_id, answer=answer)
        c.answers[question_id] = answer
        c.idea_text = f"{c.idea_text}\n{question_id.removeprefix('q_')}: {answer}"
        return all(q["id"] in c.answers for q in c.questions)

    def proceed_with_assumptions(self) -> None:
        c = self.context
        self._user("skip")
        for q in c.questions:
            if q["id"] not in c.answers:
                c.assumptions.append(f"{q['field']}: not answered; assumed a typical value")
        self.resume_to(VState.EVIDENCE)

    def _topic(self) -> str:
        """The scope and platform answers describe the project, not its topic ("one core feature" finds nothing)."""
        lines = self.context.idea_text.splitlines()
        return " ".join(x for x in lines if not x.startswith(("scope: ", "platform: ")))

    async def evidence(self) -> VState:
        c = self.context
        if c.answers and not c.deep_search_done and not c.deep_search_declined and await self._from_cache():
            return VState.DONE  # the answers are part of the idea text, so the first lookup could not find it
        topic = self._topic()
        results = await asyncio.gather(
            *(
                self._call(
                    "kb_search",
                    lambda g=g: self.agents.search(topic[:500], 10, {"source": g} if g else None, topic),
                    input=f"{g or 'all platforms'}: {topic[:300]}",
                    timeout="search",
                )
                for g in PLATFORM_GROUPS
            ),
            return_exceptions=True,
        )
        kb_down = all(isinstance(r, BaseException) for r in results)
        if kb_down:
            # degrade, but say why, and do not cache it: an outage is not a judgement of the idea
            c.assumptions.append("the knowledge base did not answer, so no evidence could be checked; please try again")
            c.kb_snapshot_id = None
        elif any(isinstance(r, BaseException) for r in results):
            c.assumptions.append("part of the knowledge base did not answer, so evidence may be missing; try again")
            c.kb_snapshot_id = None
        seen: dict[str, EvidenceItem] = {e.evidence_id: e for e in c.evidence}
        for r in results:
            if isinstance(r, BaseException):
                continue
            for e in r:
                seen.setdefault(e.evidence_id, e)
        c.evidence = list(seen.values())
        c.n_sources, c.n_platforms = count_sources(c.evidence)
        thin = c.n_sources < 3 or c.n_platforms < 2
        if thin and not kb_down and not c.deep_search_done and not c.deep_search_declined:
            return VState.WAITING_APPROVAL if await self._ask("deep_search") else VState.DEEP_SEARCH
        return VState.SCORING

    async def _ask(self, action: str) -> bool:
        """If the step would go over budget, ask the user to approve its stated cost."""
        c = self.context
        need = self.guard.check(action)
        if need is None:
            return False
        c.pending_approval = {
            "action": action,
            "estimated_cost_usd": need.estimated_cost_usd,
            "current_spend": need.current_spend,
            "budget_usd": need.budget_usd,
            "message": need.message,
        }
        APPROVALS.labels("requested").inc()
        await self._emit("approval_required", c.pending_approval)
        return True

    async def deep_search(self) -> VState:
        c = self.context
        try:
            await self._call(
                "scout_on_demand",
                lambda: self.agents.scout(self._topic(), c.run_id),
                cost=self.guard.estimate("deep_search"),
                timeout="scout",
                retries=0,
            )
        except AgentFailed:
            pass  # degrade: continue with what we have
        c.deep_search_done = True
        return VState.EVIDENCE

    async def approve(self, approve: bool) -> None:
        """Only records the decision; the machine does the work when it runs again."""
        c = self.context
        action = (c.pending_approval or {}).get("action", "deep_search")
        self._user("approve", approve=approve)
        c.pending_approval = None
        if approve:
            self.guard.allow_extra(self.guard.estimate(action))
        elif action == "deep_search":
            c.deep_search_declined = True
        else:
            c.budget_declined = True
        self.resume_to(VState.DEEP_SEARCH if approve and action == "deep_search" else VState.SCORING)

    async def _niche(self) -> dict[str, Any]:
        """M7's view of the market: the niche that shares most words with the idea (at least two)."""
        profile, wanted = self.context.profile, words(self._topic())
        assert profile is not None
        try:
            all_n = await self._call(
                "analyst_niches", lambda: self.agents.niches(profile, None), timeout="niche", retries=0
            )
            best = max(all_n, key=lambda n: niche_match(n, wanted), default=None)
            if best is None or niche_match(best, wanted) < 2:
                return {}
            gaps = await self._call("analyst_gaps", lambda: self.agents.gaps(best["id"]), timeout="niche", retries=0)
        except AgentFailed:
            return {}
        return {
            "saturation": SATURATION.get(best.get("status", "flat"), 0.5),
            "trend_slope": best.get("trend_slope", 0.0),
            "gaps": [g["description"] for g in gaps if wanted & words(g["description"])][:5],
        }

    async def scoring(self) -> VState:
        """4 scorers in parallel; re-run only what changed (scorer input hash)."""
        c = self.context
        if c.can_ask and not c.budget_declined and await self._ask("scoring"):
            return VState.WAITING_APPROVAL
        if c.niche is None:
            c.niche = await self._niche()
        ev_ids = [e.evidence_id for e in c.evidence]
        prev_by_dim = {s.dimension: s for s in c.prev_scores}

        async def one(scorer: str) -> list[DimensionScore]:
            text = scorer_text(c, scorer)
            student = None
            if scorer == "feasibility" and c.profile:
                student = [c.profile.model_dump(exclude={"user_id", "profile_version"}), c.option_apply]
            h = scorer_input_hash(scorer, text, ev_ids, student=student)
            c.score_hashes[scorer] = h
            if c.prev_score_hashes.get(scorer) == h and all(d in prev_by_dim for d in SCORER_DIMS[scorer]):
                reused = [prev_by_dim[d].model_copy(update={"cache_hit": True}) for d in SCORER_DIMS[scorer]]
                self.tracer.record(f"{scorer}_scorer", "tool_call", h, "reused previous score", cache_hit=True)
                await self._emit("tool_call", {"agent": f"{scorer}_scorer", "cache_hit": True, "latency_ms": 0})
                return reused
            if c.budget_declined:
                return [abstain(d, "not scored: you declined to go over the budget") for d in SCORER_DIMS[scorer]]
            c.rerun_scorers.append(scorer)
            payload = scorer_payload(c, scorer, c.evidence)
            try:
                return await self._call(
                    f"{scorer}_scorer",
                    lambda: self.agents.score(scorer, payload, c.run_id),  # type: ignore[no-any-return]
                    timeout="scorer",
                    input=h,
                    kind="llm_call",
                    cost=self.guard.estimate("scorer_call"),
                )
            except AgentFailed as e:
                return [abstain(d, f"{scorer} scorer failed: {e.last or e!r}") for d in SCORER_DIMS[scorer]]

        groups = await asyncio.gather(*(one(s) for s in SCORER_DIMS))
        c.scores = [s for g in groups for s in g]
        return VState.VERDICT

    def _verdict_payload(self, adjustments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        c = self.context
        assert c.profile is not None
        return {
            "idea_id": c.idea_id,
            "version": c.version,
            "run_id": c.run_id,
            "scores": [s.model_dump(mode="json") for s in c.scores],
            "profile": c.profile.model_dump(),
            "n_sources": c.n_sources,
            "n_platforms": c.n_platforms,
            "rubric_set_version": RUBRIC_SET_VERSION,
            "challenge_adjustments": adjustments or [],
        }

    async def verdict_step(self) -> VState:
        c = self.context
        c.preliminary = await self._call(
            "verdict_engine", lambda: self.agents.verdict(self._verdict_payload()), kind="decision"
        )
        c.verdict = c.preliminary
        # nothing to challenge if the engine could not score
        return VState.CHALLENGE if c.preliminary.score is not None else VState.STABILITY

    async def challenge(self) -> VState:
        c = self.context
        assert c.preliminary is not None
        payload = {
            "idea": {"text": c.idea_text},
            "scores": [s.model_dump(mode="json") for s in c.scores],
            "evidence": skeptic_evidence(c.evidence),
            "profile": c.profile.model_dump() if c.profile else None,
        }
        try:
            objections = await self._call("skeptic", lambda: self.agents.skeptic(payload), kind="llm_call", cost=0.001)
        except AgentFailed:
            objections = []
        if not objections:
            return VState.STABILITY
        claims = [{"text": o.text, "evidence_ids": o.evidence_ids} for o in objections]
        try:
            checks = await self._call("critic_check", lambda: self.agents.check_claims(claims))
        except AgentFailed:  # unchecked objections are discarded; the verdict stands
            return VState.STABILITY
        c.objections = []
        for o, chk in zip(objections, checks, strict=False):
            c.objections.append({**o.model_dump(), "supported": chk["supported"], "reason": chk.get("reason", "")})
        if adj := accepted_objections(c.objections):
            c.verdict = await self._call(
                "verdict_engine", lambda: self.agents.verdict(self._verdict_payload(adj)), kind="decision"
            )
        return VState.STABILITY

    async def stability(self) -> VState:
        """Sensitivity + what-if come from M11; M8 words the options concretely."""
        c = self.context
        assert c.verdict is not None
        worded = []
        for opt in c.verdict.what_would_make_go:
            try:
                text = await self._call(
                    "suggest_change",
                    lambda o=opt: self.agents.suggest_change(
                        {"idea": c.idea_text, "dimension": o.dimension, "delta": o.delta, "change": o.change}
                    ),
                    kind="llm_call",
                    retries=1,
                    cost=0.0005,
                )
            except AgentFailed:
                text = opt.change
            worded.append(opt.model_copy(update={"change": text}))
        c.verdict = c.verdict.model_copy(update={"what_would_make_go": worded})
        return VState.CARD

    async def card(self) -> VState:
        c = self.context
        assert c.verdict is not None
        if c.assumptions:
            c.verdict = c.verdict.model_copy(update={"missing": [*c.verdict.missing, *c.assumptions]})
        await self._call("save_verdict", lambda: self.agents.save_verdict(c.verdict))  # type: ignore[arg-type]
        # a what-if version depends on the version before it, so only plain validate runs are cached; a run the user cut
        # short is not cached either, or the next one would never offer the deep search again
        declined = c.deep_search_declined or c.budget_declined
        if c.kb_snapshot_id and c.kind == "validate" and not declined:
            entry = {
                "verdict": c.verdict.model_dump(mode="json"),
                "context": c.model_dump(mode="json", include=set(CACHED_CONTEXT)),
            }
            await self._call("verdict_cache_put", lambda: self.agents.cache_put(self.verdict_cache_key(), entry))
        VERDICT_COST.observe(self.guard.state.cost_usd)
        await self._emit(
            "result", {"verdict": c.verdict.model_dump(mode="json"), "cache_hit": False, "objections": c.objections}
        )
        return VState.DONE
