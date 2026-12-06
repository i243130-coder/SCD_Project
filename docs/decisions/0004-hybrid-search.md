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
