# 0004 — Hybrid search (BM25 + vector, RRF) with reranking for the knowledge base

- **Status:** Proposed — numbers below are from the **synthetic CI fixture** only. TODO(human): re-measure on the real
  KB with the human-confirmed queries and update this record before accepting it.
- **Context:** R-M6 requires hybrid search + reranking, measured on ≥ 20 hand-written queries.
- **Options:** (1) vector only, (2) keyword (BM25) only, (3) hybrid with RRF fusion, (4) hybrid + rerank.
- **Decision:** (4) hybrid + rerank is the configured default (`mode=hybrid_rerank`), gated in CI.
- **Why (measured 2026-11-27, `python eval/retrieval/metrics.py`, 25 proposed queries, 30 synthetic cards):**

  | Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 |
  |---|---|---|---|---|
  | vector | 0.947 | 0.987 | 0.980 | 0.959 |
  | keyword | 0.987 | 0.987 | 1.000 | 0.980 |
  | hybrid | 0.987 | 0.987 | 1.000 | 0.979 |
  | hybrid_rerank | 0.973 | 0.987 | 0.980 | 0.964 |

  On this small fixture the dependency-free lexical reranker is slightly *worse* than plain hybrid. That is an honest
  finding, not a reason to drop reranking yet: the fixture is tiny and easy. Next step: switch the reranker to the
  fastembed cross-encoder (`RERANKER=crossencoder`) and re-measure on the real KB; if reranking still does not help,
  change the default to `hybrid` and record that here.
- **Cost:** one more ranking pass over the top 30 (~ms for the lexical reranker; more for a cross-encoder).
- **AI use:** Drafted by AI (Claude via Claude Code); numbers produced by running the script; TODO(human): review.

## Update 2026-12-06: real knowledge base (agent-proposed queries, not yet human-confirmed)
`python eval/retrieval/metrics.py data/snapshot/cards.jsonl.gz eval/retrieval/queries_real.yaml`: 3,807 real cards
(HN + GitHub), 26 queries with 104 relevance judgments made by the agent, then pooled (top 5 of every configuration
judged the same way); see the header of `eval/retrieval/queries_real.yaml`.

| Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|
| vector | 0.425 | 0.564 | 0.832 | 0.566 |
| keyword | 0.781 | 0.925 | 0.955 | 0.882 |
| hybrid | 0.695 | 0.777 | 0.891 | 0.750 |
| hybrid_rerank | 0.611 | 0.789 | 0.897 | 0.753 |

- On real data **keyword (BM25) alone is best**; hybrid+rerank (the current default) is clearly worse at Recall@5.
- Cause: the "vector" half is the dependency-free hashing embedder (Recall@5 0.425), not a semantic model, so fusing
  it in adds noise; the lexical reranker then lowers Recall@5 further (0.695 → 0.611), as on the fixture.
- Per query, hybrid loses mostly where a generic word pulls in noise ("self-hosted RSS reader" → other "self-hosted"
  repos; "habit tracker" → other "tracker" repos).
- Bias to keep in mind: the first relevance candidates came from keyword scans, which favours keyword search; pooling
  reduced but cannot remove that.
