"""Knowledge-base text helpers shared by M6 (kb service) and M6i (ingestion job).

Both sides must agree byte-for-byte on tokenisation, chunk ids/texts and embeddings, otherwise a chunk written by
the ingestion job would not match the chunk the KB scores at query time. Pure Python, no extra dependencies.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

STOP = set(
    "a an the and or of to in on for with is are was were be it this that by as at from not no your you "
    "we our i my can do does how what".split()
)
TOKEN = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP and len(t) > 1]


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Dependency-free embedder: hashed unigrams + bigrams, sublinear tf, L2-normalised (dim 384).
    Swap for fastembed `BAAI/bge-small-en-v1.5` with EMBEDDER=fastembed."""

    dim = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            tk = tokens(t)
            feats = tk + [f"{a}_{b}" for a, b in zip(tk, tk[1:], strict=False)]
            for f, n in Counter(feats).items():
                h = int(hashlib.md5(f.encode()).hexdigest(), 16)
                v[h % self.dim] += (1 if (h >> 9) & 1 else -1) * (1 + math.log(n))
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


class FastEmbedder:
    dim = 384

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        from fastembed import TextEmbedding  # optional dependency

        self.m = TextEmbedding(model)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self.m.embed(texts)]


def make_embedder(name: str | None) -> Embedder:
    """EMBEDDER env value -> embedder. The KB and the ingestion job must use the same one."""
    return FastEmbedder() if name == "fastembed" else HashingEmbedder()


def chunk_text(text: str, size: int = 350, overlap: int = 50) -> list[str]:
    """~300-500 token chunks with 50-token overlap (words used as a token proxy)."""
    words = text.split()
    if len(words) <= size:
        return [text.strip()] if text.strip() else [""]
    out, start = [], 0
    while start < len(words):
        out.append(" ".join(words[start : start + size]))
        if start + size >= len(words):
            break
        start += size - overlap
    return out


def card_niche(card: dict[str, Any]) -> str | None:
    return card.get("niche") or (card.get("niche_tags") or [None])[0]


def card_chunks(card: dict[str, Any]) -> list[tuple[str, str]]:
    """[(chunk_id, text)] for one card. chunk_id = `card_x#cN`, so a chunk never loses its card id."""
    out = []
    for i, piece in enumerate(chunk_text(card.get("text") or card.get("summary", ""))):
        header = f"{card['name']}. {card.get('summary', '')}" if i == 0 else card["name"]
        out.append((f"{card['id']}#c{i}", f"{header}\n{piece}" if piece not in header else header))
    return out


def to_date(v: Any) -> date | None:
    if v is None or isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def to_datetime(v: Any) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def coverage_stats(cards: list[dict[str, Any]], n_chunks: int, now: datetime | None = None) -> dict[str, Any]:
    """Freshness per source + coverage per niche (KB `GET /stats`, also the input of the M13 drift report)."""
    now = now or datetime.now(UTC)
    by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_niche: dict[str, dict[str, Any]] = defaultdict(lambda: {"cards": 0, "platforms": set()})
    for c in cards:
        by_src[c["source"]].append(c)
        n = card_niche(c) or "unassigned"
        by_niche[n]["cards"] += 1
        by_niche[n]["platforms"].add(c["source"])
    sources = {}
    for s, group in by_src.items():
        fetched = [_aware(to_datetime(c["fetched_at"])) for c in group if c.get("fetched_at")]
        recent = sum(1 for f in fetched if now - f <= timedelta(days=30))
        sources[s] = {
            "cards": len(group),
            "newest_fetched_at": max(fetched).isoformat() if fetched else None,
            "pct_last_30d": round(100 * recent / len(group), 1) if group else 0.0,
        }
    return {
        "total_cards": len(cards),
        "total_chunks": n_chunks,
        "sources": sources,
        "niches": {n: {"cards": v["cards"], "platforms": sorted(v["platforms"])} for n, v in by_niche.items()},
    }


def _aware(d: datetime | None) -> datetime:
    assert d is not None
    return d if d.tzinfo else d.replace(tzinfo=UTC)
