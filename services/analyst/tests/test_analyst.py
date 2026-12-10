import json
from datetime import UTC, date, datetime
from pathlib import Path

from src.cluster import cluster
from src.gaps import find_gaps, product_need
from src.main import compute, matched_words
from src.trends import classify, monthly_series, slope

CARDS = [
    json.loads(line)
    for line in (Path(__file__).resolve().parents[3] / "eval/retrieval/fixtures/cards.jsonl").read_text().splitlines()
]


def test_slope_and_classification_edges():
    assert slope([1, 2, 3, 4]) > 0.05
    assert slope([5, 5, 5, 5]) == 0.0
    assert classify(0.0501, 10, 50) == "rising"
    assert classify(0.05, 10, 50) == "flat"
    assert classify(-0.05, 10, 50) == "flat"
    assert classify(0.05, 50, 50) == "saturated"
    assert classify(0.2, 50, 50) == "rising"


def test_monthly_series_counts():
    s = monthly_series(
        [
            {"source": "producthunt", "published_at": "2026-10-03"},
            {"source": "hackernews", "published_at": "2026-10-20"},
        ],
        date(2026, 11, 1),
        3,
    )
    assert [x["month"] for x in s] == ["2026-09", "2026-10", "2026-11"]
    assert s[1] == {"month": "2026-10", "launches": 1, "mentions": 1}


def test_clustering_deterministic():
    assert cluster(CARDS) == cluster(CARDS)


def test_gap_extraction_from_fixture():
    edu = [c for c in CARDS if c["niche"] == "home"]
    gaps = find_gaps(edu, "home")
    assert gaps and all(g["evidence_ids"][0].endswith("#c0") for g in gaps)


def test_compute_names_niches_with_status():
    out = compute(CARDS, datetime(2026, 11, 1, tzinfo=UTC))
    assert {n["status"] for n in out["niches"]} <= {"rising", "flat", "saturated"}
    assert all(n["name"] and n["keywords"] for n in out["niches"])


def test_gap_quotes_the_request_and_skips_launch_posts():
    ask = {"id": "card_1", "source": "hackernews", "name": "Ask HN", "text": "Hi all. Is there a tool for lab rotas?"}
    show = {
        "id": "card_2",
        "source": "hackernews",
        "name": "Show HN: Rota",
        "text": "I was tired of rotas so I built it",
    }
    gaps = find_gaps([ask, show], "n1")
    assert [g["description"] for g in gaps] == ["Is there a tool for lab rotas?"]
    assert gaps[0]["evidence_ids"][0].startswith("card_1#")


def test_gaps_are_product_needs():
    assert product_need("Is there a tool (open source) that can show me the tech stack of a company?")["title"] == (
        "Tool that can show me the tech stack of a company"
    )
    assert product_need("Students worldwide struggle to find quality study notes.")["customer"] == "students"
    for s in ("It's annoying - yes, yes, offer me your service", "Why isn't this news more important here?"):
        assert product_need(s) is None
    for s in ("Frustrated", "Is there a way to do this for cheap?", "And I'm struggling with defining logical"):
        assert product_need(s) is None
    # the object is in an earlier sentence: "Tool to report them" was offered as a Discover idea
    for s in ("Is there a tool to report them?", "I need a tool to manage those for them"):
        assert product_need(s) is None
    assert (
        product_need("Is there an app to track their daily water intake?")["need"] == "track their daily water intake"
    )


def test_niche_words_match_whole_words():
    assert matched_words("art", "startup tools") == 0
    assert matched_words("beekeeping", "developer tools") == 0
    assert matched_words("developer tool", "Developer tools", "testing") == 2
