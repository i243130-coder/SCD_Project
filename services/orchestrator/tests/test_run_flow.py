"""Replay, budgets, challenge and what-if through the real API functions, and Discover's niche and hours rules."""

import importlib.util
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from ivcommon.schemas.core import Objection
from ivcommon.tracing import Tracer
from ivcommon.usage import add_usage
from src import main
from src.machines.discover import DiscoverContext, DiscoverMachine, DState
from src.machines.validate import ValidateContext, ValidateMachine, VState
from src.steps.budget_guard import BudgetGuard
from src.steps.calls import BudgetExceeded, call_agent
from tests.fakes import FakeAgents

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "replay_run.py"
OBJECTION = Objection(dimension="competition", text="Eventbrite already does this", evidence_ids=["card_0001#c0"])


def validate(a, **ctx):
    c = ValidateContext(run_id="run_f", user_id="u1", idea_text="Event tool for clubs", **ctx)
    return ValidateMachine(c, a, tracer=Tracer("run_f", send=False, echo=False))


def discover(a, **ctx):
    c = DiscoverContext(run_id="run_d", user_id="u1", **ctx)
    return DiscoverMachine(c, a, tracer=Tracer("run_d", send=False, echo=False))


async def replayed(m, tmp_path):
    spec = importlib.util.spec_from_file_location("replay_run", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    f = tmp_path / "t.jsonl"
    f.write_text("\n".join(r.model_dump_json() for r in m.tracer.records), encoding="utf-8")
    return await mod.replay(f)


# ------------------------------------------------------------------ replay
async def test_a_run_with_answers_approval_and_failures_replays_identically(tmp_path):
    fields = {"customer": "clubs", "platform": "web", "core_features": "rsvp"}
    a = FakeAgents(n_evidence=2, scout_adds=4, fields=fields, objections=[OBJECTION])
    m = validate(a)
    m.context.timeouts["scorer"] = 0.1
    a.fail_times = {"risk": 1}
    assert await m.run() == VState.WAITING_ANSWER
    m.answer("q_scope", "one core feature")
    m.resume_to(VState.EVIDENCE)
    assert await m.run() == VState.WAITING_APPROVAL
    await m.approve(True)
    assert await m.run() == VState.DONE
    res = await replayed(m, tmp_path)
    assert res["identical"], json.dumps(res, indent=1)
    assert res["replayed"]["verdict"] == m.context.verdict.verdict and res["replayed"]["score"] is not None


async def test_replay_notices_a_different_decision(tmp_path):
    m = validate(FakeAgents(), skip_clarify=True)
    await m.run()
    for r in m.tracer.records:
        if r.agent == "kb_search":
            r.output = "[]"
    assert not (await replayed(m, tmp_path))["identical"]


# ------------------------------------------------------------------ budget
async def test_approved_deep_search_stays_under_the_raised_limit_and_declined_is_not_cached():
    a = FakeAgents(n_evidence=2, scout_adds=4)
    m = validate(a, skip_clarify=True)
    assert await m.run() == VState.WAITING_APPROVAL  # nothing spent yet, but a deep search always asks
    await m.approve(True)
    assert m.state == VState.DEEP_SEARCH and not m.context.deep_search_done  # approving does not wait for the search
    assert await m.run() == VState.DONE
    b = m.guard.snapshot()
    assert 0.03 < b["cost_usd"] <= b["max_cost_usd"] and len(a.cache) == 1
    assert b["estimated_usd"] == b["cost_usd"]  # the fakes report no usage

    a2 = FakeAgents(n_evidence=2)
    m2 = validate(a2, skip_clarify=True)
    await m2.run()
    await m2.approve(False)
    assert await m2.run() == VState.DONE and a2.cache == {}


async def test_scoring_asks_again_when_the_limit_is_used_up_and_decline_abstains():
    a = FakeAgents()
    m = validate(a, skip_clarify=True)
    m.guard = BudgetGuard("validate", state={"cost_usd": 0.024})
    assert await m.run() == VState.WAITING_APPROVAL
    assert m.context.pending_approval["action"] == "scoring"
    await m.approve(False)
    assert await m.run() == VState.DONE
    assert a.score_calls == [] and a.cache == {} and m.context.verdict.verdict == "INSUFFICIENT_EVIDENCE"


async def test_measured_usage_replaces_the_estimate_and_every_cap_is_checked():
    guard, tr = BudgetGuard("validate"), Tracer("r", send=False, echo=False)

    async def emit(*_):
        pass

    async def llm():
        add_usage({"tokens_in": 900, "tokens_out": 100, "cost_usd": 0.0001})
        return "ok"

    kw = {"tracer": tr, "emit": emit, "kind": "llm_call", "guard": guard, "cost": 0.002}
    await call_agent("x", llm, **kw)
    assert guard.state.tokens == 1000 and guard.state.cost_usd == pytest.approx(0.0001)
    assert guard.state.estimated_usd == 0 and tr.records[0].tokens_in == 900
    guard.state.tokens = guard.state.budget.max_tokens
    with pytest.raises(BudgetExceeded, match="tokens"):
        await call_agent("x", llm, **kw)


# ------------------------------------------------------------------ challenge, what-if, start
@pytest.fixture
async def finished(monkeypatch):
    """A finished run whose verdict carries a Skeptic penalty, served by the API functions."""
    a = FakeAgents(objections=[OBJECTION])
    m = validate(a, skip_clarify=True)
    await m.run()

    async def previous(*_):
        return m.context.model_copy(deep=True)

    async def nothing(*_, **__):
        return None

    monkeypatch.setattr(main, "_previous", previous)
    monkeypatch.setattr(main, "_conversation", nothing)
    monkeypatch.setattr(main, "_create_run_row", nothing)
    monkeypatch.setattr(main, "MACHINES", {})
    main.app.state.agents = a
    yield a, m
    main.app.state.agents = None


async def test_challenge_keeps_the_skeptics_penalty(finished):
    a, m = finished
    a.supported = False
    risk = next(s for s in m.context.scores if s.dimension == "risk")
    body = main.Challenge(
        user_id="u1", version=1, dimension="risk", claim_text=risk.reason, evidence_ids=risk.evidence_ids
    )
    r = await main.challenge("idea_1", body)
    assert r["result"] == "removed"
    assert r["verdict"]["score"] == pytest.approx(m.context.verdict.score)  # was higher: the penalty got lost


@pytest.mark.parametrize("change", [{"claim_text": "NASA already bought this"}, {"evidence_ids": ["card_0005#c0"]}])
async def test_only_claims_on_the_card_can_be_challenged(finished, change):
    _, m = finished
    risk = next(s for s in m.context.scores if s.dimension == "risk")
    body = {"claim_text": risk.reason, "evidence_ids": risk.evidence_ids, **change}
    with pytest.raises(HTTPException) as e:
        await main.challenge("idea_1", main.Challenge(user_id="u1", version=1, dimension="risk", **body))
    assert e.value.status_code == 422


@pytest.mark.parametrize(
    "dim, change, apply",
    [
        ("feasibility", "Cut to one app feature", {}),
        ("competition", "Cut to one app feature", {}),
        (None, "add 2 hours/week (to 12) and raise demand_pain to 4", {"hours_per_week": 12}),
    ],
)
async def test_an_options_wording_only_reaches_its_own_scorer(finished, dim, change, apply):
    a, m = finished
    opt = {"change": change, "new_score": 75, "new_verdict": "GO", "new_stability": "STABLE", "apply": apply}
    v = m.context.verdict
    option = type(v).model_fields["what_would_make_go"].annotation.__args__[0](dimension=dim, **opt)
    m.context.verdict = v.model_copy(update={"what_would_make_go": [option]})
    res = await main.whatif_apply("idea_1", main.WhatIfApply(user_id="u1", from_version=1, option_index=0))
    c = main.MACHINES[res["run_id"]].context
    with_wording = {s for s in ("demand", "competition", "feasibility", "risk") if s not in c.scorer_texts}
    if dim == "feasibility":
        assert with_wording == set() and c.option_apply == {"effort_hours": 67}
    elif dim is None:  # several changes at once: every scorer re-runs with the new text
        assert with_wording == {"demand", "competition", "feasibility", "risk"} and c.option_apply == apply
    else:
        assert with_wording == {"competition"}
    for t in list(main.TASKS):
        await t


async def test_start_without_a_profile_says_so(monkeypatch):
    async def none(path):
        return None

    monkeypatch.setattr(main, "_profile_get", none)
    with pytest.raises(HTTPException) as e:
        await main.start_run(main.StartRun(kind="validate", user_id="u1", idea_text="x"))
    assert e.value.status_code == 409 and "profile" in e.value.detail


# ------------------------------------------------------------------ discover
async def test_unmatched_niche_uses_all_open_requests_and_says_so():
    a = FakeAgents()  # its cards contain no request
    m = discover(a, niche="beekeeping", count=2)
    assert await m.run() == DState.DONE
    assert (None, "beekeeping") in a.gap_calls and (None, None) in a.gap_calls
    assert m.context.results and m.context.widened
    assert "beekeeping" in m.context.notice and "other niches" in m.context.notice


async def test_with_no_open_requests_at_all_the_result_is_empty_and_says_why():
    a = FakeAgents()
    a.gap_niches = []
    m = discover(a, niche="beekeeping")
    assert await m.run() == DState.DONE
    assert m.context.results == [] and m.context.notice.startswith('No open requests about "beekeeping"')


async def test_a_request_found_among_all_gaps_needs_no_notice():
    a = FakeAgents()
    m = discover(a, niche="rsvp", count=1)
    await m.run()
    assert (None, "rsvp") in a.gap_calls and m.context.results and m.context.notice is None


async def test_when_the_chosen_requests_give_no_idea_all_requests_are_tried():
    a = FakeAgents()
    real = a.ideate

    async def ideate(payload):
        return await real(payload) if len(payload["gaps"]) > 1 else []

    a.ideate = ideate
    a.niches = lambda *_: _one_niche()
    m = discover(a, count=1)
    await m.run()
    assert m.context.widened and m.context.results and "other niches" in m.context.notice


async def _one_niche():
    return [{"id": "n1", "name": "Campus events", "status": "rising", "size": 40, "trend_slope": 0.1, "keywords": []}]


async def test_unmatched_niche_falls_back_to_requests_in_the_cards():
    a = FakeAgents()
    real = a.search

    async def search(*args, **kw):
        return [e.model_copy(update={"quote": "Hi. I wish hive checks were logged."}) for e in await real(*args, **kw)]

    a.search = search
    m = discover(a, niche="beekeeping", count=2)
    await m.run()
    assert m.context.gaps[0]["description"] == "I wish hive checks were logged." and m.context.results


async def test_ideas_beyond_the_students_hours_are_dropped():
    m = discover(FakeAgents(effort_hours=500), count=2)
    await m.run()
    assert m.context.results == [] and len(m.context.dropped) == 2 and "240" in m.context.notice


async def test_skeptic_gets_evidence_and_profile_and_its_failure_is_survived():
    a, seen = FakeAgents(), []

    async def skeptic(payload):
        seen.append(payload)
        raise ConnectionError("500")

    a.skeptic = skeptic
    m = discover(a, count=1)
    assert await m.run() == DState.DONE and m.context.results
    assert set(seen[0]["evidence"][0]) == {"id", "source", "name", "text"} and seen[0]["profile"]["skills"]


async def test_niche_data_reaches_the_validators():
    a, seen = FakeAgents(), []
    real = a.score

    async def score(scorer, payload, run_id):
        seen.append(payload["context"])
        return await real(scorer, payload, run_id)

    a.score = score
    m = validate(a, skip_clarify=True)
    m.context.idea_text = "Campus events RSVP"
    await m.run()
    assert seen[0]["niche"] == {"saturation": 0.0, "trend_slope": 0.1, "gaps": ["RSVP tracking is painful"]}
