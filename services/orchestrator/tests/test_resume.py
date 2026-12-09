"""Resume after an orchestrator restart: machines are rebuilt from the state + context persisted in M2."""

import asyncio

import pytest

from ivcommon.tracing import Tracer
from src import main
from src.machines.validate import ValidateContext, ValidateMachine, VState
from tests.fakes import FakeAgents

FIELDS = {"customer": "club organisers", "platform": "web", "core_features": "rsvp"}


@pytest.fixture
def fresh(monkeypatch):
    """A just-restarted orchestrator: no machines in memory, fake agents."""
    monkeypatch.setattr(main, "MACHINES", {})
    a = FakeAgents(fields=FIELDS)
    main.app.state.agents = a
    yield a
    main.app.state.agents = None


async def persisted_waiting_run() -> dict:
    """Run a real machine until it waits for an answer and return the row M2 would hold."""
    c = ValidateContext(run_id="run_r", user_id="u1", idea_text="Event tool for clubs")
    m = ValidateMachine(c, FakeAgents(fields=FIELDS), tracer=Tracer("run_r", send=False, echo=False))
    assert await m.run() == VState.WAITING_ANSWER
    return {"id": "run_r", "kind": "validate", "state": m.state.name, "context": m.context.model_dump(mode="json")}


async def test_waiting_run_is_restored_paused_and_can_be_answered(fresh):
    row = await persisted_waiting_run()
    m = await main._restore(row)
    assert m is not None and m.state == VState.WAITING_ANSWER and m.paused
    assert main.MACHINES["run_r"] is m and not main.TASKS  # waiting: rebuilt, not re-run
    assert m.context.questions and m.context.questions[0]["field"] == "scope"
    assert m.answer("q_scope", "one feature, web only")
    m.resume_to(VState.EVIDENCE)
    assert await m.run() == VState.DONE


async def test_run_cut_off_mid_step_is_resumed_from_that_step(fresh):
    row = await persisted_waiting_run()
    row["state"] = "EVIDENCE"  # the pod died while gathering evidence
    m = await main._restore(row)
    assert m is not None
    await asyncio.gather(*main.TASKS)
    assert m.state == VState.DONE and m.history[0] == "EVIDENCE"
    assert fresh.persisted[-1] == "DONE"


async def test_run_without_saved_context_fails_visibly(fresh):
    # created, but the pod died before the first transition saved a context: it cannot be rebuilt
    m = await main._restore({"id": "run_x", "kind": "validate", "state": "INTAKE", "context": {}})
    assert m is None and "run_x" not in main.MACHINES
    assert fresh.persisted == ["FAILED"]
    assert fresh.events[-1]["type"] == "error"  # ends the SSE stream and frees the gateway slot


async def test_finished_runs_are_not_restored(fresh):
    for state in ("DONE", "FAILED"):
        assert await main._restore({"id": "run_d", "kind": "validate", "state": state, "context": {}}) is None
    assert not main.MACHINES and not fresh.persisted


async def test_restore_twice_returns_the_same_machine(fresh):
    row = await persisted_waiting_run()
    first, second = await asyncio.gather(main._restore(row), main._restore(row))
    assert first is second


async def test_startup_sweep_survives_profile_outage_and_bad_rows(fresh, monkeypatch):
    async def down(path):
        raise RuntimeError("profile down")

    monkeypatch.setattr(main, "_profile_get", down)
    assert await main.resume_unfinished_runs() == 0

    good = await persisted_waiting_run()

    async def rows(path):
        return [{"id": "run_bad", "kind": "validate", "state": "NOT_A_STATE", "context": good["context"]}, good]

    monkeypatch.setattr(main, "_profile_get", rows)
    assert await main.resume_unfinished_runs() == 1 and "run_r" in main.MACHINES


async def test_a_resume_during_the_pausing_step_does_not_start_a_second_loop():
    """The answer endpoint sees WAITING_ANSWER as soon as the state is set, while the loop is still saving that step.
    Resuming then must not run the rest of the machine twice (it did: doubled searches and approval prompts)."""
    import enum

    from src.machines.base import StateMachine

    class S(enum.Enum):
        A = 1
        WAITING_ANSWER = 2
        B = 3
        DONE = 4

    calls: list[str] = []
    saving, release = asyncio.Event(), asyncio.Event()

    async def a() -> S:
        return S.WAITING_ANSWER

    async def b() -> S:
        calls.append("B")
        await asyncio.sleep(0.05)  # a real step waits on other services
        return S.DONE

    async def persist(state: str, _ctx) -> None:
        if state == "WAITING_ANSWER":
            saving.set()
            await release.wait()

    async def emit(*_):
        return None

    m = StateMachine(
        S.A,
        ValidateContext(run_id="r", user_id="u", idea_text="x"),
        {S.A: a, S.B: b},
        emit=emit,
        persist=persist,
        tracer=Tracer("r", send=False, echo=False),
    )
    first = asyncio.create_task(m.run())
    await saving.wait()  # the state is WAITING_ANSWER, the loop is still saving it
    assert m.paused
    m.resume_to(S.B)  # what /answer does
    second = asyncio.create_task(m.run())
    await asyncio.sleep(0)
    release.set()
    assert await first == S.DONE
    await second
    assert calls == ["B"]
