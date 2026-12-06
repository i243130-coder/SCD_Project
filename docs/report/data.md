# Knowledge base: real data collection (report §4)

Measured 2026-12-06 on Zain's laptop by the coding agent (Claude via Claude Code), **without Docker**: M5 tools ran
locally (uvicorn, in-memory Redis) and every scout request went through its `/fetch` (allow-list, robots.txt, rate
limit). Raw files and the snapshot live in `data/` (git-ignored, never committed).

## Commands
```bash
# M5 tools on 127.0.0.1:18005 with GITHUB_TOKEN from `gh auth token` (env var only)
TOOLS_URL=http://127.0.0.1:18005 RAW_DIR=data/raw python -m src.main --source hn --max-pages 10       # services/scouts
TOOLS_URL=http://127.0.0.1:18005 RAW_DIR=data/raw python -m src.main --source github --max-pages 10
# + GitHub topic queries (run_sources(['github'], q, 5)): topic:productivity, topic:developer-tools,
#   topic:education, topic:self-hosted
python jobs/ingestion/src/ingest.py --raw-dir data/raw --snapshot data/snapshot/cards.jsonl.gz   # run 3 times
```

## Raw items fetched
| Scout run | Items |
|---|---|
| hn (show_hn + ask_hn, 10 pages each) | 2,000 |
| github `topic:saas` (default query) | 176 |
| github `topic:productivity` | 500 |
| github `topic:developer-tools` | 500 |
| github `topic:education` | 356 |
| github `topic:self-hosted` | 500 |
| **total** | **4,032** |

## Cards after ingestion (normalise → dedupe → upsert)
| Source | Cards | Published range |
|---|---|---|
| hackernews | 1,969 | 2026-11-05 → 2026-12-06 |
| github | 1,931 | 2024-01-04 → 2026-12-04 |
| **total** | **3,900** | |

- First run: added 3,900 · updated 13 · merged 42 (same product seen twice) · invalid 0.
- Second and third run on the same raw files: **added 0, updated 0, merged 0** (idempotent).
- Cards seen on 2+ platforms: 6. Cards with < 40 characters of text: 88 (50 HN, 38 GitHub; mostly repos without
  a description). E-mail addresses left after PII scrubbing: 0.

## Spam removed: fake "cracked app" repositories
93 of the 1,931 GitHub cards were not products: random accounts re-hosting paid or well-known desktop apps
("Xmind Pro 2024 … for Windows 10/11", "Tabnine Pro 2026 for Windows 10/11", "Comsol Multiphysics …"), a known
piracy/malware-bait pattern. They would have shown up as fake competitors. Ingestion now drops GitHub items matching
"for Windows 10/11" and purges ones already in the snapshot (`is_spam`, 2 tests). Result after the filter:

| Source | Cards |
|---|---|
| hackernews | 1,969 |
| github | 1,838 |
| **total** | **3,807** |

## Bug found and fixed while doing this
The first measured re-run reported `updated: 54`, then `18`, on unchanged input: items that share a card (two HN posts
linking the same URL, or a GitHub twin merged by name) overwrote each other's text, and merged text was lost on the
next run. Cards now keep one text per raw item (`parts`, keyed by source + external id) and rebuild `text` in a fixed
order. Regression tests: `test_rerun_changes_nothing_and_keeps_merged_text`, `test_changed_source_text_counts_as_one_update`.

## Not done yet (needs a human decision)
- **Third source.** R-M6 needs ≥ 3 sources; only 2 are collected.
  - YC: the code points at `https://www.ycombinator.com/companies/export.json`; its licence/terms must be checked by a
    human first (`services/scouts/src/sources/yc.py`) and recorded in a decision record.
  - Product Hunt / Reddit: need API tokens (`PRODUCTHUNT_TOKEN`, Reddit OAuth) in `.env` / the `app-secrets` Secret.
- **Retrieval queries.** 26 agent-proposed queries against these real cards are in `eval/retrieval/queries_real.yaml`
  (results in decision record 0004). A human must check and confirm ≥ 20 of them before the numbers go in the report.
- HN coverage is one month (Algolia returns at most 1,000 hits per query); schedule the scouts CronJob to grow it.
