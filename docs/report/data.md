# Knowledge base: real data collection (report §4)

Collected 2026-12-04 (HN, GitHub, YC) and re-collected for HN and GitHub on 2026-12-08 on Talha's laptop, by the coding
agent (Claude via Claude Code), **without Docker for the scouts**: M5 tools ran locally (uvicorn, in-memory Redis via
fakeredis) and every scout request went through its `/fetch` (allow-list, robots.txt, rate limit). `GITHUB_TOKEN` came
from `gh auth token` as an environment variable only. Raw files and the snapshot live in `data/` (git-ignored, never
committed; text from HN, GitHub and YC stays local). Evidence files with the commands and outputs are in
`docs/report/evidence/` (counts and repo URLs, no post text).

An earlier version of this page described a first collection on Muhammad Zain's laptop (3,807 cards from HN and GitHub,
2026-12-06). That snapshot is not available on this machine; the numbers below are for the new snapshot.

## Commands
```bash
# M5 tools on 127.0.0.1:18005 (in-memory Redis), TOOLS_URL=http://127.0.0.1:18005 RAW_DIR=data/raw
python -m src.main --source yc                                  # services/scouts, YC_MAX_ITEMS=700, see 0007-yc-source.md
python -m src.main --source hn --query "<topic>" ...            # 8 files of topic queries, 2026-12-04
python -m src.main --source github --query "topic:<topic>" ...  # 11 files of topic queries, 2026-12-04
# 2026-12-08 re-run of the first collection's scouts, into data/raw_rerun, then copied to data/raw:
python -m src.main --source hn --max-pages 10
python -m src.main --source github --max-pages 10
python -m src.main --source github --query topic:{productivity,developer-tools,education,self-hosted} --max-pages 5
# ingestion (idempotent; run it as often as you like)
python jobs/ingestion/src/ingest.py --raw-dir data/raw --snapshot data/snapshot/cards.jsonl.gz
cd jobs/ingestion && python -m src.stats ../../data/snapshot/cards.jsonl.gz     # counts, dates, PII and spam check
```
The `iv-test:local` container (python 3.12) was used with `PYTHONPATH=libs/common`; see
`docs/report/evidence/2026-12-08-ingestion.txt`.

## Raw items and cards
| Stage | HN | GitHub | YC | Total |
|---|---|---|---|---|
| Raw lines in `data/raw/*.jsonl` (26 files) | 14,758 | 8,762 | 700 | 24,220 |
| Distinct raw items (same source + id fetched in several runs counted once) | 12,282 | 5,285 | 700 | 18,267 |
| After the spam filter (113 GitHub items dropped) | 12,282 | 5,172 | 700 | 18,154 |
| **Cards** (items sharing a URL or a cross-platform name become one card) | **11,945** | **5,172** | **672** | **17,789** |

- Run 1 on an empty snapshot: added 17,789 · updated 263 (an item whose URL is already a card from another item) ·
  cross-platform merges 102 · invalid 0.
- **Re-runs are idempotent**: runs 2 and 3 on the same files: added 0, updated 0, merged 0, and a byte-identical
  snapshot file (same sha256). See "Bug found and fixed" below for why this needed two fixes.
- Cards seen on 2+ platforms: 101. E-mail addresses left after PII scrubbing: 0; @user mentions left: 0.
- Cards with < 40 characters of text: 207 (HN 90, GitHub 112, YC 5; mostly repos without a description).

| Source | Cards | Share | Published range |
|---|---|---|---|
| hackernews | 11,945 | 67.1% | 2008-02-07 → 2026-12-08 |
| github | 5,172 | 29.1% | 2024-01-03 → 2026-12-04 |
| yc | 672 | 3.8% | 2025-02-14 → 2026-11-09 |

**Balance.** Hacker News dominates (two thirds of the cards). The HN topic queries use Algolia's best-match search over
all time, hence the 2008 start, and each query returns up to 2,000 items; GitHub is limited to repos created since 2024
with at least 50 stars, and YC is a fixed list capped at the 700 most recent companies. This skew matters for search
(HN is mostly Ask HN chatter, which is why `build_dataset.py` only samples GitHub repos and Show HN launches) and for
the evidence gate (it needs 3 sources on 2 platforms, which any single source cannot give). We did not rebalance; a cap
per source in the KB is a possible follow-up.

