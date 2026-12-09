import importlib.util
import sys
from pathlib import Path

import yaml

EVAL = Path(__file__).resolve().parents[1]


def load(rel):
    spec = importlib.util.spec_from_file_location(Path(rel).stem, EVAL / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


helper, tune = load("labelled/label_helper.py"), load("tune.py")


def row(i, human, score, floor=3.0, system="PIVOT"):
    return {"id": f"x{i:02}", "human": human, "score": score, "min_floor_score": floor, "system": system}


def test_verdict_needs_both_members():
    it = {}
    helper.record(it, "A", "GO")
    assert it["human_verdict"] is None
    helper.record(it, "B", "GO")
    assert it["human_verdict"] == "GO" and it["labelled_by"] == ["A", "B"]


def test_disagreement_stays_open_until_resolved():
    it = {}
    helper.record(it, "A", "GO")
    helper.record(it, "B", "NO-GO")
    assert it["human_verdict"] is None and helper.disagreement(it)
    helper.resolve(it, "PIVOT", "too broad")
    assert it["human_verdict"] == "PIVOT" and "A: GO" in it["notes"] and not helper.disagreement(it)


def test_save_keeps_header(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("# one\n# two\nideas: []\n")
    helper.save(p, {"ideas": [{"id": "a"}]})
    assert p.read_text().startswith("# one\n# two\n") and yaml.safe_load(p.read_text())["ideas"] == [{"id": "a"}]


def test_labelled_set_is_well_formed():
    ideas = yaml.safe_load((EVAL / "labelled/ideas.yaml").read_text(encoding="utf-8"))["ideas"]
    assert len(ideas) >= 40 and len({i["id"] for i in ideas}) == len({i["idea"] for i in ideas}) == len(ideas)


def test_gated_rows_keep_their_verdict_and_floor_blocks_go():
    cfg = (70, 50, 1.5)
    assert tune.label(row(1, "GO", None, None, "INSUFFICIENT_EVIDENCE"), cfg) == "INSUFFICIENT_EVIDENCE"
    assert tune.label(row(2, "GO", 80), cfg) == "GO"
    assert tune.label(row(3, "GO", 80, floor=1.0), cfg) == "PIVOT"


def test_tuning_removes_false_go_and_keeps_current_values_when_already_perfect():
    bad = [row(i, "NO-GO", 72) for i in range(12)] + [row(i + 20, "GO", 82) for i in range(12)]
    best, train, held = tune.tune(bad, (70, 50, 1.5))
    assert tune.evaluate(train, best)["false_go_on_human_no_go"] == 0 and len(held) == 6
    good = [row(i, "GO", 80) for i in range(10)] + [row(i + 20, "NO-GO", 30) for i in range(10)]
    assert tune.tune(good, (70, 50, 1.5))[0] == (70, 50, 1.5)
