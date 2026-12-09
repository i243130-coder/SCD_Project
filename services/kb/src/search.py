"""Hybrid search: keyword (BM25) top 50 + vector top 50 -> Reciprocal Rank Fusion (k=60) -> rerank top 30 -> k."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any, Literal

from ivcommon.schemas.core import EvidenceItem

from .index import Chunk, Index, stem, tokens
from .rerank import LexicalReranker, Reranker

Mode = Literal["keyword", "vector", "hybrid", "hybrid_rerank"]
RRF_K = 60
# A word found in more than this share of all chunks (app, tool, open, source, build...) says nothing about the topic.
COMMON_SHARE = 0.05
# A related chunk must share at least this part of the idea's rarity-weighted (IDF) topic words. Lowest value at which
# none of 12 nonsense ideas passed the evidence gate (docs/report/evidence/relevance-rule.txt); never tuned on verdicts.
MIN_IDF_SHARE = 0.25
# Live scouting searches the web for the idea's own words, so coincidences are certain, not accidental. Lowest value in
# the same sweep at which no card of the whole corpus matched any nonsense idea.
MIN_IDF_SHARE_SCOUTED = 0.40


def rrf(*rankings: list[int], k: int = RRF_K) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, idx in enumerate(ranking):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def best_quote(text: str, query: str, limit: int = 300) -> str:
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]
    if not sents:
        return text[:limit]
    q = set(tokens(query))
    best = max(sents, key=lambda s: (len(q & set(tokens(s))), -len(s)))
    return best[:limit]


def search_chunks(
    idx: Index,
    query: str,
    k: int = 10,
    filters: dict[str, Any] | None = None,
    mode: Mode = "hybrid_rerank",
    reranker: Reranker | None = None,
) -> list[Chunk]:
    # each ranking scans the whole corpus on the memory backend: compute only what the mode uses
    kw = [i for i, _ in idx.keyword(query, 50, filters)] if mode != "vector" else []
    vec = [i for i, _ in idx.vector(query, 50, filters)] if mode != "keyword" else []
    if mode == "keyword":
        order = kw
    elif mode == "vector":
        order = vec
    else:
        order = [i for i, _ in rrf(kw, vec)]
        if mode == "hybrid_rerank":
            top = order[:30]
            scores = (reranker or LexicalReranker()).score(query, [idx.chunk(i) for i in top])
            rrf_pos = {i: p for p, i in enumerate(top)}
            order = [i for i, _ in sorted(zip(top, scores, strict=False), key=lambda x: (-x[1], rrf_pos[x[0]]))]
    return [idx.chunk(i) for i in order[:k]]


def topic_words(idx: Index, text: str) -> dict[str, float]:
    """Stems of the words that say what `text` is about, with their rarity (IDF): no stop words, no words common to
    the whole corpus."""
    words = sorted(set(tokens(text)))
    share, n = idx.doc_share(words), max(1, idx.n_chunks())
    return {stem(w): math.log(1 + n / (1 + share[w] * n)) for w in words if share[w] <= COMMON_SHARE}


def keep_relevant(idx: Index, chunks: list[Chunk], text: str) -> list[Chunk]:
    """Nearest-neighbour search always returns k results, even for nonsense. Evidence must be about the idea, or the
    evidence gate (3 sources on 2 platforms) can never fail. Without any topic word nothing counts as evidence."""
    words = topic_words(idx, text)
    return [c for c in chunks if related(words, c.toks)]


def related(words: dict[str, float], toks: list[str], min_share: float = MIN_IDF_SHARE) -> bool:
    """Two ordinary words ("patterns", "send") appear together in unrelated long texts by chance, so the shared words
    must also carry enough of the idea's rarity."""
    shared = words.keys() & {stem(t) for t in toks}
    need = 1 if len(words) <= 3 else 2
    return len(shared) >= need and sum(words[w] for w in shared) >= min_share * sum(words.values())


def dedupe_cards(chunks: list[Chunk], k: int) -> list[Chunk]:
    seen, out = set(), []
    for c in chunks:
        if c.card_id in seen:
            continue
        seen.add(c.card_id)
        out.append(c)
        if len(out) >= k:
            break
    return out


def quote_for(c: Chunk, query: str, limit: int = 300) -> str:
    """A product is quoted from its start, "Name. What it does": without the name nobody can tell which product it is.
    Everything else is quoted by its best sentence."""
    if c.source in ("yc", "github", "producthunt") or re.match(r"\s*(show|launch) hn\b", c.text, re.I):
        head, _, rest = c.text.partition("\n")
        # the header is "Name. Summary"; later chunks only have the name there
        return " ".join((head if len(head.split()) >= 8 or not rest else c.text).split())[:limit]
    return best_quote(c.text, query, limit)


def to_evidence(chunks: list[Chunk], query: str) -> list[EvidenceItem]:
    now = datetime.now(UTC)
    return [
        EvidenceItem(
            evidence_id=c.chunk_id,
            card_id=c.card_id,
            quote=quote_for(c, query),
            source=c.source,
            url=c.url,
            retrieved_at=now,
            published_at=c.published_at,
        )  # type: ignore[arg-type]
        for c in chunks
    ]
