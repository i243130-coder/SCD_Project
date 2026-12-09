"""M6 Knowledge Base: POST /search, GET /cards/{id}, POST /evidence/lookup, GET /stats, POST /reload.

KB_BACKEND=memory (default) loads the card snapshot into `MemoryIndex`; KB_BACKEND=postgres reads `kb.*` in Postgres
(keyword FTS) + Qdrant (vectors) through `pg_backend.StoreIndex`. Same endpoints and responses either way.
Index calls may block on the database, so they run in the threadpool.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from ivcommon.cachekeys import cache_key
from ivcommon.health import health_router
from ivcommon.internal import internal_app
from ivcommon.kbtext import make_embedder
from ivcommon.metrics import CACHE_HITS, CACHE_MISSES, LATENCY, metrics_router

from .freshness import stats
from .index import Index, MemoryIndex, load_snapshot, tokens
from .live_ingest import add_raw
from .search import (
    COMMON_SHARE,
    MIN_IDF_SHARE_SCOUTED,
    dedupe_cards,
    keep_relevant,
    related,
    search_chunks,
    to_evidence,
    topic_words,
)

log = logging.getLogger("kb")


@asynccontextmanager
async def lifespan(a: FastAPI) -> AsyncIterator[None]:
    if getattr(a.state, "redis", None) is None and os.environ.get("REDIS_URL"):
        import redis.asyncio as aioredis

        a.state.redis = aioredis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2)
    yield


app = FastAPI(title="kb (M6)", lifespan=lifespan)
internal_app(app)
SNAPSHOT = os.environ.get("KB_SNAPSHOT", "/data/snapshot/cards.jsonl.gz")


def backend() -> str:
    return os.environ.get("KB_BACKEND", "memory").lower()


def build_index() -> tuple[Index, str]:
    emb = make_embedder(os.environ.get("EMBEDDER"))
    if backend() == "postgres":
        from .pg_backend import open_store_index

        store = open_store_index(emb)
        return store, store.snapshot_id()
    idx = MemoryIndex(emb)
    if os.path.exists(SNAPSHOT):
        idx.add_cards(load_snapshot(SNAPSHOT))
    return idx, _snapshot_id()


def get_index() -> Index:
    idx = getattr(app.state, "index", None)
    if idx is None:
        idx, app.state.snapshot_id = build_index()
        app.state.index = idx
    return idx  # type: ignore[no-any-return]


def _snapshot_id() -> str:
    if not os.path.exists(SNAPSHOT):
        return "empty"
    st = os.stat(SNAPSHOT)
    return hashlib.sha1(f"{st.st_size}-{st.st_mtime}".encode()).hexdigest()[:10]


async def _ready() -> bool:
    return await run_in_threadpool(lambda: get_index().n_cards() > 0)


app.include_router(health_router("kb", {"index_loaded": _ready}))
app.include_router(metrics_router())


class Filters(BaseModel):
    date_from: str | None = None
    date_to: str | None = None
    source: list[str] = []
    niche: list[str] = []


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=10, ge=1, le=50)
    filters: Filters = Filters()
    mode: str = "hybrid_rerank"
    per_card: bool = True
    # keep only results that share enough topic words with this text (the idea); None = plain ranked search
    relevant_to: str | None = Field(default=None, max_length=4000)


async def _cache_get(redis: Any, key: str) -> Any:
    """The cache is optional: a Redis outage must not stop search."""
    try:
        return await redis.get(key)
    except RedisError as e:
        log.warning("retrieval cache not read: %s", e.__class__.__name__)
        return None


@app.post("/search")
async def search(req: SearchRequest) -> dict[str, Any]:
    t0 = time.perf_counter()
    idx = await run_in_threadpool(get_index)
    redis = getattr(app.state, "redis", None)
    f = req.filters.model_dump(exclude_none=True)
    f = {k: v for k, v in f.items() if v}
    key = cache_key(
        "retrieval",
        query=[req.query, req.k, req.mode, req.per_card, req.relevant_to],
        filters=f,
        kb_snapshot_id=getattr(app.state, "snapshot_id", "x"),
    )
    if redis is not None:
        hit = await _cache_get(redis, key)
        if hit:
            CACHE_HITS.labels("retrieval").inc()
            return {"results": json.loads(hit), "cache_hit": True}
        CACHE_MISSES.labels("retrieval").inc()
    k = req.k * 3 if req.per_card else req.k
    chunks = await run_in_threadpool(search_chunks, idx, req.query, k, f, req.mode)  # type: ignore[arg-type]
    if req.relevant_to is not None:
        chunks = await run_in_threadpool(keep_relevant, idx, chunks, req.relevant_to)
    if req.per_card:
        chunks = dedupe_cards(chunks, req.k)
    results = [e.model_dump(mode="json") for e in to_evidence(chunks, req.query)]
    if redis is not None:
        try:
            await redis.set(key, json.dumps(results), ex=86400)
        except RedisError as e:
            log.warning("retrieval cache not written: %s", e.__class__.__name__)
    LATENCY.labels("kb_search").observe(time.perf_counter() - t0)
    return {"results": results, "cache_hit": False}


@app.get("/cards/{card_id}")
async def card(card_id: str) -> dict[str, Any]:
    c = await run_in_threadpool(lambda: get_index().card(card_id))
    if c is None:
        raise HTTPException(404, "unknown card")
    return c


class Lookup(BaseModel):
    ids: list[str]


@app.post("/evidence/lookup")
async def lookup(b: Lookup) -> dict[str, Any]:
    texts = await run_in_threadpool(lambda: get_index().lookup(b.ids))
    found = {i: texts[i][:4000] for i in b.ids if i in texts}
    return {"found": found, "missing": [i for i in b.ids if i not in texts]}


@app.post("/evidence/links")
async def links(b: Lookup) -> dict[str, dict[str, str]]:
    """Where each piece of evidence comes from, for the links on the verdict card. Unknown ids are left out."""

    def load() -> dict[str, dict[str, str]]:
        idx = get_index()
        cards = {i: idx.card(i.split("#")[0]) for i in b.ids}
        return {
            i: {"url": c["url"], "source": c["source"], "name": c.get("name") or ""}
            for i, c in cards.items()
            if c
            and c["url"].startswith(("https://", "http://"))  # scraped data: never hand a javascript: link to the UI
        }

    return await run_in_threadpool(load)


class RawItems(BaseModel):
    items: list[dict[str, Any]] = Field(max_length=1000)
    relevant_to: str = Field(min_length=1, max_length=4000)  # the idea the items were scouted for


@app.post("/ingest")
async def ingest(b: RawItems) -> dict[str, Any]:
    """Internal (M4 only, after an on-demand scout): add raw items to the live index."""
    idx = await run_in_threadpool(get_index)
    words = await run_in_threadpool(topic_words, idx, b.relevant_to)
    items = [
        i
        for i in b.items
        if related(words, tokens(f"{i.get('title') or ''} {i.get('text') or ''}"), MIN_IDF_SHARE_SCOUTED)
    ]
    rep = await run_in_threadpool(add_raw, idx, items) if items else {"added": 0}
    rep |= {"received": len(b.items), "accepted_urls": [i.get("url") for i in items]}
    if backend() == "postgres":
        app.state.snapshot_id = await run_in_threadpool(idx.snapshot_id)  # type: ignore[attr-defined]
    else:
        app.state.snapshot_id = f"{getattr(app.state, 'snapshot_id', 'x')[:10]}+{idx.n_cards()}"
    return rep


class TextIn(BaseModel):
    text: str = Field(max_length=4000)


@app.post("/topic_words")
async def get_topic_words(b: TextIn) -> dict[str, list[str]]:
    """The words that say what a text is about, rarest first (search terms for an on-demand scout)."""
    idx = await run_in_threadpool(get_index)
    words = list(dict.fromkeys(tokens(b.text)))
    share = await run_in_threadpool(idx.doc_share, words)
    return {"words": sorted((w for w in words if share[w] <= COMMON_SHARE), key=lambda w: share[w])}


@app.get("/snapshot")
async def snapshot() -> dict[str, str]:
    """Id of the loaded card set. Part of the verdict cache key, so a verdict never outlives the cards behind it."""
    await run_in_threadpool(get_index)
    return {"snapshot_id": str(getattr(app.state, "snapshot_id", "unknown"))}


@app.get("/stats")
async def get_stats() -> dict[str, Any]:
    return await run_in_threadpool(lambda: stats(get_index()))


@app.post("/reload")
async def reload() -> dict[str, Any]:
    """Called by the ingestion job after a run: rebuild the memory index / drop the Postgres chunk cache."""
    app.state.index = None
    idx = await run_in_threadpool(get_index)
    return {"backend": backend(), "cards": await run_in_threadpool(idx.n_cards)}
