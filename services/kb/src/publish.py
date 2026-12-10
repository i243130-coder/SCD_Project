"""Second half of M6i: card snapshot -> Postgres `kb.*` + Qdrant, then refresh everything that depends on the cards.

Runs after `jobs/ingestion` (same CronJob, next container) and once by hand to load the first snapshot:
    python -m src.publish --snapshot /data/snapshot/cards.jsonl.gz
It lives in the kb image because that image already has the database clients and the same embedder as the search side.

Steps: upsert changed cards, delete cards that left the snapshot, record the run in `kb.ingestion_runs`, then
KB /reload, M7 /recompute and the M13 drift report. Running it twice on the same snapshot writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import Engine, text

from ivcommon.config import get_settings
from ivcommon.http import internal_headers
from ivcommon.kbstore import KbWriter, QdrantVectors, bootstrap, make_engine, make_qdrant
from ivcommon.kbtext import coverage_stats, make_embedder

from .index import load_snapshot

# Verdicts of real users only: smoke tests and the evaluation job repeat fixed ideas and would hide a real shift.
# Discover's child runs are stored as `<run id>-v<n>`.
VERDICTS_SQL = """
SELECT v.verdict, r.created_at >= :since AS recent
FROM verdicts v
JOIN runs r ON r.id = split_part(v.run_id, '-v', 1)
JOIN users u ON u.id = r.user_id
WHERE u.email NOT LIKE 'smoke-%' AND u.email NOT LIKE 'eval-%'
"""


def verdicts_around(engine: Engine, since: datetime | None) -> tuple[list[str], list[str]]:
    """Verdicts from before and after the previous ingestion (both empty on the first run)."""
    if since is None or engine.dialect.name != "postgresql":
        return [], []
    with engine.connect() as conn:
        if conn.execute(text("SELECT to_regclass('public.verdicts')")).scalar_one() is None:
            return [], []
        rows = conn.execute(text(VERDICTS_SQL), {"since": since}).all()
    return [r[0] for r in rows if not r[1]], [r[0] for r in rows if r[1]]


def publish(cards: list[dict[str, Any]], writer: KbWriter, embedder_name: str) -> dict[str, Any]:
    """Write the cards and the run row. Returns the report, including the body for the drift endpoint."""
    if not cards:
        raise ValueError("the snapshot is empty: refusing to delete every card")
    started = datetime.now(UTC)
    prev = writer.last_run()
    details = (prev or {}).get("details") or {}
    before = writer.counts()
    # vectors must all come from one embedder, and a lost Qdrant volume must be refilled
    force = bool(prev) and (
        details.get("embedder") != embedder_name or before.get("qdrant_points", 0) < before["chunks"]
    )
    counts = writer.upsert_cards(cards, force=force)
    removed = writer.delete_missing({c["id"] for c in cards})
    after = writer.counts()
    stats = coverage_stats(cards, after["chunks"])
    old, new = verdicts_around(writer.engine, (prev or {}).get("finished_at"))
    writer.record_run(
        {
            "run_id": f"ing_{uuid.uuid4().hex[:12]}",
            "source": ",".join(sorted(stats["sources"])),
            "added": max(0, after["cards"] + removed - before["cards"]),
            "updated": counts["cards_written"] - max(0, after["cards"] + removed - before["cards"]),
            "dropped": removed,
            "merged": sum(1 for c in cards if len({s["platform"] for s in c.get("sources") or []}) > 1),
            "started_at": started,
            "finished_at": datetime.now(UTC),
            "status": "done",
            "details": {"embedder": embedder_name, "stats": stats},
        }
    )
    drift = {"prev_stats": details.get("stats", {}), "cur_stats": stats, "prev_verdicts": old, "cur_verdicts": new}
    return {**counts, "cards_removed": removed, "forced": force, "totals": after, "drift": drift}


def notify(drift: dict[str, Any]) -> dict[str, str]:
    """Best effort: the cards are already stored, so a service that is down only refreshes later."""
    s = get_settings()
    out = {}
    for name, url, body in (
        ("kb_reload", f"{s.kb_url}/reload", None),
        ("analyst_recompute", f"{s.analyst_url}/recompute", None),
        ("drift_report", f"{s.agentops_url}/drift", drift),
    ):
        try:
            r = httpx.post(url, json=body, headers=internal_headers(), timeout=600)
            out[name] = str(r.status_code)
        except httpx.HTTPError as e:
            out[name] = e.__class__.__name__
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=os.environ.get("KB_SNAPSHOT", "/data/snapshot/cards.jsonl.gz"))
    a = ap.parse_args()
    name = os.environ.get("EMBEDDER") or "hashing"
    emb = make_embedder(name)
    engine = make_engine()
    bootstrap(engine)
    vectors = QdrantVectors(make_qdrant(), dim=emb.dim)
    vectors.ensure()
    rep = publish(load_snapshot(a.snapshot), KbWriter(engine, vectors, emb), name)
    rep["notified"] = notify(rep.pop("drift"))
    print(json.dumps(rep))
    return 0 if all(v == "200" for v in rep["notified"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
