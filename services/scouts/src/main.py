"""M4 Scouts: scheduled (CronJob: `python -m src.main --source hn`) and on demand (POST /scout).
Raw items are written as JSONL to RAW_DIR (a PVC) and handed to ingestion (M6i). Cursors are saved per source."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header
from pydantic import BaseModel, Field

from ivcommon.config import get_settings
from ivcommon.health import health_router
from ivcommon.http import internal_headers
from ivcommon.internal import internal_app
from ivcommon.metrics import metrics_router

from .sources.base import Source, SourceDown
from .sources.github import GitHub
from .sources.hn import HackerNews
from .sources.producthunt import ProductHunt
from .sources.reddit import Reddit
from .sources.yc import YC

SOURCES: dict[str, type[Source]] = {
    "hn": HackerNews,
    "github": GitHub,
    "producthunt": ProductHunt,
    "yc": YC,
    "reddit": Reddit,
}
RAW_DIR = Path(os.environ.get("RAW_DIR", "/data/raw"))
CURSORS = RAW_DIR / "cursors.json"

app = FastAPI(title="scouts (M4)")
internal_app(app)
app.include_router(health_router("scouts"))
app.include_router(metrics_router())


def _cursors() -> dict[str, str]:
    return json.loads(CURSORS.read_text()) if CURSORS.exists() else {}


async def run_sources(
    names: list[str],
    query: str | None = None,
    max_pages: int = 5,
    run_id: str | None = None,
    factory: Any = None,
    collect: list[dict[str, Any]] | None = None,
    any_words: bool = False,
    write: bool = True,
) -> dict[str, Any]:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    cursors = _cursors()
    report: dict[str, Any] = {}

    async def one(name: str) -> None:
        src: Source = (factory or (lambda n: SOURCES[n](run_id=run_id)))(name)
        src.any_words = any_words
        src.fresh = query is None  # polling for new items since the cursor
        try:
            items, cur = await src.fetch_since(None if query else cursors.get(name), query, max_pages)
        except SourceDown as e:  # one source down -> the others still succeed
            report[name] = {"status": "degraded", "items": 0, "error": str(e)}
            return
        if collect is not None:
            collect.extend(asdict(it) for it in items)
        if not write:
            report[name] = {"status": "ok", "items": len(items)}
            return
        path = RAW_DIR / f"{name}-{int(time.time())}.jsonl"
        with path.open("w") as f:
            for it in items:
                f.write(json.dumps(asdict(it)) + "\n")
        if cur and not query:
            cursors[name] = cur
        report[name] = {"status": "ok", "items": len(items), "file": str(path)}

    await asyncio.gather(*(one(n) for n in names))
    CURSORS.write_text(json.dumps(cursors))
    return report


class ScoutRequest(BaseModel):
    source: str = "all"
    query: str | None = Field(default=None, max_length=200)
    relevant_to: str | None = Field(default=None, max_length=4000)  # the idea text; default: the query
    max_pages: int = Field(default=3, ge=1, le=10)


@app.post("/scout")
async def scout(b: ScoutRequest, x_run_id: str | None = Header(default=None)) -> dict[str, Any]:
    """On demand: search the live sources and hand the items to the KB, so the waiting run can use them at once.
    Only items the KB accepts as related to the idea are kept (also on the raw volume, for the nightly ingestion):
    otherwise one search for a nonsense idea would leave look-alike evidence for it in the knowledge base.
    YC is a bulk dataset without a search, so "all" leaves it to the CronJob."""
    names = ["hn", "github", "producthunt"] if b.source == "all" else [b.source]
    items: list[dict[str, Any]] = []
    report = await run_sources(names, b.query, b.max_pages, x_run_id, collect=items, any_words=True, write=False)
    if items:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(
                f"{get_settings().kb_url}/ingest",
                json={"items": items[:1000], "relevant_to": b.relevant_to or b.query or " "},
                headers=internal_headers(),
            )
            r.raise_for_status()
            kb = r.json()
            urls = set(kb.pop("accepted_urls", []))
            if urls:
                kept = [json.dumps(i) for i in items if i["url"] in urls]
                (RAW_DIR / f"ondemand-{time.time_ns()}.jsonl").write_text("\n".join(kept) + "\n")
            report["kb"] = kb
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, choices=[*SOURCES, "all"])
    ap.add_argument("--max-pages", type=int, default=5)
    ap.add_argument("--query", default=None, help="topic/keyword query (bypasses the cursor)")
    a = ap.parse_args()
    print(
        json.dumps(asyncio.run(run_sources(list(SOURCES) if a.source == "all" else [a.source], a.query, a.max_pages)))
    )