## Freshness and coverage
Computed with `ivcommon.kbtext.coverage_stats` (the same function behind the KB's `GET /stats`) on the snapshot of 2026-12-08:

| Source | Cards | Newest `fetched_at` | Fetched in last 30 days |
|---|---|---|---|
| hackernews | 11,945 | 2026-12-08T14:38Z | 100% |
| github | 5,172 | 2026-12-08T14:38Z | 100% |
| yc | 672 | 2026-12-08T14:38Z | 100% |

`fetched_at` is the ingestion time, so 100% only means the snapshot is new; real age is the **published** range in the table
above (HN back to 2008, GitHub since 2024, YC since 2025). Niche coverage: 1,221 niche labels, but 12,178 of 17,789 cards (68%)
have no niche (HN items carry no tags; GitHub topics and YC tags supply the rest); only 1 niche is seen on 2+ platforms.
Niche assignment is therefore the weakest part of coverage and is not claimed as complete.

## Spam removed
GitHub topic search returns throw-away repos that are not products. One shared filter, `libs/common/ivcommon/spam.py`,
is used by ingestion (items and already-stored cards), `jobs/finetune/build_dataset.py` and `jobs/finetune/split.py`.
It only looks at GitHub items; HN and YC items are never dropped by it. Three narrow rules (no model):

| Rule | What it is | Dropped |
|---|---|---|
| `cracked_app` | re-hosted paid desktop apps ("Xmind Pro 2024 for Windows 10/11", piracy/malware bait): the phrase *and* a description that starts with the repo name | 94 |
| `setup_guide` | SEO repos "<App> Setup Guide for Windows 11 and 10 in 2026": the phrase *and* an install/setup/guide word | 4 |
| `virtual_card_ad` | payment-card ads (CoreGold): Chinese 虚拟卡 / 防关联, or "VCC" / "virtual card" with an ad word (USDT, top-up, AVS, ...) | 15 |
| **total** | of 5,285 distinct GitHub items (2.1%) | **113** |

False-positive check (`docs/report/evidence/2026-12-08-spam-audit.txt`):
- The old rule ("for Windows 10/11" alone) matched 97 items. Reading them showed that 3 are real projects (Nock,
  SmoothScroll, OpenNiri-Windows), so the rule was narrowed; they are kept now. Dropping 3 real projects among 97 hits would
  have been a silent bias.
- Real projects that use the same words are kept (PecoFence "alternative for Windows 11 and 10", ReyLand "Windows 10
  & 11", an English "virtual card API" repo, a WeChat bot with "虚拟离屏"). They are negative tests.
- The agent read all 19 `setup_guide` and `virtual_card_ad` hits, the 3 old-filter-only items and the 14 near misses
  that were kept. It is a spot check by an AI, not an exhaustive human review; the list of dropped repo URLs is in the
  evidence file for a human to skim.
- Known gap: a spam repo whose description does not start with its repo name would not be caught by `cracked_app`.

In the fine-tuning pipeline: `build_dataset.py` leaves spam cards out of the idea pool; `split.py` drops draft rows
whose idea is spam (looked up by card id in the snapshot) and writes the count, and the hand-checked ones among them,
to `dataset_card.md`. `jobs/finetune/labels/human_checks.jsonl` is never edited: a human-checked row that is spam is
printed as DROPPED, listed in the dataset card, and left out of the data. If the snapshot is missing, `split.py`
prints a warning and the dataset card says the filter was not applied.

## Third source: YC
A third source is needed (R-M6, at least 3). YC companies are now in the KB (672 cards) from the unofficial `yc-oss/api`
mirror, **Status: Proposed** in `docs/decisions/0007-yc-source.md`: the mirror has no licence and ycombinator.com's
robots.txt disallows `/companies?*`; the text stays local. A human must accept that record or the team switches to a
Product Hunt token / Reddit OAuth app. The scout's default URL is now `https://yc-oss.github.io/api/companies/all.json`
(the old default was a non-existent `export.json`). M5's allow-list holds `www.ycombinator.com`, not `yc-oss.github.io`,
so the host must be added in `services/tools/src/allowlist.py` and `k8s/generate.py` (see the record).
The raw YC file (700 items) was fetched through M5 on 2026-12-04; the M5 log keeps no URLs, so the source URL is
inferred: all 700 ids are in `all.json` (697 with the same website) and the batches are the five most recent.

## Bugs found and fixed while doing this
1. (2026-12-06) The first re-run reported `updated: 54`, then `18`: items that share a card overwrote each other's text.
   Cards now keep one text per raw item (`parts`) and rebuild `text` in a fixed order.
2. (2026-12-08) With more raw files, re-runs still changed cards. Two causes: (a) the same post fetched in two runs
   with different text was applied twice, each rewriting the other; ingestion now keeps only the newest copy of each
   (source, id) (`duplicate_raw` in the report). (b) Merging by name joined unrelated GitHub repos with the same name
   (seven different "agents" repos became one card) and made the outcome depend on arrival order. Cards now merge by
   name only across platforms (HN launch + GitHub repo); two cards of the same platform are never merged.
   Consequence: a judged card id can no longer vanish because a same-name GitHub repo arrived first.
3. The snapshot is written to a temporary file and renamed, with a fixed gzip timestamp, so a reader never sees a
   half-written file and the same cards always give the same bytes.

Regression tests: `test_rerun_changes_nothing_and_keeps_merged_text`, `test_changed_source_text_counts_as_one_update`,
`jobs/ingestion/tests/test_spam.py`.

## Search quality on this data
Decision record `0004-hybrid-search.md` (update 2026-12-09), evidence `docs/report/evidence/2026-12-09-retrieval.txt`.
**Provisional:** the 26 queries are `proposed` (not human-confirmed), judged on another snapshot; 89 of 97 judged ids exist here.
Full KB, hashing embedder: keyword Recall@5 0.466, hybrid 0.447, hybrid + lexical rerank 0.360, vector 0.306. On a 5,000-card
subset (both embedders, same cards): hybrid 0.630 (hashing) vs 0.619 (bge-small); bge-small helps only the vector-only
ranking (0.522 vs 0.440); the cross-encoder equals hybrid but costs about 5.3 s per query. Recommendation in the record:
default to `hybrid` without a reranker.

## Not done yet (needs a human decision)
- Accept or replace the YC source (`0007-yc-source.md`); add the host to the M5 allow-list.
- A human must check and confirm at least 20 of the 26 queries before the retrieval numbers go in the report.
- HN best-match queries give breadth, not a time series. Schedule the scouts CronJob to keep the KB fresh.
