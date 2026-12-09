"""Make on-demand scout results searchable at once (deep search, §3.2 step 2 "scout on demand").

Uses the ingestion job's own code (same card ids, PII strip, spam filter, near-duplicate merge). The raw items also stay
on the scouts' volume, so the nightly ingestion adds them to the snapshot.
"""

from __future__ import annotations

import importlib.util
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ivcommon.kbstore import KbWriter
from ivcommon.kbstore import cards as cards_table

from .index import Index, MemoryIndex

HERE = Path(__file__).resolve()


@lru_cache
def m6i() -> Any:
    """jobs/ingestion/src/ingest.py: copied next to this file in the image, read from the repo in tests."""
    p = HERE.with_name("m6i_ingest.py")
    if not p.exists():
        p = HERE.parents[3] / "jobs" / "ingestion" / "src" / "ingest.py"
    spec = importlib.util.spec_from_file_location("m6i_ingest", p)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def add_raw(idx: Index, items: list[dict[str, Any]]) -> dict[str, Any]:
    m = m6i()
    ids = {m.card_id(i["url"]) for i in items if i.get("url")}
    names = {m.norm_name(i.get("title") or "") for i in items} - {""}
    if isinstance(idx, MemoryIndex):
        store = m.CardStore([dict(c) for c in idx.cards.values()])
        rep = m.ingest(items, store)
        idx.add_cards([c for cid, c in store.cards.items() if cid not in idx.cards])
        return dict(rep)
    # only the cards these items could touch: same id, or same normalised name (near-duplicate merge)
    with idx.engine.connect() as conn:  # type: ignore[attr-defined]
        touched = [
            r.id
            for r in conn.execute(select(cards_table.c.id, cards_table.c.name))
            if r.id in ids or m.norm_name(r.name) in names
        ]
        have = list(conn.execute(select(cards_table.c.payload).where(cards_table.c.id.in_(touched))).scalars())
    store = m.CardStore([dict(c) for c in have])
    rep = m.ingest(items, store)
    KbWriter(idx.engine, idx.vectors, idx.emb).upsert_cards(store.cards.values())  # type: ignore[attr-defined]
    idx.refresh()  # type: ignore[attr-defined]
    return dict(rep)
