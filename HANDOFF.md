# HANDOFF: what is left (for Talha and Talha's AI agent)

Written 2026-12-08 by Muhammad Zain's agent session (Claude via Claude Code). Read this, then `PROGRESS.md`
(full status + measured numbers) and `brief/IMPLEMENTATION_WORKFLOW.md` (the rules) before doing anything.

## 1. Rules for any AI agent working on this repo

1. **Never fake human work.** An agent must not:
   - write `jobs/finetune/labels/human_checks.jsonl`;
   - set `human_verdict` / `labelled_by` in `eval/labelled/ideas.yaml`;
   - change `status: proposed` to `confirmed` in `eval/retrieval/queries_real.yaml`;
   - approve PRs, take screenshots or fill signatures.

   Draft text for humans to check is fine; record it as AI-drafted.
2. **Never invent numbers.** Every number in docs comes from a command that was run, written next to it (see the
   "Measured numbers" table in `PROGRESS.md`).
3. **Never commit secrets or third-party data.**
   - `.env`, `data/`, `jobs/finetune/data/` are git-ignored on purpose; they contain post text and the API key.
   - Model weights (`.gguf`, safetensors) go to a GitHub Release asset, never into git.
4. **The LLM never decides the verdict.** The verdict engine (`services/verdict`) is rule-based and tested.
5. **Git workflow:**
   - Branch from `origin/main`; one PR per task, at most 2–4 commits.
   - `main` is protected: 1 approval plus the required checks (lint-type, unit-tests, ui-tests, retrieval-gate, manifests, secrets).
   - Merge with "Create a merge commit".
   - **Don't push more commits to a PR that may already be merged**; check `gh pr view N --json state` first. (This happened with PR #8; the missing commit is in the PR that adds this file.)
6. **Run all checks before pushing:**
   ```bash
   .venv/bin/python -m ruff check . && .venv/bin/python -m ruff format --check .
   .venv/bin/python -m mypy libs/common/ivcommon
   for d in services/*/src jobs/ingestion/src; do [ "$d" = services/ui/src ] && continue; .venv/bin/python -m mypy "$d" || exit 1; done
   .venv/bin/python scripts/export_schemas.py --check && .venv/bin/python scripts/check_registry.py
   .venv/bin/python k8s/generate.py && git diff --exit-code k8s
   .venv/bin/python -m pytest services/verdict -q && ./scripts/test_all.sh
   .venv/bin/python -m pytest eval/behaviour eval/retrieval jobs/finetune -q
   ```
7. **Keep `PROGRESS.md` updated** in every PR.

## 2. Where things stand (updated 2026-12-09 evening)

Start with `docs/demo-checklist.md`: every rubric line with its status, evidence file and demo steps.

| Area | State |
|---|---|
| Cluster, Jenkins, end-to-end run | Done on Talha's laptop, without an LLM key. Tag 9645f4e deployed by Jenkins build 15; one evidence file per rubric section in `docs/report/evidence/`, made by `scripts/demo/scen_X.py`. |
| Final code | On branch `feat/finish-agent-tasks`, **not merged into `main`**. Needs a PR, a review and a merge before the deadline (A11). |
| Report | Draft in `docs/report/report.md`; human TODOs remain (A9). |
| Agent tasks B1, B2, B4, B6, B7 | Done. B4 is a proposal (ADR 0006). |
| B3 (embedding benchmark) | See ADR 0004. The default is the team's choice (A4). |
| B5 (dataset split) | Waits for drafting on Muhammad Zain's laptop. |
| Knowledge base | 18,215 cards from 3 sources in the cluster (`D-knowledge-base.txt`); the 2026-12-08 snapshot has 17,789. The snapshot is git-ignored; load it with `scripts/load_snapshot.sh`. |
| Human label checks | 69 done by Muhammad Zain (at least 60 needed). |
| Search queries | 26 proposed, none confirmed (A2). |
| Verdict tuning set | 40 idea texts (lab_003-lab_040 AI-drafted), **0 labelled** (A3). |

**Labelling conventions** the human checks followed (keep any future checks consistent):
- No supporting quote means **abstain** (score empty/null, evidence ids empty).
- Score `0` only when a quote shows the bottom rubric level.
- Product pitches count as weaker demand than user complaints (demand_pain usually 1–3).
- Feasibility and learning get abstain unless a quote states effort, stack or skills.
- Keyword false matches mean abstain.
- Note: the v1 rubrics' level-0 examples contradict the abstain rule; proposed fix below.

## 3. What is left, and who does it

### A. Needs a human (an agent may only help draft or explain)

