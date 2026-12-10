"""KB_BACKEND=postgres: keyword side = Postgres full-text search over `kb.chunks.tsv`, vector side = Qdrant.

`StoreIndex` implements the same `Index` interface as `MemoryIndex`: each side returns ranked chunk ids, which are
mapped to stable in-process positions (a small cache of the chunks that have been returned at least once), so
`search.py` (RRF k=60, rerank top 30, per-card dedupe) and citations are unchanged. Nothing is loaded up front: cards,
chunks and stats are read from Postgres on demand, and new ingestion runs are visible without a restart.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable
from typing import Any, Protocol

from sqlalchemy import Engine, func, select, text

from ivcommon.kbstore import QdrantVectors, bootstrap, cards, chunks, ingestion_runs, make_engine, make_qdrant
from ivcommon.kbtext import Embedder, to_date

from .index import Chunk, tokens


class KeywordStore(Protocol):
    def search(self, query: str, n: int, filters: dict[str, Any]) -> list[tuple[str, float]]: ...


class VectorStore(Protocol):
    def search(self, vector: list[float], n: int, filters: dict[str, Any] | None = None) -> list[tuple[str, float]]: ...


def keyword_sql(query: str, n: int, filters: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """FTS query with the filters applied in SQL. Terms are OR-ed (like BM25: any term can match, more matching
    terms rank higher) rather than `websearch_to_tsquery`, which ANDs every word and returns almost nothing for a
    long problem description. Each term is ranked on its own and weighted by its rarity: `ts_rank_cd` over the whole
    OR query ignores rarity and took about 5 s on 19,509 chunks. All values are bound parameters."""
    terms = sorted(set(tokens(query)))
    if not terms:
        return None
    where = ["TRUE"]
    params: dict[str, Any] = {"terms": terms, "n": n}
    if filters.get("source"):
        where.append("c.source = ANY(:sources)")
        params["sources"] = list(filters["source"])
    if filters.get("niche"):
        where.append("c.niche = ANY(:niches)")
        params["niches"] = list(filters["niche"])
    if filters.get("date_from"):
        where.append("ch.date >= :date_from")
        params["date_from"] = to_date(filters["date_from"])
    if filters.get("date_to"):
        where.append("ch.date <= :date_to")
        params["date_to"] = to_date(filters["date_to"])
    sql = (
        "WITH total AS (SELECT count(*)::float AS n FROM kb.chunks), "
        "terms AS (SELECT DISTINCT plainto_tsquery('english', w) AS q FROM unnest(CAST(:terms AS text[])) AS w), "
        "idf AS MATERIALIZED (SELECT q, ln(1 + n / (1 + (SELECT count(*) FROM kb.chunks x WHERE x.tsv @@ q))) AS idf "
        "FROM terms, total WHERE numnode(q) > 0) "
        "SELECT ch.chunk_id, sum(idf.idf * ts_rank(ch.tsv, idf.q, 1)) AS score "
        "FROM idf JOIN kb.chunks ch ON ch.tsv @@ idf.q JOIN kb.cards c ON c.id = ch.card_id "
        f"WHERE {' AND '.join(where)} "
        "GROUP BY ch.chunk_id ORDER BY score DESC, ch.chunk_id LIMIT :n"
    )
    return sql, params


class PgKeywordStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def search(self, query: str, n: int, filters: dict[str, Any]) -> list[tuple[str, float]]:
        built = keyword_sql(query, n, filters)
        if built is None:
            return []
        sql, params = built
        with self.engine.connect() as conn:
            return [(r[0], float(r[1])) for r in conn.execute(text(sql), params)]


class StoreIndex:
    def __init__(
        self, engine: Engine, vectors: VectorStore, embedder: Embedder, keyword_store: KeywordStore | None = None
    ) -> None:
        self.engine, self.vectors, self.emb = engine, vectors, embedder
        self.kw = keyword_store or PgKeywordStore(engine)
        self._chunks: list[Chunk] = []
        self._pos: dict[str, int] = {}
        self._share: dict[str, float] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ rankings
    def keyword(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]:
        return self._positions(self.kw.search(query, n, filters or {}))

    def vector(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]:
        return self._positions(self.vectors.search(self.emb.embed([query])[0], n, filters or {}))

    def _positions(self, ranked: list[tuple[str, float]]) -> list[tuple[int, float]]:
        self._materialise([cid for cid, _ in ranked])
        # an id without a Postgres row (a point written moments before its row) is skipped, never invented
        return [(self._pos[cid], s) for cid, s in ranked if cid in self._pos]

    def _materialise(self, ids: list[str]) -> None:
        missing = [i for i in dict.fromkeys(ids) if i not in self._pos]
        if not missing:
            return
        q = (
            select(
                chunks.c.chunk_id,
                chunks.c.card_id,
                chunks.c.text,
                chunks.c.date,
                cards.c.source,
                cards.c.url,
                cards.c.name,
                cards.c.niche,
                cards.c.fetched_at,
            )
            .select_from(chunks)
            .join(cards, cards.c.id == chunks.c.card_id)
            .where(chunks.c.chunk_id.in_(missing))
        )
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
        with self._lock:
            for r in rows:
                if r.chunk_id in self._pos:
                    continue
                self._pos[r.chunk_id] = len(self._chunks)
                self._chunks.append(
                    Chunk(
                        chunk_id=r.chunk_id,
                        card_id=r.card_id,
                        text=r.text,
                        source=r.source,
                        url=r.url,
                        name=r.name,
                        niche=r.niche,
                        published_at=r.date,
                        fetched_at=r.fetched_at,
                        toks=tokens(r.text),
                    )
                )

    def chunk(self, pos: int) -> Chunk:
        return self._chunks[pos]

    # ------------------------------------------------------------------ lookups + stats
    def card(self, card_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(cards.c.payload).where(cards.c.id == card_id)).first()
        return None if row is None else dict(row[0])

    def lookup(self, chunk_ids: list[str]) -> dict[str, str]:
        if not chunk_ids:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(select(chunks.c.chunk_id, chunks.c.text).where(chunks.c.chunk_id.in_(chunk_ids)))
            return {r[0]: r[1] for r in rows}

    def all_cards(self) -> Iterable[dict[str, Any]]:
        """Only the columns the coverage stats need (source, niche, fetched_at)."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(cards.c.id, cards.c.source, cards.c.niche, cards.c.fetched_at)).all()
        return [{"id": r[0], "source": r[1], "niche": r[2], "fetched_at": r[3]} for r in rows]

    def n_cards(self) -> int:
        return self._count(cards)

    def n_chunks(self) -> int:
        return self._count(chunks)

    def doc_share(self, words: list[str]) -> dict[str, float]:
        """Share of chunks containing each word, counted with the GIN index and kept until the next reload."""
        missing = [w for w in words if w not in self._share]
        if missing:
            total = max(1, self.n_chunks())
            # an English stop word gives an empty tsquery that matches nothing: it is the most common kind of word
            q = text(
                "SELECT CASE WHEN numnode(q) = 0 THEN :total ELSE (SELECT count(*) FROM kb.chunks WHERE tsv @@ q) END "
                "FROM plainto_tsquery('english', :w) AS q"
            )
            with self.engine.connect() as conn:
                for w in missing:
                    self._share[w] = int(conn.execute(q, {"w": w, "total": total}).scalar_one()) / total
        return {w: self._share[w] for w in words}

    def _count(self, table: Any) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(table)).scalar_one())

    def snapshot_id(self) -> str:
        """Changes after every ingestion run -> part of the retrieval cache key."""
        with self.engine.connect() as conn:
            last = conn.execute(select(func.max(ingestion_runs.c.finished_at))).scalar_one()
        return hashlib.sha1(f"{last}-{self.n_cards()}-{self.n_chunks()}".encode()).hexdigest()[:10]

    def refresh(self) -> None:
        with self._lock:
            self._chunks, self._pos, self._share = [], {}, {}


def open_store_index(embedder: Embedder, db_url: str | None = None, qdrant_url: str | None = None) -> StoreIndex:
    """Connect, create the schema/collection if missing (idempotent) and return the index."""
    engine = make_engine(db_url)
    bootstrap(engine)
    vectors = QdrantVectors(make_qdrant(qdrant_url), dim=embedder.dim)
    vectors.ensure()
    return StoreIndex(engine, vectors, embedder)
