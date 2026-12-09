"""Retrieval metrics + the 4-configuration comparison (vector / keyword / hybrid / hybrid+rerank)."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "services" / "kb"
MODES = ("vector", "keyword", "hybrid", "hybrid_rerank")


def _kb() -> tuple[Any, Any, Any]:
    sys.path.insert(0, str(KB))
    from src.index import MemoryIndex  # type: ignore[import-not-found]
    from src.search import dedupe_cards, search_chunks  # type: ignore[import-not-found]

    return MemoryIndex, search_chunks, dedupe_cards


def make_reranker(name: str) -> Any:
    """`lexical` = the dependency-free default; `crossencoder` = fastembed ms-marco MiniLM (downloads ~80 MB once)."""
    sys.path.insert(0, str(KB))
    from src import rerank  # type: ignore[import-not-found]

    if name == "crossencoder":
        return rerank.CrossEncoderReranker()
    return rerank.LexicalReranker()


class CachedFastEmbedder:
    """fastembed bge-small with a low memory footprint and a resumable on-disk cache.

    Texts are cut to `max_chars`, embedded in small batches, and every vector is appended to a binary file keyed by
    sha1(text), so a rerun (or a rerun after a crash) only embeds what is missing. Same vectors as FastEmbedder for the
    kept text; the cut only matters for chunks longer than ~2,000 characters (bge-small reads at most 512 tokens)."""

    dim = 384

    def __init__(self, cache_dir: Path, batch: int = 32, max_chars: int = 2000) -> None:
        import hashlib
        import struct

        sys.path.insert(0, str(ROOT / "libs/common"))
        from ivcommon.kbtext import FastEmbedder

        self._h, self._st = hashlib.sha1, struct
        self.inner = FastEmbedder()
        self.batch, self.max_chars = batch, max_chars
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.path = cache_dir / "bge-small-en-v1.5.f32"
        self.cache: dict[bytes, list[float]] = {}
        rec = 20 + 4 * self.dim
        if self.path.exists():
            raw = self.path.read_bytes()
            for off in range(0, len(raw) - rec + 1, rec):
                self.cache[raw[off : off + 20]] = list(struct.unpack(f"{self.dim}f", raw[off + 20 : off + rec]))
        self.fh = self.path.open("ab")

    def embed(self, texts: list[str]) -> list[list[float]]:
        keys = [self._h(t[: self.max_chars].encode()).digest() for t in texts]
        todo = [i for i, k in enumerate(keys) if k not in self.cache]
        for s in range(0, len(todo), self.batch):
            idx = todo[s : s + self.batch]
            vecs = self.inner.m.embed([texts[i][: self.max_chars] for i in idx], batch_size=self.batch)
            for i, v in zip(idx, vecs, strict=True):
                vec = [float(x) for x in v]
                self.cache[keys[i]] = vec
                self.fh.write(keys[i] + self._st.pack(f"{self.dim}f", *vec))
            self.fh.flush()
            if (s // self.batch) % 50 == 0:
                print(f"embedded {s + len(idx)}/{len(todo)} new texts", file=sys.stderr, flush=True)
        return [self.cache[k] for k in keys]


def make_embedder(name: str) -> Any:
    if name == "fastembed":
        return CachedFastEmbedder(ROOT / "data/emb_cache")
    sys.path.insert(0, str(ROOT / "libs/common"))
    from ivcommon.kbtext import make_embedder as make

    return make(name)


def recall_at(ranked: list[str], relevant: set[str], k: int) -> float:
    return len(set(ranked[:k]) & relevant) / len(relevant)


def mrr(ranked: list[str], relevant: set[str]) -> float:
    for i, c in enumerate(ranked, 1):
        if c in relevant:
            return 1 / i
    return 0.0


def ndcg_at(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    dcg = sum(1 / math.log2(i + 1) for i, c in enumerate(ranked[:k], 1) if c in relevant)
    idcg = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(relevant)) + 1))
    return dcg / idcg if idcg else 0.0


def load_cards(cards_path: Path) -> list[dict[str, Any]]:
    text = gzip.decompress(cards_path.read_bytes()).decode() if cards_path.suffix == ".gz" else cards_path.read_text()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _scores(ranked: list[str], rel: set[str]) -> dict[str, float]:
    return {
        "recall@5": recall_at(ranked, rel, 5),
        "recall@10": recall_at(ranked, rel, 10),
        "mrr": mrr(ranked, rel),
        "ndcg@10": ndcg_at(ranked, rel, 10),
    }


def judged_coverage(cards: list[dict[str, Any]], queries: list[dict[str, Any]]) -> dict[str, Any]:
    """How many judged card ids exist in this KB. A judged id that is missing can never be retrieved, so it only
    lowers the numbers; it is reported, never silently dropped."""
    have = {c["id"] for c in cards}
    judged = {i for q in queries for i in q["relevant"]}
    per_query = [
        {"q": q["q"], "judged": len(q["relevant"]), "present": sum(i in have for i in q["relevant"])} for q in queries
    ]
    return {
        "judged_ids": len(judged),
        "present": len(judged & have),
        "missing": sorted(judged - have),
        "queries_with_all_present": sum(p["present"] == p["judged"] for p in per_query),
        "queries_with_none_present": sum(p["present"] == 0 for p in per_query),
        "per_query": per_query,
    }


def run_config(
    idx: Any, queries: list[dict[str, Any]], mode: str, reranker: Any = None, have: set[str] | None = None
) -> dict[str, Any]:
    """One configuration over all queries. Metrics are computed against the full judged set (`as_judged`) and, when
    `have` is given, against the judged ids that exist in the KB (`present_only`; queries with none present left out)."""
    _, search_chunks, dedupe_cards = _kb()
    acc: dict[str, list[dict[str, float]]] = {"as_judged": [], "present_only": []}
    lat: list[float] = []
    search_chunks(idx, queries[0]["q"], k=30, filters=queries[0].get("filters") or {}, mode=mode, reranker=reranker)
    for q in queries:  # one warm-up query above, so model loading is not counted
        t0 = time.perf_counter()
        hits = dedupe_cards(
            search_chunks(idx, q["q"], k=30, filters=q.get("filters") or {}, mode=mode, reranker=reranker), 10
        )
        lat.append((time.perf_counter() - t0) * 1000)
        ranked = [c.card_id for c in hits]
        rel = set(q["relevant"])
        acc["as_judged"].append(_scores(ranked, rel))
        if have is not None and rel & have:
            acc["present_only"].append(_scores(ranked, rel & have))
    out: dict[str, Any] = {}
    for name, rows in acc.items():
        if rows:
            out[name] = {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in rows[0]} | {"n_queries": len(rows)}
    qs = sorted(lat)
    out["latency_ms"] = {
        "mean": round(statistics.fmean(lat), 1),
        "p50": round(statistics.median(lat), 1),
        "p95": round(qs[min(len(qs) - 1, int(0.95 * len(qs)))], 1),
    }
    return out


def component_latency(idx: Any, queries: list[dict[str, Any]], rerankers: dict[str, Any]) -> dict[str, float]:
    """Mean ms per query of each part of a search. `search_chunks` always computes BOTH the keyword and the vector
    ranking, so the per-configuration latency above is nearly the same for every mode; this shows where the time goes
    (in-memory index: a pure-Python scan of every chunk; the Postgres/Qdrant backends behave differently)."""
    qs = [q["q"] for q in queries]
    top = [idx.chunk(i) for i, _ in idx.keyword(qs[0], 30)]

    def mean_ms(fn: Any) -> float:
        fn(qs[0])  # warm-up
        t0 = time.perf_counter()
        for q in qs:
            fn(q)
        return round((time.perf_counter() - t0) * 1000 / len(qs), 1)

    out = {
        "keyword_scan": mean_ms(lambda q: idx.keyword(q, 50)),
        "embed_query": mean_ms(lambda q: idx.emb.embed([q])),
        "vector_total": mean_ms(lambda q: idx.vector(q, 50)),
    }
    for name, rr in rerankers.items():
        out[f"rerank_30_{name}"] = mean_ms(lambda q, rr=rr: rr.score(q, top))
    return out


def evaluate(
    cards_path: Path, queries_path: Path, embedder: Any = None, reranker: Any = None
) -> dict[str, dict[str, float]]:
    """The 4 configurations (vector / keyword / hybrid / hybrid_rerank) with one embedder and one reranker.
    Returns the as-judged numbers per mode (this is what the CI gate reads)."""
    MemoryIndex, _, _ = _kb()
    idx = MemoryIndex(embedder)
    idx.add_cards(load_cards(cards_path))
    queries = yaml.safe_load(queries_path.read_text())["queries"]
    return {m: run_config(idx, queries, m, reranker if m == "hybrid_rerank" else None)["as_judged"] for m in MODES}


def subset_cards(
    cards: list[dict[str, Any]], queries: list[dict[str, Any]], n: int, seed: int = 13
) -> list[dict[str, Any]]:
    """All judged cards that exist, plus a fixed-seed random sample of the other cards, `n` cards in total."""
    judged = {i for q in queries for i in q["relevant"]}
    keep = [c for c in cards if c["id"] in judged]
    rest = sorted((c for c in cards if c["id"] not in judged), key=lambda c: c["id"])
    return keep + random.Random(seed).sample(rest, max(0, n - len(keep)))


def evaluate_matrix(
    cards_path: Path, queries_path: Path, embedders: list[str], rerankers: list[str], subset: int = 0
) -> dict[str, Any]:
    """Every embedder x {vector, keyword, hybrid, hybrid_rerank with each reranker}, with latency per query."""
    MemoryIndex, _, _ = _kb()
    cards = load_cards(cards_path)
    queries = yaml.safe_load(queries_path.read_text())["queries"]
    result: dict[str, Any] = {"coverage": judged_coverage(cards, queries), "n_cards_full_kb": len(cards), "runs": []}
    if subset:
        cards = subset_cards(cards, queries, subset)
        result["subset"] = f"all judged cards present + fixed-seed (13) random distractors = {len(cards)} cards"
    have = {c["id"] for c in cards}
    result["n_cards"] = len(cards)
    for emb_name in embedders:
        t0 = time.perf_counter()
        idx = MemoryIndex(make_embedder(emb_name))
        idx.add_cards(cards)
        build_s = round(time.perf_counter() - t0, 1)
        rr_objs = {n: make_reranker(n) for n in rerankers}
        result.setdefault("components_ms", {})[emb_name] = component_latency(idx, queries, rr_objs) | {
            "index_build_s": build_s,
            "n_chunks": idx.n_chunks(),
        }
        for mode in MODES:
            for rr_name in rerankers if mode == "hybrid_rerank" else [None]:
                r = run_config(idx, queries, mode, rr_objs[rr_name] if rr_name else None, have)
                label = mode if rr_name is None else f"{mode} ({rr_name})"
                result["runs"].append({"embedder": emb_name, "config": label, "index_build_s": build_s} | r)
                print(f"done {emb_name} {label}", file=sys.stderr)
    return result


def markdown(results: dict[str, dict[str, float]]) -> str:
    rows = ["| Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 |", "|---|---|---|---|---|"]
    for m, r in results.items():
        rows.append(f"| {m} | {r['recall@5']:.3f} | {r['recall@10']:.3f} | {r['mrr']:.3f} | {r['ndcg@10']:.3f} |")
    return "\n".join(rows)


def matrix_markdown(res: dict[str, Any]) -> str:
    cov = res["coverage"]
    lines = [
        f"KB: {res['n_cards']} cards"
        + (f" ({res['subset']}; full KB {res['n_cards_full_kb']})" if res.get("subset") else "")
        + f". Judged ids present in the full KB: {cov['present']}/{cov['judged_ids']}; "
        f"queries with every judged id present: {cov['queries_with_all_present']}/{len(cov['per_query'])}.",
        "",
        "As judged (a judged id missing from the KB counts as a miss):",
        "",
        "| Embedder | Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 | ms/query mean | p50 | p95 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in res["runs"]:
        a, lt = r["as_judged"], r["latency_ms"]
        lines.append(
            f"| {r['embedder']} | {r['config']} | {a['recall@5']:.3f} | {a['recall@10']:.3f} | {a['mrr']:.3f} | "
            f"{a['ndcg@10']:.3f} | {lt['mean']} | {lt['p50']} | {lt['p95']} |"
        )
    lines += ["", "Where the time goes (mean ms per query; index build in seconds):", ""]
    for emb_name, comp in res.get("components_ms", {}).items():
        lines.append(f"- {emb_name}: " + ", ".join(f"{k} {v}" for k, v in comp.items()))
    if any("present_only" in r for r in res["runs"]):
        n = res["runs"][0].get("present_only", {}).get("n_queries", 0)
        lines += [
            "",
            f"Only judged ids that exist in this KB ({n} queries have at least one):",
            "",
            "| Embedder | Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 |",
            "|---|---|---|---|---|---|",
        ]
        for r in res["runs"]:
            if "present_only" in r:
                a = r["present_only"]
                lines.append(
                    f"| {r['embedder']} | {r['config']} | {a['recall@5']:.3f} | {a['recall@10']:.3f} | "
                    f"{a['mrr']:.3f} | {a['ndcg@10']:.3f} |"
                )
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cards", nargs="?", default=str(ROOT / "eval/retrieval/fixtures/cards.jsonl"))
    ap.add_argument("queries", nargs="?", default=str(ROOT / "eval/retrieval/queries.yaml"))
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--embedder", choices=["hashing", "fastembed"], help="one embedder (default: hashing)")
    ap.add_argument("--reranker", choices=["lexical", "crossencoder"], default="lexical")
    ap.add_argument(
        "--matrix", action="store_true", help="both embedders x both rerankers, with latency (needs fastembed)"
    )
    ap.add_argument("--only", choices=["hashing", "fastembed"], help="with --matrix: one embedder per process (memory)")
    ap.add_argument("--subset", type=int, default=0, help="with --matrix: embed only this many cards (judged + sample)")
    ap.add_argument("--json-out", help="with --matrix: also write the full result as JSON")
    a = ap.parse_args()
    cards, queries = Path(a.cards), Path(a.queries)
    if a.matrix:
        out = evaluate_matrix(
            cards, queries, [a.only] if a.only else ["hashing", "fastembed"], ["lexical", "crossencoder"], a.subset
        )
        print(matrix_markdown(out))
        if a.json_out:
            Path(a.json_out).write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        raise SystemExit(0)
    res = evaluate(cards, queries, make_embedder(a.embedder) if a.embedder else None, make_reranker(a.reranker))
    print(markdown(res))
    cov = judged_coverage(load_cards(cards), yaml.safe_load(queries.read_text())["queries"])
    print(f"\nJudged ids present in this KB: {cov['present']}/{cov['judged_ids']} (missing ids count as misses)")
    if a.write_baseline:
        (ROOT / "eval/retrieval/baseline.json").write_text(
            json.dumps(
                {
                    "config": "hybrid_rerank",
                    "fixture": str(cards.relative_to(ROOT)),
                    **res["hybrid_rerank"],
                    "all": res,
                },
                indent=2,
            )
            + "\n"
        )
        print("baseline written")