| # | Task | Who | How |
|---|---|---|---|
| A1 | ~~Approve and merge the open PR that adds this file~~ | done | PR #9 merged on 2026-12-08 (without a review). |
| A2 | Confirm at least 20 of the 26 real search queries | either | Use `.venv/bin/python eval/retrieval/show_cards.py <ids>` per query. Remove wrong ids, then set `status: confirmed` and add `reviewed_by: <name>`. |
| A3 | Go / No-Go verdicts for at least 40 ideas | **both**, independently | Run `.venv/bin/python eval/labelled/label_helper.py --member "<name>"`, then resolve disagreements together (the helper writes them into `notes`). Needs B2 first. |
| A4 | Choose the search default (keyword vs hybrid+rerank) | team | After B3's numbers; record the choice in `docs/decisions/0004-hybrid-search.md`. |
| A5 | Docker access on Muhammad Zain's laptop (the cluster already runs on Talha's) | Muhammad Zain | Run `sudo usermod -aG docker $USER`, then log out and back in. |
| A6 | Third data source: accept or reject ADR 0007 | team | YC comes from an unlicensed mirror (ADR 0007, Proposed). Accept it, or add a Product Hunt developer token to `app-secrets` instead. Reddit is refused by its robots.txt. |
| A7 | Fine-tune on Colab | either | When drafting is done and B5 has run: open `jobs/finetune/train_colab.ipynb` and upload what it lists (**not** `test.jsonl`). Read "Before training" below first. Publish the GGUF as a GitHub Release asset, then follow `docs/LOCAL_MODEL_HANDOVER.md`. |
| A8 | Screenshots (`docs/screenshots/captions.md`), deliberate merge-conflict PR (§23), real PR reviews | both | The cluster is up and the Jenkins runs exist (builds 13 and 15); see `docs/demo-checklist.md`. |
| A9 | Report TODOs, AI-usage log "what you changed / why" columns, contribution table, signatures | both | `docs/ai-usage-log.md`, report files; must match `git shortlog -sn`. |
| A10 | Regenerate the Groq API key at the end | Muhammad Zain | console.groq.com |
| A11 | Final PR and teamwork evidence | both | Talha opens a PR from `feat/finish-agent-tasks`, Muhammad Zain reviews and merges it before the deadline; Talha also reviews one PR. Then fill `docs/contribution-table.md` and sign. |
| A12 | Demo with the hosted model | either | Add the Groq free-tier key to `app-secrets` (demo checklist step 6) and re-run the scenarios once; nothing was shown with a key yet. |

### B. An agent can do these (one PR each)

| # | Task | Details |
|---|---|---|
| B1 | Wider spam filter | `jobs/ingestion/src/ingest.py` `SPAM` only matches "for Windows 10/11". Human review found two more spam kinds: "… for Windows 11 and 10 in 2026" setup-guide repos, and virtual-card / 虚拟卡 / 防关联 / VCC payment ads. Apply the filter in ingestion, `jobs/finetune/build_dataset.py` and `split.py` (count dropped rows in `dataset_card.md`), with positive and negative tests. Update `docs/report/data.md`. |
| B2 | Draft ideas lab_003–lab_040 | Same YAML format as lab_001. Mix domains and profiles so every verdict is plausible. **`human_verdict: null`, no hint of a verdict anywhere.** Add a header saying the text was AI-drafted. |
| B3 | Real embeddings (numbers: ADR 0004) | `libs/common/ivcommon/kbtext.py` already has `FastEmbedder` (`EMBEDDER=fastembed`, `BAAI/bge-small-en-v1.5`, ~130 MB, free). Pin `fastembed`, re-run `eval/retrieval/metrics.py` on the real snapshot for all 4 configurations with both embedders, and update ADR 0004 (numbers provisional until A2). CI must not download the model (`pytest.importorskip`). The snapshot is only on Muhammad Zain's laptop, so run this there or rebuild the KB with the scouts and ingestion. |
| B4 | Cleanups | Fix the mypy error in `jobs/finetune/compare_models.py:87`. Write ADR 0006 proposing rubrics v2, where level 0 needs cited evidence and "no evidence" means abstain. Leave it Proposed; any bump must pass `scripts/check_registry.py`. |
| B5 | Dataset split, **only after drafting finishes** | On Muhammad Zain's laptop: run `.venv/bin/python jobs/finetune/split.py`. Checked ideas go to test only, failed drafts are dropped. Copy the hash from `dataset_card.md` into `jobs/finetune/settings.yaml` (`dataset_hash: TODO`). Pull the latest code first: the row format changed on 2026-12-09. After training: run `compare_models.py` on the checked test rows and put real numbers in the report. |
| B6 | Cluster bring-up, after A5 | Install kind + kubectl, create the cluster with the Calico config in `k8s/`, run the build/deploy/smoke/netpol scripts in `scripts/`, measure `kubectl top`, set requests/limits from it, and record results in `PROGRESS.md`. |
| B7 | M6 Postgres/Qdrant backends | Talha's code exists (`services/kb/src/pg_backend.py`); integration tests are skipped until a DB is up. Wire it on the cluster (B6). |

### Before training: one team decision
In the hand checks, 39 of 69 labels abstain (feasibility 8 of 13, learning 8 of 11), because the rubric wants a quote and
quotes rarely state effort or skills. In the verdict engine one abstaining dimension gives INSUFFICIENT EVIDENCE, so a
model trained on these labels would rarely give a verdict. Choose before training, and record it in ADR 0006:
1. **Keep the labels.** Honest to v1, but the fine-tuned scorer will abstain a lot.
2. **Let feasibility and learning rely on the computed features and the profile** (rubrics v2). These two dimensions then
   need new drafts and new hand checks.
3. **Use the fine-tuned model only for the four evidence-based dimensions** and keep the hosted model for the other two.

Also note: the labels were made without a student profile, so these rows use one fixed reference profile
(`jobs/finetune/serving.py`), and a quarter of the candidates have no evidence on purpose. The running system abstains
by itself on those and never asks the model.

### If drafting stops on Muhammad Zain's laptop
It resumes where it left off (drafts are saved after every row):
```bash
cd ~/Desktop/i243130_i243118/SCD_Project && set -a && . ./.env && set +a && .venv/bin/python jobs/finetune/label_with_hosted.py
```

## 4. Suggested order
1. A1.
2. B1, B2 and B4 (agent, quick), in parallel with A2 and A5 (humans).
3. A3, both members.
4. B3, then A4.
5. B6, then A8.
6. When drafting is done: B5, then A7.
7. A9 and A10 last.
