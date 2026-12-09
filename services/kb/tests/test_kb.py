import json
from pathlib import Path

import fakeredis.aioredis
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from src import main
from src.freshness import stats
from src.index import MemoryIndex, chunk_text
from src.live_ingest import add_raw
from src.search import keep_relevant, rrf, search_chunks

FIXTURE = Path(__file__).resolve().parents[3] / "eval" / "retrieval" / "fixtures" / "cards.jsonl"
CARDS = [json.loads(line) for line in FIXTURE.read_text().splitlines()]


@pytest.fixture(scope="module")
def idx():
    i = MemoryIndex()
    i.add_cards(CARDS)
    return i


def test_chunks_keep_card_id():
    i = MemoryIndex()
    long = dict(CARDS[0], text=" ".join(["word"] * 1000))
    i.add_cards([long])
    assert len(i.chunks) >= 3
    assert all(c.chunk_id.startswith(f"{long['id']}#c") and c.card_id == long["id"] for c in i.chunks)
    assert [c.chunk_id for c in i.chunks][:2] == [f"{long['id']}#c0", f"{long['id']}#c1"]


def test_chunk_overlap():
    parts = chunk_text(" ".join(str(n) for n in range(800)), size=350, overlap=50)
    assert parts[1].split()[0] == "300"


def test_exact_product_name_found(idx):
    top = search_chunks(idx, "FlakeHunter", k=3)
    assert top[0].name == "FlakeHunter"


def test_problem_description_found(idx):
    top = search_chunks(idx, "university society event sign ups are a mess", k=5)
    assert {c.niche for c in top[:2]} == {"campus-events"}


def test_filters_source_and_date(idx):
    top = search_chunks(idx, "tool", k=10, filters={"source": ["github"]})
    assert top and all(c.source == "github" for c in top)
    dated = search_chunks(idx, "tool", k=30, filters={"date_from": "2026-05-01", "date_to": "2026-06-30"})
    assert dated and all(c.published_at and "2026-05-01" <= c.published_at.isoformat() <= "2026-06-30" for c in dated)
    assert all(c.niche == "edtech" for c in search_chunks(idx, "tool", k=10, filters={"niche": ["edtech"]}))


def test_rrf_fusion():
    fused = [i for i, _ in rrf([1, 2, 3], [3, 1, 4])]
    assert fused[:2] == [1, 3]


def test_stats_coverage(idx):
    s = stats(idx)
    assert s["total_cards"] == len(CARDS)
    assert set(s["sources"]) == {"hackernews", "github", "producthunt", "yc"}


def test_api_search_lookup(monkeypatch, idx):
    main.app.state.index = idx
    main.app.state.redis = None
    c = TestClient(main.app)
    r = c.post("/search", json={"query": "late invoice reminders for freelancers", "k": 3}).json()
    assert r["cache_hit"] is False and len(r["results"]) == 3
    ev = r["results"][0]
    assert "#c" in ev["evidence_id"] and ev["quote"] and ev["url"]
    assert len({e["card_id"] for e in r["results"]}) == 3  # one evidence item per card
    lk = c.post("/evidence/lookup", json={"ids": [ev["evidence_id"], "card_nope#c0"]}).json()
    assert ev["evidence_id"] in lk["found"] and lk["missing"] == ["card_nope#c0"]
    links = c.post("/evidence/links", json={"ids": [ev["evidence_id"], "card_nope#c0"]}).json()
    assert list(links) == [ev["evidence_id"]] and links[ev["evidence_id"]]["url"] == ev["url"]
    assert c.get("/cards/card_nope").status_code == 404


def test_relevance_filter_drops_nearest_but_unrelated_cards(idx):
    """Search always returns the nearest cards, even for nonsense; as evidence they made every idea look proven."""
    for q in ("zxqv blorptang frumious wibble", "Wristband that translates whale songs into knitting patterns"):
        chunks = search_chunks(idx, q, k=10)
        assert chunks and keep_relevant(idx, chunks, q) == []
    q = "automatic late invoice reminders for freelancers"
    kept = keep_relevant(idx, search_chunks(idx, q, k=10), q)
    assert kept and len(kept) < 10 and all("invoic" in c.text.lower() or "freelanc" in c.text.lower() for c in kept)


def test_live_ingest_makes_scouted_items_searchable():
    i = MemoryIndex()
    i.add_cards(CARDS)
    raw = {
        "source": "github", "external_id": "1", "url": "https://github.com/x/bagpipe-tuner", "title": "bagpipe-tuner",
        "text": "Tuner for bagpipe reeds", "published_at": "2026-11-01", "extra": {},
    }  # fmt: skip
    assert add_raw(i, [raw])["added"] == 1
    assert search_chunks(i, "bagpipe reeds tuner", k=1)[0].name == "bagpipe-tuner"
    assert add_raw(i, [raw])["added"] == 0 and i.n_cards() == len(CARDS) + 1


def test_scouted_items_must_be_about_the_idea():
    """One deep search for a nonsense idea left posts sharing two of its words in the KB; then it was judged GO."""
    i = MemoryIndex()
    i.add_cards(CARDS)
    main.app.state.index = i
    raw = {"source": "hackernews", "external_id": "1", "published_at": "2026-11-01", "extra": {}}
    near = raw | {"url": "https://x.io/1", "title": "Lighthouse Keeper", "text": "Lighthouse monitoring for websites"}
    about = raw | {"url": "https://x.io/2", "title": "Whale songs", "text": "Translates whale songs to knitting wool"}
    idea = "Wristband that translates whale songs into knitting patterns for lighthouse keepers"
    try:
        r = TestClient(main.app).post("/ingest", json={"items": [near, about], "relevant_to": idea}).json()
    finally:
        main.app.state.index = None
    assert r["accepted_urls"] == ["https://x.io/2"] and r["received"] == 2 and i.n_cards() == len(CARDS) + 1


def test_api_retrieval_cache_and_redis_outage(idx):
    class Down:
        async def get(self, k):
            raise RedisError("down")

        async def set(self, *a, **k):
            raise RedisError("down")

    c = TestClient(main.app)
    main.app.state.index = idx
    try:
        main.app.state.redis = fakeredis.aioredis.FakeRedis()
        body = {"query": "late invoice reminders", "k": 3}
        first, second = c.post("/search", json=body).json(), c.post("/search", json=body).json()
        assert (first["cache_hit"], second["cache_hit"]) == (False, True) and first["results"] == second["results"]
        assert c.post("/search", json=body | {"relevant_to": "zxqv wibble"}).json()["results"] == []
        main.app.state.redis = Down()
        assert len(c.post("/search", json=body).json()["results"]) == 3
    finally:
        main.app.state.redis = main.app.state.index = None
