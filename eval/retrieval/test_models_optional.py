"""Metrics helpers (no models) and the optional real-model checks.

CI never installs fastembed and never downloads a model: the model tests are skipped with `pytest.importorskip`, and
even where fastembed is installed they only run with RUN_MODEL_TESTS=1 (the first run downloads ~130 MB + ~80 MB).
"""

import os
from pathlib import Path

import pytest
import yaml
from metrics import MODES, evaluate, judged_coverage, load_cards, run_config

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures/cards.jsonl"


def test_judged_coverage_reports_missing_ids_instead_of_dropping_them():
    cards = load_cards(FIXTURE)
    queries = [{"q": "x", "relevant": [cards[0]["id"], "card_does_not_exist"]}]
    cov = judged_coverage(cards, queries)
    assert cov["judged_ids"] == 2 and cov["present"] == 1 and cov["missing"] == ["card_does_not_exist"]
    assert cov["queries_with_all_present"] == 0 and cov["queries_with_none_present"] == 0
    assert judged_coverage(cards, yaml.safe_load((HERE / "queries.yaml").read_text())["queries"])["missing"] == []


def test_run_config_gives_latency_and_both_metric_views():
    from metrics import _kb

    MemoryIndex = _kb()[0]
    cards = load_cards(FIXTURE)
    idx = MemoryIndex()
    idx.add_cards(cards)
    q = [
        {"q": "habit tracker", "relevant": [cards[0]["id"], "card_missing"]},
        {"q": "nothing here", "relevant": ["card_missing"]},
    ]
    r = run_config(idx, q, "keyword", have={c["id"] for c in cards})
    assert r["as_judged"]["n_queries"] == 2
    assert r["present_only"]["n_queries"] == 1  # the query with no judged id in the KB is left out of this view only
    assert r["latency_ms"]["p95"] >= r["latency_ms"]["p50"] >= 0


def test_evaluate_default_still_covers_all_four_configurations():
    assert set(evaluate(FIXTURE, HERE / "queries.yaml")) == set(MODES)


@pytest.mark.skipif(os.environ.get("RUN_MODEL_TESTS") != "1", reason="set RUN_MODEL_TESTS=1 to download real models")
def test_real_models_load_and_rank():
    pytest.importorskip("fastembed")
    from metrics import make_embedder, make_reranker

    emb = make_embedder("fastembed")
    v = emb.embed(["habit tracker app"])[0]
    assert len(v) == 384
    scores = make_reranker("crossencoder").score(
        "habit tracker", [type("C", (), {"text": t})() for t in ("tracks daily habits", "kubernetes operator")]
    )
    assert scores[0] > scores[1]
