"""Hybrid index: keyword (BM25) + dense vectors. Chunks always keep their card id (`card_x#cN`).

`Index` is the interface `search.py`, `freshness.py` and the API use. Backends (env KB_BACKEND):
- `memory` (default; tests, the CI retrieval gate, small deployments): `MemoryIndex`, loaded from the card snapshot.
- `postgres`: `pg_backend.StoreIndex` -- Postgres full-text search for the keyword side, Qdrant for the vector side.
Both return `(position, score)` rankings, so fusion, rerank, filters and citations are the same code for both.
"""

from __future__ import annotations

import gzip
import json
import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol

from ivcommon.kbtext import (  # re-exported: the rest of the service and the eval harness import them from here
    STOP,
    Embedder,
    FastEmbedder,
    HashingEmbedder,
    card_chunks,
    card_niche,
    chunk_text,
    tokens,
)
from ivcommon.kbtext import to_date as _d
from ivcommon.kbtext import to_datetime as _dt

__all__ = [
    "STOP",
    "Chunk",
    "Embedder",
    "FastEmbedder",
    "HashingEmbedder",
    "Index",
    "MemoryIndex",
    "chunk_text",
    "load_snapshot",
    "make_chunks",
    "matches",
    "tokens",
]


@dataclass
class Chunk:
    chunk_id: str
    card_id: str
    text: str
    source: str
    url: str
    name: str
    niche: str | None = None
    published_at: date | None = None
    fetched_at: datetime | None = None
    toks: list[str] = field(default_factory=list)


class Index(Protocol):
    """What search, stats and the API need from a backend. Rankings are lists of (position, score);
    `chunk(position)` resolves a position to its Chunk."""

    def keyword(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]: ...
    def vector(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]: ...
    def chunk(self, pos: int) -> Chunk: ...
    def card(self, card_id: str) -> dict[str, Any] | None: ...
    def lookup(self, chunk_ids: list[str]) -> dict[str, str]: ...
    def all_cards(self) -> Iterable[dict[str, Any]]: ...
    def n_cards(self) -> int: ...
    def n_chunks(self) -> int: ...
    def doc_share(self, words: list[str]) -> dict[str, float]: ...  # word -> share of chunks that contain it


def make_chunks(c: dict[str, Any]) -> list[Chunk]:
    return [
        Chunk(
            chunk_id=cid,
            card_id=c["id"],
            text=text,
            source=c["source"],
            url=c["url"],
            name=c["name"],
            niche=card_niche(c),
            published_at=_d(c.get("published_at")),
            fetched_at=_dt(c.get("fetched_at")),
            toks=tokens(text),
        )
        for cid, text in card_chunks(c)
    ]


def stem(w: str) -> str:
    """Tiny suffix stripper (invoices/invoicing -> invoic). Only used to compare words, never shown."""
    if w.endswith("ies") and len(w) > 5:
        return w[:-3] + "y"
    for s in ("ings", "ing", "ers", "er", "ed", "es", "s", "e"):
        if w.endswith(s) and len(w) - len(s) >= 4:
            return w[: -len(s)]
    return w


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def matches(ch: Chunk, f: dict[str, Any]) -> bool:
    """Filter semantics shared by every backend: a date filter excludes chunks without a published date."""
    if f.get("source") and ch.source not in f["source"]:
        return False
    if f.get("niche") and ch.niche not in f["niche"]:
        return False
    if f.get("date_from") and (ch.published_at is None or ch.published_at < _d(f["date_from"])):  # type: ignore[operator]
        return False
    if f.get("date_to") and (ch.published_at is None or ch.published_at > _d(f["date_to"])):  # type: ignore[operator]
        return False
    return True


class MemoryIndex:
    def __init__(self, embedder: Embedder | None = None, k1: float = 1.5, b: float = 0.75) -> None:
        self.emb = embedder or HashingEmbedder()
        self.chunks: list[Chunk] = []
        self.vecs: list[list[float]] = []
        self.df: Counter[str] = Counter()
        self.df_stem: Counter[str] = Counter()
        self.avgdl = 0.0
        self.k1, self.b = k1, b
        self.cards: dict[str, dict[str, Any]] = {}

    def add_cards(self, cards: list[dict[str, Any]]) -> None:
        new: list[Chunk] = []
        for c in cards:
            self.cards[c["id"]] = c
            new += make_chunks(c)
        self.vecs += self.emb.embed([ch.text for ch in new])
        self.chunks += new
        for ch in new:
            self.df.update(set(ch.toks))
            self.df_stem.update({stem(t) for t in ch.toks})
        self.avgdl = sum(len(ch.toks) for ch in self.chunks) / max(1, len(self.chunks))

    def _ok(self, ch: Chunk, f: dict[str, Any]) -> bool:
        return matches(ch, f)

    def keyword(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]:
        q = tokens(query)
        N = len(self.chunks)
        scores = []
        for idx, ch in enumerate(self.chunks):
            if filters and not self._ok(ch, filters):
                continue
            tf = Counter(ch.toks)
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (N - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(ch.toks) / self.avgdl))
            if s > 0:
                scores.append((idx, s))
        return sorted(scores, key=lambda x: (-x[1], x[0]))[:n]

    def vector(self, query: str, n: int = 50, filters: dict[str, Any] | None = None) -> list[tuple[int, float]]:
        qv = self.emb.embed([query])[0]
        scores = [
            (i, cosine(qv, v)) for i, v in enumerate(self.vecs) if not filters or self._ok(self.chunks[i], filters)
        ]
        return sorted(scores, key=lambda x: (-x[1], x[0]))[:n]

    def chunk(self, pos: int) -> Chunk:
        return self.chunks[pos]

    def card(self, card_id: str) -> dict[str, Any] | None:
        return self.cards.get(card_id)

    def lookup(self, chunk_ids: list[str]) -> dict[str, str]:
        want = set(chunk_ids)
        return {c.chunk_id: c.text for c in self.chunks if c.chunk_id in want}

    def all_cards(self) -> Iterable[dict[str, Any]]:
        return self.cards.values()

    def n_cards(self) -> int:
        return len(self.cards)

    def n_chunks(self) -> int:
        return len(self.chunks)

    def doc_share(self, words: list[str]) -> dict[str, float]:
        return {w: self.df_stem[stem(w)] / max(1, len(self.chunks)) for w in words}


def load_snapshot(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="utf-8") as f:  # type: ignore[operator]
        return [json.loads(line) for line in f if line.strip()]
