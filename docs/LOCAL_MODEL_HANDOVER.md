# Local model work — handover to Muhammad Zain Bin Jabir (24I-3130)

From: Talha Sami (24I-3118) · Date: 2026-12-04

This file lists everything that involves a language model (hosted stand-in, label drafting, fine-tuning,
model comparison, verdict tuning) and who does what. The pipeline code is already in the repo; what is
missing is **running it on real data and recording the results**.

## Changed on 2026-12-09: read before you train

The sections below are the original December 4 plan; where they differ, this one is right.

- **Your work is safe.** `drafts.jsonl` and `human_checks.jsonl` are used as they are. Let drafting finish, pull, then run
  `split.py` (again, if you already did: the old `train.jsonl` has a different prompt and must not be used).
- **Same prompt everywhere.** Training rows now contain exactly what the running scorer sends: rubric, features, quotes.
- **Check the dataset card** for the longest row. It must stay under `max_seq_len` (2048 tokens), or training cuts it off.
- **Decide first** what to do about the many abstentions: HANDOFF.md, "Before training".
- **Compare** with the model files, not with running servers. You need a Q4_K_M GGUF of the untrained base model too
  (`Qwen/Qwen2.5-1.5B-Instruct-GGUF` on Hugging Face):
  `python jobs/finetune/compare_models.py --base <base>.gguf --fine-tuned out/scorer-q4_k_m.gguf`
- **Put the model in the cluster:** upload it as a release asset, write its URL and `sha256sum` into `MODEL` in
  `k8s/generate.py`, run `python k8s/generate.py`, and deploy. Then start the import, which downloads through M5:
  `sed "s#registry/evaluation:set-by-deploy#localhost:5001/evaluation:$TAG#" k8s/base/jobs/model-import-job.yaml | kubectl apply -f -`
  When it has finished, set `SCORER_BACKEND` to `gguf` in `k8s/generate.py` and deploy again.
- **Groq key in the cluster:** only `LLM_API_KEY` and `HOSTED_MODEL` in the `app-secrets` Secret. M5 holds the key and knows
  the URL. Your local `.env` stays as it is.

## Current state (honest)

| Item | State |
|---|---|
| Fine-tuning scripts, notebook, settings (`jobs/finetune/`) | Written and unit-tested (3 tests). Never run on real data. |
| Scorer server `services/scorer` (gguf / hosted / rule backends, retry once → hosted fallback → logged) | Written and tested (6 tests). Runs today on the `rule` backend. |
| Hosted model | **None.** No API key on Talha's machine. Ollama was tried as a stand-in and then removed (not used). |
| Real knowledge base (≥ 1,500 cards, ≥ 3 sources) | **Not done.** Data collection was started and stopped; `data/raw/` holds a partial, unchecked run. The dataset build (step 2) needs the real snapshot first. |
| Labelled verdict set (`eval/labelled/ideas.yaml`, ≥ 40 ideas) | Template only: `human_verdict: null`. |
| Comparison table base / fine-tuned / hosted | Not run. |
| `k8s/base/networkpolicies/allow-llm-egress.yaml` (untracked) | Draft from the stopped platform agent for reaching an Ollama on the host. Delete it if you use a real hosted API (only M5 + the hosted-LLM egress should leave the cluster). |

Uncommitted, half-finished edits from the stopped agents are also in the working tree (`services/kb/*`,
`libs/common/ivcommon/kbstore.py`, `kbtext.py`, `k8s/generate.py` + regenerated `k8s/base/*`, `services/scouts/*`,
`services/tools/src/main.py`, `scripts/collect_real_data.sh`). Review with `git diff` before committing anything;
none of it has passed the test suite yet.

## Your tasks, in order

### 0. Pick the hosted model
Choose one with an OpenAI-compatible API (free tiers work: Groq, Google AI Studio's OpenAI endpoint,
OpenRouter, or a local Ollama on your own machine). Put these in `.env` and the `app-secrets` Secret, never in git:
```
LLM_BASE_URL=...      LLM_API_KEY=...      HOSTED_MODEL=...
```
Write a short decision record `docs/decisions/0005-hosted-model.md` (template: `docs/decisions/0000-template.md`).

