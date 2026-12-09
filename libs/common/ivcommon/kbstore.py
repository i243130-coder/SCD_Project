"""Persistent knowledge base (plan §6.2 / §6.3): Postgres schema `kb` + the Qdrant collection `chunks`.

Shared by the KB service (reads) and the ingestion job (writes), so the table layout and the Qdrant payload contract
live in exactly one place.

Schema creation: an idempotent bootstrap (`CREATE SCHEMA/TABLE/INDEX ... IF NOT EXISTS`, via `create_all(checkfirst)`
plus a few Postgres-only statements) instead of an Alembic migration. Reasons:
- two different images write/read these tables (kb Deployment, ingestion CronJob) and either may start first; each
  calls `bootstrap()` and gets a ready schema without a separate migration Job or ordering between them;
- everything in `kb.*` is derived data that can be rebuilt from the card snapshot (`ingest.py --from-snapshot`), so
  a breaking change is handled by dropping the schema and re-ingesting, not by data migrations;
- M2's user data (public schema) keeps Alembic, where migration history matters.
A Postgres advisory lock serialises concurrent bootstraps.

Tests run the same code against SQLite (the `kb` schema is mapped away and the FTS columns are skipped) and Qdrant's
in-process `:memory:` mode.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    select,
    text,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.dialects.postgresql import JSONB

from .config import get_settings
from .kbtext import Embedder, card_chunks, card_niche, to_date, to_datetime

SCHEMA = "kb"
COLLECTION = "chunks"
JsonType = JSON().with_variant(JSONB(), "postgresql")
metadata = MetaData(schema=SCHEMA)

cards = Table(
    "cards",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("name", Text, nullable=False),
    Column("one_liner", Text, default=""),
    Column("problem", Text, default=""),
    Column("customer", Text, default=""),
    Column("niche", String(120), nullable=True),  # set by M7; no FK so ingestion never waits for clustering
    Column("niche_tags", JsonType, default=list),
    Column("stage", String(20), default="unknown"),
    Column("funding_usd", Float, nullable=True),
    Column("source", String(32), nullable=False),  # first platform seen; all platforms are in card_sources
    Column("url", Text, nullable=False),
    Column("published_at", Date, nullable=True),
    Column("fetched_at", DateTime(timezone=True), nullable=True),
    Column("canonical_url", Text, unique=True, nullable=True),
    Column("content_hash", String(64), nullable=False),
    Column("text", Text, default=""),
    Column("payload", JsonType, nullable=False),  # the full IdeaCard dict, returned by GET /cards/{id}
    Column("updated_at", DateTime(timezone=True)),
)

card_sources = Table(
    "card_sources",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("card_id", String(40), ForeignKey(f"{SCHEMA}.cards.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("platform", String(32), nullable=False),
    Column("url", Text, nullable=False),
    Column("fetched_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("card_id", "url", name="card_sources_card_url"),
)

chunks = Table(
    "chunks",
    metadata,
    Column("chunk_id", String(60), primary_key=True),  # card_x#cN; the Qdrant point id is uuid5(chunk_id)
    Column("card_id", String(40), ForeignKey(f"{SCHEMA}.cards.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("seq", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("date", Date, nullable=True),
)

niches = Table(
    "niches",
    metadata,
    Column("id", String(60), primary_key=True),
    Column("name", Text, nullable=False),
    Column("size", Integer, default=0),
    Column("trend_slope", Float, default=0.0),
    Column("status", String(20), default="flat"),
    Column("keywords", JsonType, default=list),
    Column("updated_at", DateTime(timezone=True)),
)

niche_stats = Table(
    "niche_stats",
    metadata,
    Column("niche_id", String(60), primary_key=True),
    Column("month", String(7), primary_key=True),
    Column("launches", Integer, default=0),
    Column("mentions", Integer, default=0),
)

gaps = Table(
    "gaps",
    metadata,
    Column("id", String(60), primary_key=True),
    Column("niche_id", String(60), index=True),
    Column("description", Text),
    Column("evidence_ids", JsonType, default=list),
)

ingestion_runs = Table(
    "ingestion_runs",
    metadata,
    Column("run_id", String(40), primary_key=True),
    Column("source", String(200), nullable=False),
    Column("added", Integer, default=0),
    Column("dropped", Integer, default=0),
    Column("updated", Integer, default=0),
    Column("merged", Integer, default=0),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("status", String(20), nullable=False),
    Column("details", JsonType, default=dict),
)

# Postgres full-text search columns (§6.2: `tsv` + GIN on cards and chunks). Generated columns keep them in sync.
PG_ONLY_DDL = (
    "ALTER TABLE kb.cards ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS "
    "(to_tsvector('english', coalesce(name, '') || ' ' || coalesce(text, ''))) STORED",
    "CREATE INDEX IF NOT EXISTS cards_tsv_gin ON kb.cards USING GIN (tsv)",
    "ALTER TABLE kb.chunks ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS "
    "(to_tsvector('english', text)) STORED",
    "CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON kb.chunks USING GIN (tsv)",
    "CREATE INDEX IF NOT EXISTS chunks_date ON kb.chunks (date)",
    "CREATE INDEX IF NOT EXISTS cards_source ON kb.cards (source)",
    "CREATE INDEX IF NOT EXISTS cards_niche ON kb.cards (niche)",
)
BOOTSTRAP_LOCK = 4_032_0006  # any constant; pg_advisory_xact_lock key


# ----------------------------------------------------------------------------------------------- engine + schema
def kb_database_url() -> str:
    return os.environ.get("KB_DATABASE_URL") or get_settings().sync_sqlalchemy_url


def make_engine(url: str | None = None) -> Engine:
    url = url or kb_database_url()
    eng = create_engine(url, pool_pre_ping=True, future=True)
    if eng.dialect.name == "sqlite":  # SQLite has no schemas: map `kb.x` to plain `x`
        return eng.execution_options(schema_translate_map={SCHEMA: None})
    return eng


def bootstrap(engine: Engine) -> None:
    """Idempotent: safe to call from every process start."""
    pg = engine.dialect.name == "postgresql"
    with engine.begin() as conn:
        if pg:
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": BOOTSTRAP_LOCK})
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        metadata.create_all(conn, checkfirst=True)
        # ALTER TABLE takes an exclusive lock even when there is nothing to add, and a KB restart then deadlocked with
        # running searches. cards_niche is the last statement, so its presence means all of them were committed.
        if pg and conn.execute(text("SELECT to_regclass('kb.cards_niche')")).scalar_one() is None:
            for stmt in PG_ONLY_DDL:
                conn.execute(text(stmt))


def _insert(engine: Engine, table: Table) -> Any:
    mod = postgresql if engine.dialect.name == "postgresql" else sqlite
    return mod.insert(table)


# ----------------------------------------------------------------------------------------------- Qdrant
def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def date_num(d: date | None) -> int | None:
    """Qdrant payload date as YYYYMMDD so a plain integer Range filter does date_from/date_to."""
    return d.year * 10000 + d.month * 100 + d.day if d else None


def make_qdrant(url: str | None = None) -> Any:
    from qdrant_client import QdrantClient

    url = url or os.environ.get("QDRANT_URL") or get_settings().qdrant_url
    return QdrantClient(location=":memory:") if url == ":memory:" else QdrantClient(url=url, timeout=10)


class QdrantVectors:
    """Collection `chunks` (§6.3): cosine, payload {card_id, chunk_id, source, niche, date, date_num}."""

    def __init__(self, client: Any, dim: int = 384, collection: str = COLLECTION) -> None:
        self.c, self.dim, self.collection = client, dim, collection

    def ensure(self) -> None:
        from qdrant_client import models as qm

        if self.c.collection_exists(self.collection):
            return
        self.c.create_collection(
            self.collection, vectors_config=qm.VectorParams(size=self.dim, distance=qm.Distance.COSINE)
        )
        for field, schema in (
            ("source", qm.PayloadSchemaType.KEYWORD),
            ("niche", qm.PayloadSchemaType.KEYWORD),
            ("date_num", qm.PayloadSchemaType.INTEGER),
        ):
            self.c.create_payload_index(self.collection, field_name=field, field_schema=schema)

    def upsert(self, rows: Sequence[dict[str, Any]], vectors: Sequence[list[float]], batch: int = 256) -> None:
        from qdrant_client import models as qm

        points = [
            qm.PointStruct(
                id=point_id(r["chunk_id"]),
                vector=v,
                payload={
                    "chunk_id": r["chunk_id"],
                    "card_id": r["card_id"],
                    "source": r["source"],
                    "niche": r["niche"],
                    "date": r["date"].isoformat() if r["date"] else None,
                    "date_num": date_num(r["date"]),
                },
            )
            for r, v in zip(rows, vectors, strict=True)
        ]
        for i in range(0, len(points), batch):
            self.c.upsert(self.collection, points=points[i : i + batch], wait=True)

    def delete(self, chunk_ids: Iterable[str]) -> None:
        from qdrant_client import models as qm

        ids = [point_id(c) for c in chunk_ids]
        if ids:
            self.c.delete(self.collection, points_selector=qm.PointIdsList(points=ids), wait=True)  # type: ignore[arg-type]

    def search(self, vector: list[float], n: int, filters: dict[str, Any] | None = None) -> list[tuple[str, float]]:
        res = self.c.query_points(
            self.collection, query=vector, query_filter=qdrant_filter(filters or {}), limit=n, with_payload=True
        )
        return [(p.payload["chunk_id"], float(p.score)) for p in res.points]

    def count(self) -> int:
        return int(self.c.count(self.collection, exact=True).count)


def qdrant_filter(f: dict[str, Any]) -> Any:
    from qdrant_client import models as qm

    must: list[Any] = []
    if f.get("source"):
        must.append(qm.FieldCondition(key="source", match=qm.MatchAny(any=list(f["source"]))))
    if f.get("niche"):
        must.append(qm.FieldCondition(key="niche", match=qm.MatchAny(any=list(f["niche"]))))
    lo, hi = date_num(to_date(f.get("date_from"))), date_num(to_date(f.get("date_to")))
    if lo is not None or hi is not None:
        must.append(qm.FieldCondition(key="date_num", range=qm.Range(gte=lo, lte=hi)))
    return qm.Filter(must=must) if must else None


# ----------------------------------------------------------------------------------------------- writer (M6i)
def card_row(c: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "id": c["id"],
        "name": c["name"],
        "one_liner": c.get("summary", ""),
        "problem": c.get("problem", ""),
        "customer": c.get("customer", ""),
        "niche": card_niche(c),
        "niche_tags": list(c.get("niche_tags") or []),
        "stage": c.get("stage", "unknown"),
        "funding_usd": c.get("funding_usd"),
        "source": c["source"],
        "url": c["url"],
        "published_at": to_date(c.get("published_at")),
        "fetched_at": to_datetime(c.get("fetched_at")),
        "canonical_url": c.get("canonical_url"),
        "content_hash": c.get("content_hash") or "",
        "text": c.get("text", ""),
        "payload": c,
        "updated_at": now,
    }


def chunk_rows(c: dict[str, Any]) -> list[dict[str, Any]]:
    d = to_date(c.get("published_at"))
    return [
        {
            "chunk_id": cid,
            "card_id": c["id"],
            "seq": i,
            "text": t,
            "date": d,
            "source": c["source"],
            "niche": card_niche(c),
        }
        for i, (cid, t) in enumerate(card_chunks(c))
    ]


class KbWriter:
    """Idempotent upsert of cards -> kb.cards / kb.card_sources / kb.chunks + Qdrant points (same ids every run).
    Cards whose content_hash is unchanged are skipped entirely (no re-chunk, no re-embed)."""

    def __init__(self, engine: Engine, vectors: QdrantVectors | None, embedder: Embedder, batch: int = 500) -> None:
        self.engine, self.vectors, self.emb, self.batch = engine, vectors, embedder, batch

    def _existing_hashes(self, ids: list[str]) -> dict[str, str]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(cards.c.id, cards.c.content_hash).where(cards.c.id.in_(ids))).all()
        return {r[0]: r[1] for r in rows}

    def upsert_cards(self, all_cards: Iterable[dict[str, Any]], force: bool = False) -> dict[str, int]:
        """`force` rewrites unchanged cards too (needed when the embedder changes)."""
        counts = {"cards_written": 0, "cards_unchanged": 0, "chunks_written": 0, "chunks_deleted": 0}
        items = list(all_cards)
        for i in range(0, len(items), self.batch):
            part = items[i : i + self.batch]
            have = self._existing_hashes([c["id"] for c in part])
            changed = [c for c in part if force or have.get(c["id"]) != (c.get("content_hash") or "")]
            counts["cards_unchanged"] += len(part) - len(changed)
            if changed:
                w, d = self._write(changed)
                counts["cards_written"] += len(changed)
                counts["chunks_written"] += w
                counts["chunks_deleted"] += d
        return counts

    def delete_missing(self, keep: set[str]) -> int:
        """Remove cards that are no longer in the snapshot (e.g. found to be spam later), with chunks and vectors."""
        with self.engine.begin() as conn:
            gone = sorted(set(conn.execute(select(cards.c.id)).scalars()) - keep)
            for i in range(0, len(gone), self.batch):
                part = gone[i : i + self.batch]
                ids = list(conn.execute(select(chunks.c.chunk_id).where(chunks.c.card_id.in_(part))).scalars())
                for t, col in ((chunks, chunks.c.card_id), (card_sources, card_sources.c.card_id), (cards, cards.c.id)):
                    conn.execute(delete(t).where(col.in_(part)))
                if self.vectors is not None:
                    self.vectors.delete(ids)
        return len(gone)

    def last_run(self) -> dict[str, Any] | None:
        q = (
            select(ingestion_runs)
            .where(ingestion_runs.c.status == "done")
            .order_by(ingestion_runs.c.finished_at.desc())
            .limit(1)
        )
        with self.engine.connect() as conn:
            row = conn.execute(q).mappings().first()
        return None if row is None else dict(row)

    def _write(self, part: list[dict[str, Any]]) -> tuple[int, int]:
        now = datetime.now(UTC)
        rows = [chunk_rows(c) for c in part]
        flat = [r for rs in rows for r in rs]
        new_ids = {r["chunk_id"] for r in flat}
        with self.engine.begin() as conn:
            ins = _insert(self.engine, cards)
            data = [card_row(c, now) for c in part]
            upd = {k: ins.excluded[k] for k in data[0] if k != "id"}
            conn.execute(ins.on_conflict_do_update(index_elements=["id"], set_=upd), data)
            src = [
                {
                    "card_id": c["id"],
                    "platform": s.get("platform", c["source"]),
                    "url": s.get("url", c["url"]),
                    "fetched_at": to_datetime(s.get("fetched_at")),
                }
                for c in part
                for s in (
                    c.get("sources") or [{"platform": c["source"], "url": c["url"], "fetched_at": c.get("fetched_at")}]
                )
            ]
            if src:
                conn.execute(
                    _insert(self.engine, card_sources).on_conflict_do_nothing(index_elements=["card_id", "url"]), src
                )
            old = conn.execute(select(chunks.c.chunk_id).where(chunks.c.card_id.in_([c["id"] for c in part]))).scalars()
            stale = sorted(set(old) - new_ids)
            if stale:
                conn.execute(delete(chunks).where(chunks.c.chunk_id.in_(stale)))
            cins = _insert(self.engine, chunks)
            cdata = [{k: r[k] for k in ("chunk_id", "card_id", "seq", "text", "date")} for r in flat]
            conn.execute(
                cins.on_conflict_do_update(
                    index_elements=["chunk_id"], set_={k: cins.excluded[k] for k in ("card_id", "seq", "text", "date")}
                ),
                cdata,
            )
            # Inside the transaction: if Qdrant fails, Postgres rolls back and the next run retries these cards.
            # (After the commit, their unchanged content_hash would hide the missing vectors forever.)
            if self.vectors is not None:
                self.vectors.delete(stale)
                self.vectors.upsert(flat, self.emb.embed([r["text"] for r in flat]))
        return len(flat), len(stale)

    def record_run(self, row: dict[str, Any]) -> None:
        ins = _insert(self.engine, ingestion_runs)
        with self.engine.begin() as conn:
            conn.execute(
                ins.on_conflict_do_update(
                    index_elements=["run_id"], set_={k: ins.excluded[k] for k in row if k != "run_id"}
                ),
                row,
            )

    def counts(self) -> dict[str, int]:
        from sqlalchemy import func

        with self.engine.connect() as conn:
            out = {
                t.name: int(conn.execute(select(func.count()).select_from(t)).scalar_one())
                for t in (cards, card_sources, chunks, ingestion_runs)
            }
        if self.vectors is not None:
            out["qdrant_points"] = self.vectors.count()
        return out
