"""Sample (idea, evidence, dimension) triples from the KB: real cards as ideas, evidence from KB /search.
>= 300 examples over all six dimensions; evidence sets are thinned/strengthened to reach rare score levels.
Ideas from eval/labelled/ (the tuning set) are EXCLUDED.
    python jobs/finetune/build_dataset.py --snapshot data/snapshot/cards.jsonl.gz --kb http://localhost:8000 --n 360"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import random
import re
from pathlib import Path
from typing import Any

from common import DIMS, ROOT, filter_spam, labelled_ideas, norm, write_jsonl


def is_product_idea(c: dict[str, Any]) -> bool:
    """Only cards that describe a product make useful training ideas: GitHub repos and Show HN launches with a real
    description. Ask/Tell HN chatter made the teacher model abstain on 66% of rows (vs 38% for GitHub repos) on the
    first 2026-12-06 draft run, so it is left out."""
    text = c.get("text", "")
    if len(text) < 40:
        return False
    if c.get("source") == "github":
        return True
    return c.get("source") == "hackernews" and c.get("name", "").lower().startswith("show hn")


def evidence_query(c: dict[str, Any]) -> str:
    """Search text for an idea's evidence: name + summary without the "Show HN:" prefix, HTML, links or greetings
    (those matched unrelated cards on keyword search)."""
    name = re.sub(r"^(show|launch) hn\s*:\s*", "", c["name"], flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", f"{name} {c.get('summary', '')}"))
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\b(hey|hi) hn\b[,!]?", " ", t, flags=re.I)
    return " ".join(t.split())[:200]


def build(
    cards: list[dict[str, Any]], search: Any, n: int, seed: int = 13, exclude: set[str] | None = None
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    cards, _ = filter_spam(cards)  # old snapshots may still hold spam repos
    exclude = exclude if exclude is not None else labelled_ideas()
    pool = [
        c
        for c in cards
        if is_product_idea(c)
        and norm(f"{c['name']} {c.get('summary', '')}") not in exclude
        and norm(c.get("summary", "")) not in exclude
    ]
    rng.shuffle(pool)
    out: list[dict[str, Any]] = []
    i = 0
    while len(out) < n and pool:
        c = pool[i % len(pool)]
        dim = DIMS[len(out) % len(DIMS)]
        ev = search(evidence_query(c), 8)
        ev = [e for e in ev if e["card_id"] != c["id"]]
        strength = (len(out) // len(DIMS)) % 4  # 0: none, 1: thin, 2: medium, 3: strong -> covers rare levels
        k = [0, 1, 3, 6][strength]
        out.append(
            {
                "idea_id": c["id"],
                "idea": f"{c['name']}: {c.get('summary', '')}",
                "dimension": dim,
                "evidence": ev[:k],
                "evidence_strength": strength,
            }
        )
        i += 1
    return out


def main() -> None:
    import httpx

    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=str(ROOT / "data/snapshot/cards.jsonl.gz"))
    ap.add_argument("--kb", default="http://localhost:8000")
    ap.add_argument("--n", type=int, default=360)
    # keyword (BM25) measured best on the real KB (decision record 0004 update): Recall@5 0.781 vs 0.611 hybrid_rerank
    ap.add_argument("--mode", default="keyword", choices=["keyword", "vector", "hybrid", "hybrid_rerank"])
    a = ap.parse_args()
    with gzip.open(a.snapshot, "rt") as f:
        cards = [json.loads(line) for line in f if line.strip()]

    def search(q: str, k: int) -> list[dict[str, Any]]:
        return httpx.post(f"{a.kb}/search", json={"query": q, "k": k, "mode": a.mode}, timeout=30).json()["results"]

    cards, spam = filter_spam(cards)
    rows = build(cards, search, a.n)
    write_jsonl(Path(__file__).parent / "data/raw/candidates.jsonl", rows)
    print(f"{len(rows)} candidates written (unlabelled); spam cards left out of the pool: {sum(spam.values())} {spam}")


if __name__ == "__main__":
    main()