### 1. Real knowledge base first (needed by every step below)
```bash
# tools (M5) + scouts (M4) + ingestion (M6i); GITHUB_TOKEN only as an env var
export GITHUB_TOKEN=$(gh auth token)
docker compose up -d redis tools
docker compose run --rm scouts python -m src.main --source hn
docker compose run --rm scouts python -m src.main --source github
docker compose run --rm scouts python -m src.main --source yc
docker compose --profile jobs run --rm ingestion          # run twice: second run must add 0 cards
```
Target ≥ 1,500 cards from ≥ 3 sources. Save the per-source count table in `docs/report/data.md`.

### 2. Build the fine-tuning dataset (≥ 300 examples, all 6 dimensions, all score levels 0–5)
```bash
python jobs/finetune/build_dataset.py --kb http://localhost:8000 --n 360
python jobs/finetune/label_with_hosted.py              # drafts labels with HOSTED_MODEL, checked: false
```
Ideas from `eval/labelled/ideas.yaml` are excluded automatically (tested).

### 3. Hand-check ≥ 60 labels — both of us
```bash
python jobs/finetune/review_tool.py --member "Muhammad Zain Bin Jabir"   # http://127.0.0.1:8765
python jobs/finetune/review_tool.py --member "Talha Sami"
```
Only examples you actually read and fixed get `checked: true`. Checked examples become the test set.

### 4. Split
```bash
python jobs/finetune/split.py     # group split by idea, 80/20, writes data/train.jsonl, data/test.jsonl, dataset_card.md
```
Copy the dataset hash from `dataset_card.md` into `jobs/finetune/settings.yaml` (`dataset_hash:`).

### 5. Train (QLoRA, Qwen2.5-1.5B-Instruct)
Open `jobs/finetune/train_colab.ipynb` on Colab/Kaggle (free T4), upload `train.jsonl` + `test.jsonl`, run all.
Settings are in `settings.yaml` (r 16, α 32, lr 2e-4, 3 epochs, batch 8, early stopping on eval loss).
Talha's laptop has an RTX 4050 (6 GB); a 1.5B QLoRA run also fits there if Colab is busy.
Save the training/validation loss curve as a screenshot for the report.

### 6. Merge, quantise, publish (never commit weights)
```bash
python jobs/finetune/merge_and_quantize.py --adapter out/scorer-lora --llama-cpp ~/llama.cpp --out out/scorer-q4_k_m.gguf
gh release create model-v1 out/scorer-q4_k_m.gguf --repo i243130-coder/SCD_Project
```
Set `MODEL_URL` to the release asset URL, then in the cluster:
`kubectl apply -f k8s/base/jobs/model-import-job.yaml` and set `SCORER_BACKEND=gguf` on the scorer.

### 7. Compare base vs fine-tuned vs hosted (guide §6.3)
```bash
python jobs/finetune/compare_models.py --scorer-base ... --scorer-ft ... --scorer-hosted ...
```
One table: MAE vs human, share within 1 point, valid-JSON rate, share of real evidence ids, latency, cost per score.
Pick **one example where fine-tuning did not help** and explain why. Both go in report §5.

### 8. Verdict tuning with the labelled set (guide §10)
1. Fill `eval/labelled/ideas.yaml` to ≥ 40 ideas (clear GO, clear NO-GO, borderline, thin evidence). Label
   independently, resolve differences, record `labelled_by` and notes:
   `python eval/labelled/label_helper.py --member "<name>"`.
2. Run the harness, then tune:
   ```bash
   python jobs/evaluation/src/harness.py --gateway http://localhost:8000 > eval/results/before.json
   python eval/tune.py eval/results/before.json
   ```
3. Put the chosen T_go / T_no / floor in `config/verdict.yaml` (regenerate k8s), re-run the harness → `after.json`.
   Report before/after confusion matrices and the false-GO count separately.

### 9. Record it
- `docs/ai-usage-log.md`: one row per AI-assisted step (label drafting, notebook, etc.), with what you changed and why.
- `PROGRESS.md` → "Measured numbers": every number with date + command.
- Screenshots for the report: fine-tuning comparison, retrieval result.

## Checklist
- [ ] hosted model chosen + decision record 0005
- [ ] ≥ 1,500 cards / ≥ 3 sources, count table
- [ ] ≥ 300 examples, labels drafted
- [ ] ≥ 60 hand-checked (both members)
- [ ] split + dataset hash in settings.yaml
- [ ] trained, loss curve saved
- [ ] GGUF as release asset, scorer on `gguf` backend in the cluster
- [ ] comparison table + one case where it did not help
- [ ] ≥ 40 labelled ideas, before/after confusion matrices, values in ConfigMap
- [ ] AI-usage log + PROGRESS.md updated
