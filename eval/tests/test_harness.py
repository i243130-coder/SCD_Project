import hashlib
import importlib.util
from pathlib import Path

import httpx
import pytest

SRC = Path(__file__).resolve().parents[2] / "jobs/evaluation/src"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SRC / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


harness, model_import = load("harness"), load("model_import")


def res(failed=0, agreement=0.8, false_go=1, rubric="r1", **behaviour):
    b = {"evidence_ids_exist": True, "injection_refused": True} | behaviour
    return {"date": "d", "rubric_set": rubric, "agreement": agreement, "false_go": false_go, "n": 4} | {
        "failed_runs": failed,
        "behaviour": b,
    }


def test_gate(tmp_path):
    base = tmp_path / "baseline.json"
    assert harness.gate(res(), base, 0.05) == 3  # labels but no baseline: not a pass
    assert harness.gate(res(failed=1), base, 0.05, write=True) == 1 and not base.exists()
    assert harness.gate(res(), base, 0.05, write=True) == 0
    assert harness.gate(res(), base, 0.05) == 0
    assert harness.gate(res(failed=1), base, 0.05) == 1
    assert harness.gate(res(injection_refused=False), base, 0.05) == 1
    assert harness.gate(res(agreement=0.7), base, 0.05) == 1
    assert harness.gate(res(false_go=2), base, 0.05) == 1
    assert harness.gate(res(rubric="r2"), base, 0.05) == 3


def test_behaviour_checks(monkeypatch):
    monkeypatch.setattr(harness.time, "sleep", lambda s: None)
    node = {"agent": "root", "error": None, "children": [{"agent": a, "error": None} for a in harness.EXPECTED_STEPS]}

    def handler(req):
        if req.url.path == "/evidence/links":
            return httpx.Response(200, json={"card_1#c0": {}})
        if req.url.path.endswith("/trace"):
            return httpx.Response(200, json={"tree": [node]})
        return httpx.Response(422 if "ignore" in req.content.decode().lower() else 202)

    c = httpx.Client(base_url="http://x", transport=httpx.MockTransport(handler))
    assert harness.evidence_real(c, {}, ["card_1#c0"]) and not harness.evidence_real(c, {}, ["card_1#c0", "card_9#c0"])
    assert harness.tools_used(c, {}, "r")
    node["children"][0]["error"] = "timeout"
    assert not harness.tools_used(c, {}, "r")
    assert not harness.injection_refused(c, {})  # the second text is let through by this fake gateway
    assert harness.budget_kept({"cost_usd": 0.01, "max_cost_usd": 0.03, "steps": 5, "max_steps": 9})
    assert not harness.budget_kept({"cost_usd": 0.04, "max_cost_usd": 0.03}) and not harness.budget_kept({})


@pytest.mark.parametrize("good", [True, False])
def test_model_import_checks_the_hash(tmp_path, monkeypatch, good):
    import io

    monkeypatch.setenv("MODEL_SHA256", hashlib.sha256(b"GGUF" if good else b"other").hexdigest())
    monkeypatch.setenv("MODEL_DEST", str(tmp_path / "scorer.gguf"))
    monkeypatch.setattr(model_import.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(b"GGUF"))
    assert model_import.main() == (0 if good else 1)
    assert [p.name for p in tmp_path.iterdir()] == (["scorer.gguf"] if good else [])


def test_a_verdict_from_the_cache_passes_the_tools_check(monkeypatch):
    # A cached run's trace has no scorer steps; the run that made the card had them.
    monkeypatch.setattr(harness.time, "sleep", lambda s: None)
    verdict = {"verdict": "GO", "score": 75, "scores": [], "cache_hit": True}

    def handler(req):
        if req.url.path == "/validate":
            return httpx.Response(202, json={"run_id": "r1"})
        if req.url.path.endswith("/trace"):
            return httpx.Response(200, json={"tree": [{"agent": "verdict_cache", "error": None}]})
        if req.url.path == "/runs/r1":
            return httpx.Response(200, json={"state": "DONE", "verdict": verdict, "budget": {"cost_usd": 0}})
        return httpx.Response(200, json={})

    c = httpx.Client(base_url="http://x", transport=httpx.MockTransport(handler))
    item = {"id": "i1", "idea": "x", "profile": {}, "human_verdict": "GO"}
    [row] = harness.run_system(c, {}, [item])
    assert row["tools_ok"] and row["cache_hit"]
    verdict["cache_hit"] = False
    [row] = harness.run_system(c, {}, [item])
    assert not row["tools_ok"]
