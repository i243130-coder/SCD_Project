"""KB_BACKEND=postgres adapters.

Unit level (always run): the schema + writer run on SQLite, the vector side is a real Qdrant in `:memory:` mode, and
the Postgres FTS side (tsvector cannot run on SQLite) is replaced by a fake that ranks with the memory BM25; the
FTS SQL itself is checked as a string. The same retrieval assertions as test_kb.py must hold on `StoreIndex`.

Integration level (skipped unless KB_TEST_DATABASE_URL, and optionally KB_TEST_QDRANT_URL, are set): the real
Postgres FTS query and a real Qdrant server.
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ivcommon.kbstore import KbWriter, QdrantVectors, bootstrap, make_engine, make_qdrant
from ivcommon.kbtext import HashingEmbedder
from src import main
from src.freshness import stats
from src.index import MemoryIndex
from src.live_ingest import add_raw
from src.pg_backend import PgKeywordStore, StoreIndex, keyword_sql
from src.publish import publish
from src.search import keep_relevant, search_chunks

FIXTURE = Path(__file__).resolve().parents[3] / "eval" / "retrieval" / "fixtures" / "cards.jsonl"
CARDS = [json.loads(line) for line in FIXTURE.read_text().splitlines()]


class MemoryKeyword:
    """Stand-in for Postgres FTS on SQLite: BM25 over the same cards, returning chunk ids like PgKeywordStore."""

    def __init__(self, cards):
        self.m = MemoryIndex()
        self.m.add_cards(cards)

    def search(self, query, n, filters):
        return [(self.m.chunks[i].chunk_id, s) for i, s in self.m.keyword(query, n, filters)]


@pytest.fixture(scope="module")
def mem():
    i = MemoryIndex()
    i.add_cards(CARDS)
    return i


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    engine = make_engine(f"sqlite:///{tmp_path_factory.mktemp('kb') / 'kb.db'}")
    bootstrap(engine)
    bootstrap(engine)  # idempotent
    vectors = QdrantVectors(make_qdrant(":memory:"))
    vectors.ensure()
    vectors.ensure()
    KbWriter(engine, vectors, HashingEmbedder()).upsert_cards(CARDS)
    return StoreIndex(engine, vectors, HashingEmbedder(), keyword_store=MemoryKeyword(CARDS))


def test_keyword_sql_ors_terms_and_binds_filters():
    sql, params = keyword_sql(
        "Late invoice reminders for freelancers!",
        50,
        {"source": ["github"], "niche": ["fintech"], "date_from": "2026-01-01", "date_to": "2026-06-30"},
    )
    assert params["terms"] == ["freelancers", "invoice", "late", "reminders"]
    assert "idf.idf * ts_rank(ch.tsv" in sql and "plainto_tsquery('english', w)" in sql
    for clause in (
        "c.source = ANY(:sources)",
        "c.niche = ANY(:niches)",
        "ch.date >= :date_from",
        "ch.date <= :date_to",
    ):
        assert clause in sql
    assert params["sources"] == ["github"] and str(params["date_to"]) == "2026-06-30" and params["n"] == 50
    assert keyword_sql("the and of", 50, {}) is None  # only stop words -> no query
    assert "= ANY" not in keyword_sql("tool", 5, {})[0]


def test_vector_side_matches_memory_ranking(store, mem):
    for q in ("FlakeHunter", "late invoice reminders for freelancers", "university society event sign ups"):
        b = [mem.chunks[i].chunk_id for i, s in mem.vector(q, 10) if s > 1e-6]  # zero-similarity ties are unordered
        a = [store.chunk(i).chunk_id for i, _ in store.vector(q, len(b))]
        assert b and a[0] == b[0] and set(a) == set(b)


def test_same_answers_as_memory_backend(store, mem):
    assert search_chunks(store, "FlakeHunter", k=3)[0].name == "FlakeHunter"
    top = search_chunks(store, "university society event sign ups are a mess", k=5)
    assert {c.niche for c in top[:2]} == {"campus-events"}
    for q in ("late invoice reminders for freelancers", "flaky test detection in CI", "tool"):
        assert [c.card_id for c in search_chunks(store, q, k=3)] == [c.card_id for c in search_chunks(mem, q, k=3)]


def test_filters_on_store_backend(store):
    top = search_chunks(store, "tool", k=10, filters={"source": ["github"]})
    assert top and all(c.source == "github" for c in top)
    dated = search_chunks(store, "tool", k=30, filters={"date_from": "2026-05-01", "date_to": "2026-06-30"})
    assert dated and all(c.published_at and "2026-05-01" <= c.published_at.isoformat() <= "2026-06-30" for c in dated)
    # vector side alone must honour the filters too (Qdrant payload filter)
    vec = [store.chunk(i) for i, _ in store.vector("tool", 50, {"date_from": "2026-05-01", "date_to": "2026-06-30"})]
    assert vec and all("2026-05-01" <= c.published_at.isoformat() <= "2026-06-30" for c in vec)
    assert all(c.niche == "edtech" for c in search_chunks(store, "tool", k=10, filters={"niche": ["edtech"]}))


def test_stats_cards_and_lookup_match(store, mem):
    s, m = stats(store), stats(mem)
    assert s["total_cards"] == m["total_cards"] == len(CARDS) and s["total_chunks"] == m["total_chunks"]
    assert s["sources"] == m["sources"]
    assert {k: v["cards"] for k, v in s["niches"].items()} == {k: v["cards"] for k, v in m["niches"].items()}
    assert store.card(CARDS[0]["id"]) == CARDS[0] and store.card("card_nope") is None
    cid = f"{CARDS[0]['id']}#c0"
    assert store.lookup([cid, "card_nope#c0"]) == {cid: mem.lookup([cid])[cid]}


def test_api_on_store_backend(store):
    main.app.state.index = store
    main.app.state.redis = None
    try:
        c = TestClient(main.app)
        r = c.post("/search", json={"query": "late invoice reminders for freelancers", "k": 3}).json()
        assert r["cache_hit"] is False and len(r["results"]) == 3
        ev = r["results"][0]
        assert "#c" in ev["evidence_id"] and ev["quote"] and ev["url"]
        assert len({e["card_id"] for e in r["results"]}) == 3
        lk = c.post("/evidence/lookup", json={"ids": [ev["evidence_id"], "card_nope#c0"]}).json()
        assert ev["evidence_id"] in lk["found"] and lk["missing"] == ["card_nope#c0"]
        assert c.get(f"/cards/{ev['card_id']}").json()["id"] == ev["card_id"]
        assert c.get("/stats").json()["total_cards"] == len(CARDS)
    finally:
        main.app.state.index = None


def test_backend_selected_by_env(monkeypatch, tmp_path):
    monkeypatch.setenv("KB_BACKEND", "postgres")
    monkeypatch.setenv("KB_DATABASE_URL", f"sqlite:///{tmp_path / 'kb.db'}")
    monkeypatch.setenv("QDRANT_URL", ":memory:")
    idx, snap = main.build_index()
    assert isinstance(idx, StoreIndex) and idx.n_cards() == 0 and snap
    monkeypatch.setenv("KB_BACKEND", "memory")
    monkeypatch.setattr(main, "SNAPSHOT", str(tmp_path / "missing.jsonl.gz"))
    idx, snap = main.build_index()
    assert isinstance(idx, MemoryIndex) and snap == "empty"


def test_publish_is_idempotent_removes_dropped_cards_and_reembeds(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'kb.db'}")
    bootstrap(engine)
    vectors = QdrantVectors(make_qdrant(":memory:"))
    vectors.ensure()
    w = KbWriter(engine, vectors, HashingEmbedder())
    first = publish(CARDS, w, "hashing")
    assert first["cards_written"] == len(CARDS) and not first["forced"] and first["drift"]["prev_stats"] == {}
    second = publish(CARDS, w, "hashing")
    assert second["cards_written"] == 0 and second["drift"]["prev_stats"]["total_cards"] == len(CARDS)
    third = publish(CARDS[1:], w, "hashing")  # the first card turned out to be spam
    assert third["cards_removed"] == 1 and third["totals"]["cards"] == len(CARDS) - 1
    assert third["totals"]["qdrant_points"] == third["totals"]["chunks"]
    assert publish(CARDS[1:], w, "other")["forced"]  # one collection never mixes two embedders
    with pytest.raises(ValueError):
        publish([], w, "hashing")


def test_failed_vector_write_is_retried_next_run(tmp_path):
    class Broken(QdrantVectors):
        def upsert(self, *a, **k):
            raise ConnectionError("qdrant down")

    engine = make_engine(f"sqlite:///{tmp_path / 'kb.db'}")
    bootstrap(engine)
    q = make_qdrant(":memory:")
    QdrantVectors(q).ensure()
    with pytest.raises(ConnectionError):
        KbWriter(engine, Broken(q), HashingEmbedder()).upsert_cards(CARDS)
    w = KbWriter(engine, QdrantVectors(q), HashingEmbedder())
    assert w.upsert_cards(CARDS)["cards_written"] == len(CARDS)  # not hidden by an already stored content_hash


# ------------------------------------------------------------------------------- real Postgres + Qdrant
PG = os.environ.get("KB_TEST_DATABASE_URL")


@pytest.mark.skipif(not PG, reason="set KB_TEST_DATABASE_URL (postgresql+psycopg://...) to run")
def test_real_postgres_fts_and_qdrant():
    from sqlalchemy import text

    engine = make_engine(PG)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS kb CASCADE"))
    bootstrap(engine)
    bootstrap(engine)
    q = make_qdrant(os.environ.get("KB_TEST_QDRANT_URL", ":memory:"))
    if q.collection_exists("chunks"):
        q.delete_collection("chunks")
    vectors = QdrantVectors(q)
    vectors.ensure()
    w = KbWriter(engine, vectors, HashingEmbedder())
    first = w.upsert_cards(CARDS)
    assert w.upsert_cards(CARDS)["cards_written"] == 0 and first["cards_written"] == len(CARDS)
    counts = w.counts()
    assert counts["cards"] == len(CARDS) and counts["qdrant_points"] == counts["chunks"]
    fts = PgKeywordStore(engine)
    assert fts.search("FlakeHunter", 5, {})[0][0].startswith(next(c["id"] for c in CARDS if c["name"] == "FlakeHunter"))
    gh = fts.search("freelancers calendar bot", 50, {"source": ["github"], "date_from": "2020-01-01"})
    assert gh
    idx = StoreIndex(engine, vectors, HashingEmbedder())
    assert all(
        idx.chunk(i).source == "github" for i, _ in idx.keyword("freelancers calendar bot", 50, {"source": ["github"]})
    )
    assert search_chunks(idx, "FlakeHunter", k=3)[0].name == "FlakeHunter"
    top = search_chunks(idx, "university society event sign ups are a mess", k=5)
    assert "campus-events" in {c.niche for c in top[:2]}
    dated = search_chunks(idx, "tool", k=30, filters={"date_from": "2026-05-01", "date_to": "2026-06-30"})
    assert dated and all("2026-05-01" <= c.published_at.isoformat() <= "2026-06-30" for c in dated)
    # relevance filter and on-demand ingestion use the same Postgres index
    q1 = "only the more and zxqv blorptang wibble"  # stop words must not count as topic words
    assert keep_relevant(idx, search_chunks(idx, q1, k=10), q1) == []
    q2 = "automatic late invoice reminders for freelancers"
    assert keep_relevant(idx, search_chunks(idx, q2, k=10), q2)
    raw = {
        "source": "github",
        "external_id": "1",
        "url": "https://github.com/x/bagpipe-tuner",
        "title": "bagpipe-tuner",
    }
    raw |= {"text": "Tuner for bagpipe reeds", "published_at": "2026-11-01", "extra": {}}
    before = idx.snapshot_id()
    assert add_raw(idx, [raw])["added"] == 1 and add_raw(idx, [raw])["added"] == 0
    assert search_chunks(idx, "bagpipe reeds tuner", k=1)[0].name == "bagpipe-tuner" and idx.snapshot_id() != before