- **Options (decision pending, TODO(human)):** (a) switch the embedder to fastembed `bge-small` + cross-encoder
  reranker and re-measure (keeps R-M6's hybrid + rerank; needs a ~130 MB model download); (b) make `keyword` the
  default and keep hybrid as an option (simplest, but R-M6 asks for hybrid + reranking); (c) weight BM25 higher in RRF.
  Confirm the queries first: numbers from unconfirmed queries should not drive the decision.

## Update 2026-12-09: new snapshot, both embedders, both rerankers (PROVISIONAL; Status stays Proposed)
**Provisional and not comparable to the 2026-12-06 table above.** The 26 queries are still `status: proposed`, were judged
against another snapshot (3,807 cards) that we do not have, and 89 of their 97 judged card ids exist in ours (48/97 before
re-running the same scouts; `docs/report/evidence/2026-12-08-query-coverage.txt`). The 8 missing ids count as misses; nothing was
dropped or rejudged. **Unjudged cards depress every number**: a correct card that nobody judged counts as irrelevant.

Full KB (17,789 cards), hashing embedder only (`python eval/retrieval/metrics.py data/snapshot/cards.jsonl.gz eval/retrieval/queries_real.yaml`):

| Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|
| vector | 0.306 | 0.414 | 0.519 | 0.369 |
| keyword | 0.466 | 0.553 | 0.699 | 0.531 |
| hybrid | 0.447 | 0.583 | 0.659 | 0.501 |
| hybrid_rerank (lexical) | 0.360 | 0.464 | 0.500 | 0.400 |

bge-small needed about 100 minutes to embed the full KB on 4 CPUs, so the comparison below uses a **5,000-card subset** (all 89
judged cards that exist + a fixed-seed random sample of the others), identical for both embedders. Fewer distractors make all
numbers higher than on the full KB; compare rows only within this table. Container capped at 3 GB / 4 CPUs;
`python eval/retrieval/metrics.py ... --matrix --subset 5000 --only {hashing,fastembed}`; details in
`docs/report/evidence/2026-12-09-retrieval.txt`.

| Embedder | Configuration | Recall@5 | Recall@10 | MRR | nDCG@10 | ms/query (mean) |
|---|---|---|---|---|---|---|
| hashing | vector | 0.440 | 0.526 | 0.766 | 0.528 | 202 |
| hashing | keyword | 0.578 | 0.726 | 0.865 | 0.701 | 71 |
| hashing | hybrid | 0.630 | 0.732 | 0.926 | 0.714 | 257 |
| hashing | hybrid + lexical rerank | 0.495 | 0.628 | 0.792 | 0.601 | 247 |
| hashing | hybrid + cross-encoder | 0.629 | 0.745 | 0.834 | 0.710 | 4,997 |
| bge-small | vector | 0.522 | 0.611 | 0.843 | 0.613 | 185 |
| bge-small | keyword (same as above) | 0.578 | 0.726 | 0.865 | 0.701 | 71 |
| bge-small | hybrid | 0.619 | 0.692 | 0.856 | 0.687 | 254 |
| bge-small | hybrid + lexical rerank | 0.486 | 0.643 | 0.771 | 0.603 | 265 |
| bge-small | hybrid + cross-encoder | 0.595 | 0.739 | 0.813 | 0.692 | 5,300 |

What the numbers say (26 unconfirmed queries; differences of a few points are noise):
- bge-small is a much better *vector* ranker than the hashing embedder (Recall@5 0.522 vs 0.440, MRR 0.843 vs 0.766), but
  once fused with keyword search it gives **no gain** (hybrid Recall@5 0.619 vs 0.630).
- The lexical reranker lowers Recall@5 in both settings (0.630 to 0.495 and 0.619 to 0.486): it should not be the default.
- The cross-encoder is about as good as plain hybrid (Recall@5 0.629 / 0.595; Recall@10 slightly higher) but costs about 5.3 s
  per query on 4 CPUs (30 chunks) against about 0.25 s, and needs an 80 MB model.
- Query-embedding latency of bge-small was not measured (query vectors were cached); bge adds a ~130 MB model and a heavier
  index build (14 s vs 5 s for 5,466 chunks, 2.7 chunks/s on first embedding).

**Recommendation (the team decides, after a human confirms the queries):** make `hybrid` (BM25 + vector, RRF, no rerank) the
default instead of `hybrid_rerank`, keep the hashing embedder, and keep bge-small and the cross-encoder as opt-in options
(`EMBEDDER=fastembed`, `RERANKER=crossencoder`). On this data they do not pay for their size or latency; `keyword` alone is
the simplest alternative and is within noise of hybrid. R-M6 asks for hybrid and reranking to be *measured*, which this record
does; whether to *ship* a reranker is a separate choice. If the team keeps `hybrid_rerank`, use the cross-encoder, not the
lexical reranker.

`fastembed` is pinned as an optional dependency (`fastembed==0.9.1`, `pip install ./libs/common[embeddings]`). CI never downloads
models: `eval/retrieval/test_models_optional.py` uses `pytest.importorskip("fastembed")` and `RUN_MODEL_TESTS=1`.
