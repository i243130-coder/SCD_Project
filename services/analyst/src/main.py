"""M7 Niche & Trend Analyst: GET /niches, GET /niches/{id}/series, GET /gaps?niche=, POST /recompute."""

from __future__ import annotations

import asyncio
import os
import re
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from ivcommon.health import health_router
from ivcommon.internal import internal_app
from ivcommon.metrics import metrics_router

from .cluster import cluster, name_niches, vectorise
from .gaps import find_gaps
from .trends import classify, monthly_series, slope


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    warm = asyncio.create_task(run_in_threadpool(state))  # clustering takes a while: /ready turns true after it
    yield
    warm.cancel()


async def _ready() -> bool:
    return getattr(app.state, "data", None) is not None


app = FastAPI(title="analyst (M7)", lifespan=lifespan)
internal_app(app)
app.include_router(health_router("analyst", {"niches_computed": _ready}))
app.include_router(metrics_router())
SNAPSHOT = os.environ.get("KB_SNAPSHOT", "/data/snapshot/cards.jsonl.gz")


def compute(cards: list[dict[str, Any]], end: datetime | None = None) -> dict[str, Any]:
    end_d = (end or datetime.now(UTC)).date()
    assign = cluster(cards, vectorise(cards))
    meta = name_niches(cards, assign)
    by: dict[str, list[dict[str, Any]]] = {g: [] for g in meta}
    for c in cards:
        by[assign[c["id"]]].append(c)
    sizes = sorted(m["size"] for m in meta.values())
    q75 = sizes[int(0.75 * (len(sizes) - 1))] if sizes else 0
    niches, series, gaps = [], {}, {}
    for g, m in meta.items():
        s = monthly_series(by[g], end_d)
        sl = slope([x["launches"] + x["mentions"] for x in s])
        niches.append({**m, "trend_slope": round(sl, 4), "status": classify(sl, m["size"], q75)})
        series[g] = s
        gaps[g] = find_gaps(by[g], g)
    return {
        "niches": sorted(niches, key=lambda n: -n["size"]),
        "series": series,
        "gaps": gaps,
        "computed_at": datetime.now(UTC).isoformat(),
    }


_LOCK = threading.Lock()


def state(fresh: bool = False) -> dict[str, Any]:
    """Niches, series and gaps; computed once, in a worker thread. The old result keeps serving during a recompute."""
    st = getattr(app.state, "data", None)
    if st is not None and not fresh:
        return st  # type: ignore[no-any-return]
    with _LOCK:
        st = getattr(app.state, "data", None)
        if st is not None and not fresh:
            return st  # type: ignore[no-any-return]
        cards: list[dict[str, Any]] = []
        if os.path.exists(SNAPSHOT):
            import gzip
            import json

            with gzip.open(SNAPSHOT, "rt", encoding="utf-8") as f:
                cards = [json.loads(line) for line in f if line.strip()]
        st = app.state.data = compute(cards)
    return st  # type: ignore[no-any-return]


def matched_words(q: str, *texts: str) -> int:
    """How many words of the request appear as whole words ("art" does not match "startup")."""
    have = {w.rstrip("s") for t in texts for w in re.findall(r"[a-z0-9]+", t.lower())}
    return len({w.rstrip("s") for w in re.findall(r"[a-z0-9]+", q.lower()) if len(w) > 1} & have)


@app.get("/niches")
async def niches(q: str | None = None) -> list[dict[str, Any]]:
    """With `q`, only the niches whose name or keywords contain a word of it, best match first (possibly none)."""
    all_n: list[dict[str, Any]] = (await run_in_threadpool(state))["niches"]
    if not q:
        return all_n
    hits = [{**n, "match": matched_words(q, n["name"], *n.get("keywords", []))} for n in all_n]
    return sorted((n for n in hits if n["match"]), key=lambda n: -n["match"])


@app.get("/niches/{niche_id}/series")
async def niche_series(niche_id: str) -> list[dict[str, Any]]:
    s = (await run_in_threadpool(state))["series"].get(niche_id)
    if s is None:
        raise HTTPException(404, "unknown niche")
    return s  # type: ignore[no-any-return]


@app.get("/gaps")
async def get_gaps(niche: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    """`q` keeps the gaps that mention a word of the request."""
    g = (await run_in_threadpool(state))["gaps"]
    out: list[dict[str, Any]] = g.get(niche, []) if niche else [x for v in g.values() for x in v]
    return [x for x in out if matched_words(q, x["description"])] if q else out


@app.post("/recompute")
async def recompute() -> dict[str, Any]:
    return {"niches": len((await run_in_threadpool(state, True))["niches"])}
