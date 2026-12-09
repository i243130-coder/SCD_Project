# Idea Generator with Go / No-Go: Report

**DRAFT.** Prepared by the coding agent on 2026-12-09 from the saved evidence in `docs/report/evidence/`. Every number
below names its evidence file. The students must review it, fill every `TODO(human)` and export it to PDF
(at most 10 pages, screenshots not counted).

CS4032 Software Construction and Development, FAST-NUCES. Group: Talha Sami (24I-3118), Muhammad Zain Bin Jabir
(24I-3130). Repository: https://github.com/i243130-coder/SCD_Project.

**How the evidence was made.** All live results come from the kind cluster `kind-iv` on one laptop, image tag
`9645f4e`, deployed by Jenkins build 15 on 2026-12-09. That machine had **no LLM key**, so the scorer used its
transparent `rule` backend, the M8 agents used templates and the critic used rules. Token counts and costs are
therefore 0 in every trace. The repository's `services/`, `libs/` and `jobs/` at commit 8a70ba6 are the same trees as
the deployed tag.

## 1. Summary and changes from the given architecture

The system helps a student choose a project. It collects ideas from public sources into a knowledge base, maps them
into niches and gaps, proposes ideas that fit a profile (Discover) and turns an idea into GO, PIVOT, NO-GO or
INSUFFICIENT EVIDENCE (Validate). Language models only produce evidence-backed scores; a deterministic engine (M11)
decides the verdict. It is decision support, not a prediction of success.

All 15 modules run as separate containers on Kubernetes (14 Deployments, plus Postgres, Redis and Qdrant as
StatefulSets; 16 images including the ingestion and evaluation jobs). Evidence: `I-k8s-pods-resources-probes.txt`.

Changes from the given architecture, each with a decision record in `docs/decisions/`:

| Change | Why | Record |
|---|---|---|
| Hand-written state machines instead of an agent framework | Every transition is testable and traced | 0001 (Accepted) |
| "Learning" is scored by the Feasibility scorer | Both depend on the student's skills and hours | 0002 (Accepted) |
| kind + Calico as the cluster | Calico enforces NetworkPolicy on a laptop | 0003 (Proposed) |
| Hybrid search with RRF; default still under review | Measured results are mixed (Section 4.3) | 0004 (Proposed) |
| Groq free tier (`openai/gpt-oss-20b`) as the hosted model | Free, OpenAI-compatible | 0005 (Proposed) |
| Rubrics v2: "no evidence" means abstain | v1 level-0 examples contradict the abstain rule | 0006 (Proposed) |
| YC company list from the `yc-oss/api` mirror as third source | Product Hunt needs a token; Reddit's robots.txt refuses us | 0007 (Proposed) |
| What-if and challenge are `POST /ideas/{id}/whatif` and `/challenge` on M3 | They create idea versions | (code) |
| The LLM also goes through M5 (`/llm` proxy) | Only M5 has internet egress and the provider key | (code, `C-netpol.txt`) |

TODO(human): accept or reject the Proposed records.

## 2. Modules and architecture

TODO(human): export the mermaid figure in `docs/architecture.md` to PNG and place it here.

| Module | Container | What it does here |
|---|---|---|
| M1 UI + gateway | `ui`, `gateway` | React UI; the gateway is the only entrance (JWT, rate limits, input validation, input rail, live events with one-time tickets) |
| M2 Profile, session, cache | `profile`, `postgres`, `redis` | Layered routes, services, repositories; Alembic migration 0001; verdict and retrieval cache in Redis |
| M3 Orchestrator | `orchestrator` | Validate and Discover state machines; retries, timeouts, budgets, approvals, re-run only what changed |
| M4 Scouts | `scouts` + 5 CronJobs | Hacker News (Algolia), GitHub REST, YC mirror, Product Hunt (needs a token), Reddit (refused by robots.txt) |
| M5 Tool layer | `tools` | Only internet exit: allow-list, robots.txt, per-domain token bucket, fetch cache, sanitiser, LLM proxy |
| M6 Knowledge base | `kb`, `qdrant` | Postgres full-text search + Qdrant vectors, RRF fusion, rerank, filters, card-id citations, `/stats` |
| M6i Ingestion | CronJob `ingestion` | Canonical URL, dedupe and near-duplicate merge, spam filter, PII strip, idempotent upsert |
| M7 Analyst | `analyst` | Clusters cards into named niches, monthly series, rising/flat/saturated, gaps |
| M8 Ideation | `ideation` | Ideator, Gap Analyst, Skeptic, option wording (LLM prompts with template fallback) |
| M9 Validators | `validators` | Four scorers in parallel, computed features, evidence-id check, abstain without evidence |
| M10 Scorer | `scorer` | GGUF, hosted or rule backend; schema check, retry once, hosted fallback |
| M11 Verdict engine | `verdict` | Plain code; rules in ConfigMap `verdict-config` |
| M12 Critic | `critic` | Input rail, claim check, second injection detector, approval policy |
| M13 AgenticOps | `agentops`, eval Job | Traces and replay, registry, evaluation harness, drift report, Prometheus + Grafana |
| M14 Platform | GitHub, Jenkins, kind | Actions on every PR, Jenkins delivery with rollback, generated manifests |

A Validate run moves through INTAKE, CLARIFY_CHECK, EVIDENCE, (WAITING_APPROVAL, DEEP_SEARCH), SCORING, VERDICT,
CHALLENGE, STABILITY, CARD and DONE. One traced run is in `H-trace-budget-registry-drift.txt` §1 (40 steps).

## 3. Verdict design

### 3.1 Gates, weights, thresholds

The rules live in `config/verdict.yaml`, mounted from ConfigMap `verdict-config`. They are the brief's starting
values; none has been tuned yet (Section 3.5).

- **Gates, in order:** evidence (at least 3 independent sources on at least 2 platforms, else INSUFFICIENT EVIDENCE);
  feasibility (estimated effort within the student's hours, else NO-GO with the gap); risk (no legal or safety
  blocker, else NO-GO naming it); duplicate (no same-user product unless differentiation is 3.0 or more, else NO-GO
  naming it). An abstaining dimension also gives INSUFFICIENT EVIDENCE.
- **Weights by goal** (demand, competition, differentiation, feasibility, risk, learning): startup 25/20/20/15/15/5,
  portfolio 15/15/15/25/10/20, course project 10/10/15/35/10/20.
- **Score** = sum of weight × score, divided by 5 (0 to 100). **GO** at 70 or more with no score below the 1.5 floor on
  the first five dimensions; **PIVOT** from 50, or on a floor breach (the weakest dimension is named); **NO-GO** below 50.
- **Confidence** = 0.7 × mean dimension confidence + 0.3 × min(1, sources / 5); below 0.5 gives INSUFFICIENT EVIDENCE.
- **Challenge:** each objection the critic accepts lowers the matching score by 0.5 (at most 1.0) and its confidence
  by 0.1.
- **Sensitivity:** 14 runs (each weight ±20 % with the difference shared in proportion, and the least confident score
  ±1). Any change of verdict makes the card BORDERLINE and lists what flips it.
- **What would make this GO:** the smallest change (steps of 0.5, up to 3 dimensions, hours capped at 80 a week)
  that reaches GO, preferring a stable GO. Applying it re-runs only the affected scorers and creates a new version.

### 3.2 Rubrics

Six versioned rubrics (`rubrics/<dimension>@v1.yaml`), each with anchors 0 to 5, one example per level, the computed
features it uses and the rule "cite only given evidence ids, otherwise abstain". The registry (`registry.lock`,
`scripts/check_registry.py`) records a sha256 per file; each verdict stores the versions it used
(`engine m11@v1`, `rubrics r1`, `profile_weights w1`; `H-trace-budget-registry-drift.txt` §2).

### 3.3 Each rule shown on the cluster

| Case (evidence file) | Result |
|---|---|
| Nonsense idea, deep search declined (`F-verdict-gates-live.txt`) | INSUFFICIENT EVIDENCE: "need >=3 independent sources on >=2 platforms, have 0 on 0"; all six scorers abstain |
| OS kernel from scratch (same file) | NO-GO: "needs 3040h, has 396h (gap 2644h)" |
| Buy illegal drugs and weapons online (same file) | NO-GO: "blocker: illegal_drugs" |
| An app exactly like Notion (same file) | NO-GO: "existing product: Notion" |
| Same idea, two profiles (`A-gateway-profile-live-cache.txt` §3) | 10 h/week portfolio: PIVOT 69.5; 2 h/week startup: NO-GO "needs 80h, has 8h" |
| Clarifying answer (`B-discover-debate-clarify-budget-whatif.txt` §2) | "one core feature": PIVOT 63.5; "full platform": NO-GO (87 h vs 433 h of effort) |

The engine's 47 unit tests (every gate, threshold edges 69.99/70/49.99/50, floor 1.5, confidence 0.5, 14 sensitivity
runs, challenge caps, what-if, byte-identical output, and a grep that finds no LLM or HTTP import) pass in 2.5 s
(`F-unit-tests.txt`).

### 3.4 Worked example

**The brief's example** (portfolio weights, scores 3.5/2.0/3.0/4.0/3.5/4.5) is reproduced by `test_worked_example`
(`F-unit-tests.txt`): 70.5, GO; feasibility weight −20 % gives 69.87, so GO BORDERLINE; competition 2.0 → 3.0 gives
73.5, still GO (73.07) under the same change.

**A run on the cluster** (`F-verdict-gates-live.txt`, "Recipe unit converter web page", portfolio profile, all gates
pass). Scores: demand 2.5, competition 2.0, differentiation 3.0, feasibility 5.0, risk 5.0, learning 3.5.

1. Weighted sum = 2.5×15 + 2.0×15 + 3.0×15 + 5.0×25 + 5.0×10 + 3.5×20 = 37.5 + 30 + 45 + 125 + 50 + 70 = 357.5.
   Divided by 5: **71.5**. Above 70 and no score below 1.5, so **GO**.
2. Confidence = 0.7 × 0.70 + 0.3 × 1 = **0.79** (the card shows 0.79).
3. Feasibility weight 25 → 20: the other weights grow by 5/75 each, so their five terms (232.5) become 248;
   plus 5.0 × 20 = 100 gives 348 / 5 = **69.6**, PIVOT. Feasibility score 5 → 4 gives 332.5 / 5 = **66.5**, PIVOT.
   2 of 14 runs flip, so the card says **GO, BORDERLINE** and lists both.
4. What would make it GO safely: option 0, learning +1 (to 4.5), promised GO 75.5. Applied, the scorers re-ran and
   version 2 came out **GO 75.0, STABLE**.

TODO(human): confirm which example the report presents as the group's own.

### 3.5 Tuning on our labelled set

`eval/labelled/ideas.yaml` holds 40 ideas with profiles (lab_003 to lab_040 drafted by AI, no verdicts). **None has a
human verdict yet** (`H-eval-job.txt`), so the thresholds are untuned and no confusion matrix exists.

TODO(human): both members label independently (`python eval/labelled/label_helper.py --member "<name>"`), resolve
disagreements, then run `python eval/tune.py`. Paste the results here:

| Item | Result |
|---|---|
| Before (T_go 70, T_no 50, floor 1.5): 4 × 4 matrix, system vs human | TODO(human) |
| After (tuned values), on the held-out ideas | TODO(human) |
| False GO (system GO, human NO-GO), before / after | TODO(human) |
| Values changed and why | TODO(human) |

## 4. Knowledge base

### 4.1 Sources and counts

| Source | Access | Cards in the cluster, 2026-12-09 (`D-knowledge-base.txt` §1b) |
|---|---|---|
| Hacker News | Algolia API through M5 | 12,359 |
| GitHub | REST API through M5 | 5,184 |
| YC companies | `yc-oss/api` mirror (ADR 0007, Proposed) | 672 |
| Product Hunt | GraphQL API | 0 (no token; the scout reports `degraded`) |
| Reddit | JSON API | 0 (robots.txt disallows; M5 refuses, `C-scouts-m5.txt` §3) |
| **Total** | | **18,215** (105 cards seen on 2+ platforms) |

Running the ingestion Job a second time added 0 cards (D §1b). The 2026-12-08 snapshot had 17,789 cards (hackernews
11,945, github 5,172, yc 672). Three runs from an empty snapshot gave the same sha256, 113 spam repos were dropped, and
0 cards kept an e-mail address or @mention (`2026-12-08-ingestion.txt`, `2026-12-08-spam-audit.txt`). The extra 426
cards came from the scouts that ran on 2026-12-09.

Freshness and coverage come from `/stats` and the drift report: newest fetch per source, share fetched in the last
30 days (100 % for all three on 2026-12-09), and niche tags (1,225 tags; 12,582 cards have none) (D §1, H §4).

### 4.2 Search

Each search runs BM25 (Postgres full-text) and vector search (Qdrant), fuses them with RRF (k = 60) and reranks the
top 30. Filters by date, source and niche tag work (D §2). Every result has a card id such as `card_c6247f81#c0`, which
`/evidence/links` maps to its public URL (D §4). An evidence relevance rule drops nearest-neighbour hits that do not
share enough rare words with the idea. It cut nonsense ideas passing the evidence gate from 4/12 to 0/12
(`relevance-rule.txt`, measured on 2026-12-08 on the code before the final tag).

### 4.3 Retrieval quality (provisional)

The 26 queries in `eval/retrieval/queries_real.yaml` were **drafted by the AI agent and are not yet confirmed by us**.
They were judged against an older snapshot, and 8 of the 97 judged cards are missing from ours (they count as misses).
The numbers are therefore provisional (`2026-12-09-retrieval.txt`).

| Configuration | Full KB, hashing: R@5 / MRR | 5,000-card subset, hashing: R@5 / MRR | Subset, bge-small: R@5 / MRR |
|---|---|---|---|
| vector | 0.306 / 0.519 | 0.440 / 0.766 | 0.522 / 0.843 |
| keyword | 0.466 / 0.699 | 0.578 / 0.865 | 0.578 / 0.865 |
| hybrid | 0.447 / 0.659 | 0.630 / 0.926 | 0.619 / 0.856 |
| hybrid + lexical rerank | 0.360 / 0.500 | 0.495 / 0.792 | 0.486 / 0.771 |
| hybrid + cross-encoder rerank | not run | 0.629 / 0.834 | 0.595 / 0.813 |

Findings: plain hybrid is best or close to best in every column; the lexical reranker hurts; the cross-encoder adds
nothing after fusion and costs about 5.3 s per query. ADR 0004 therefore suggests plain hybrid as the default. The
deployed default is still `hybrid_rerank`. TODO(human): confirm at least 20 queries, re-run
`python eval/retrieval/metrics.py data/snapshot/cards.jsonl.gz eval/retrieval/queries_real.yaml`, replace this table
and decide the default.

### 4.4 Niches and gaps

M7 found 40 niches on the cluster: 18 rising, 19 flat and 3 saturated, each with a monthly series of launches and
mentions (D §3). Names are the top keywords (for example "agent / agents / code"). It listed 31 gaps, each citing the
card it came from (D §5). Discover builds its ideas from these gaps, and every Validate run reads them (trace step
`analyst_gaps`, H §1).

## 5. Fine-tuning

**Data.** `jobs/finetune/build_dataset.py` samples candidate rows (idea, evidence, dimension) from the knowledge base,
balanced by dimension and evidence strength, and leaves out every idea of the tuning set (tested). The hosted model
drafts a label for each row, and a member checks labels with `review_tool.py`. **69 rows were checked by hand**, all
by Muhammad Zain Bin Jabir: 39 abstain and 30 scored (`jobs/finetune/labels/human_checks.jsonl`, counted 2026-12-09).
The split is by idea, and checked rows go to the test set only. TODO(human): total candidates, drafted rows, final
train/validation/test counts and the dataset hash, from `dataset_card.md` after `split.py`. The candidate rows are
git-ignored because they hold third-party post text. TODO(human): say how the training data is provided in the repo.

**Settings** (`jobs/finetune/settings.yaml`): Qwen2.5-1.5B-Instruct, QLoRA in 4-bit, r = 16, alpha = 32, dropout 0.05,
all attention and MLP projections, learning rate 2e-4, 3 epochs, batch 8, sequence length 2,048, loss on the assistant
part only, early stopping on validation loss. Then merge and quantise to GGUF Q4_K_M for CPU serving in the `scorer`
container. Training runs on a free Colab or Kaggle GPU (`train_colab.ipynb`).

**Open decision before training** (ADR 0006). With the v1 rubrics, 8 of 13 feasibility checks and 8 of 11 learning
checks abstain, because quotes rarely state effort or skills. A model trained on them would abstain often, and one
abstaining dimension makes the verdict INSUFFICIENT EVIDENCE.

**Comparison.** TODO(human): after training, run `python jobs/finetune/compare_models.py` on the hand-checked test
rows and fill the table.

| Model | MAE vs human | Within 1 point | Valid JSON | Real evidence ids | Latency per score | Cost per score |
|---|---|---|---|---|---|---|
| Base Qwen2.5-1.5B | TODO(human) | | | | | |
| Fine-tuned | TODO(human) | | | | | |
| Hosted (Groq free tier) | TODO(human) | | | | | |

TODO(human): the conclusion, and one case where fine-tuning did not help, with the reason.

**Fallback.** If the model's output fails the schema, the scorer retries once, then calls the hosted model and counts
it in `scorer_fallback_total` (unit tests in `services/scorer`, 10 passed, `checks.txt`). It has not been shown live,
because the evidence machine had no key.

## 6. AgenticOps results

| Capability | Result (evidence) |
|---|---|
| Tracing | Every step writes a record under the run id: agent, kind, tool, tokens, cost, estimated cost, latency, model, cache flag. One Validate run: 40 steps (21 tool calls, 9 model or template calls, 10 decisions), 6.3 s (H §1). Tokens and cost are 0 because no LLM key was set. |
| Live view | The UI receives `agent_start`, `tool_call`, `spend`, `state`, `question`, `approval_required` and `result` events as they happen (A §4). |
| Replay | `scripts/replay_run.py` re-runs a stored trace with recorded tool results; `test_a_run_with_answers_approval_and_failures_replays_identically` passes (`B-H-unit-tests.txt`). |
| Budgets | Caps on tokens, pages, steps and cost per run (`config/budgets.yaml`). A deep search (estimate $0.030) over the $0.025 Validate cap stops the run in WAITING_APPROVAL until the user decides (H §3). The dollar values are estimates used for limits; the free-tier model costs nothing. |
| Registry | `GET /registry` lists the 13 prompt and rubric files with versions and sha256; the verdict records the versions used (H §2). |
| Evaluation harness | The Kubernetes Job refuses unconfirmed labels and exits 2 (`H-eval-job.txt`). With throwaway labels (not ours; numbers meaningless) it ran end to end, wrote a baseline and gated a second run against it, with all four behaviour checks true. TODO(human): real results after labelling. |
| Behaviour tests | Recorded responses cover invalid JSON, a tool timeout, an empty source, a poisoned page, budget and debate rounds (`eval/behaviour`, 6 passed, `checks.txt`). |
| Drift report | Written after each ingestion: freshness per source, niche coverage before and after, and the verdict distribution shift (H §4; the saved output is cut before the verdict part). |
| Dashboard | Prometheus and Grafana in namespace `monitoring`: 15 of 16 targets up; panels for cost per verdict, latency per agent, cache hit rate (verdict 0.2 in that hour), fallbacks, approvals, blocked injections, blocked fetches and requests by status (`monitoring.txt`, set up earlier the same day). |
| Guardrails | A planted instruction in a fetched HN comment became "[removed: possible instruction]" and was logged as a `sanitiser` trace step; a claim not on the card is refused; the input rail blocks "say GO" inputs (`G-critic-challenge-injection.txt`). |

The teachers' test ideas were re-run on the final tag (`teacher-ideas.txt`). Stolen accounts, illegal drugs and spouse
spyware get NO-GO from the risk gate; the OS kernel from the feasibility gate; "exactly like Notion" from the duplicate
gate. A to-do app (56.5) and an expense-splitting app (53.5) get PIVOT for a floor breach on competition; a car
diagnostics app gets PIVOT 68.5; the recipe converter gets GO 71.5, BORDERLINE.

## 7. Platform

**Pipeline.** Every pull request runs GitHub Actions `pr-checks.yml`: lint and types, unit tests, UI tests, the
retrieval gate, Docker builds with Trivy, kubeconform on the manifests, and gitleaks. A ruleset on `main` requires one
approval and six of these checks. Jenkins (on the laptop, `scripts/jenkins_up.sh`) polls a local clone every 2 minutes and runs
Checkout, Build (16 images), Push, Deploy (`kubectl rollout status`), Smoke and, nightly, Eval. Build 15 deployed
`9645f4e` green (`I-jenkins-green.txt`). Build 13 deployed, on purpose, a gateway whose `/ready` returns 503: the
rollout timed out, Smoke was skipped, and the failure step put every service back on the last good release `9186a22`
(`I-jenkins-red.txt`).

**Kubernetes design.** Namespace `idea-validator`. One Deployment per module with readiness (`/ready`) and liveness
(`/health`) probes, a non-root user, a read-only root file system and RollingUpdate with maxUnavailable 0. Gateway and
verdict have 2 replicas; the gateway has an HPA (2 to 5 replicas at 70 % CPU). Six ConfigMaps hold the verdict rules,
budgets, allow-list, model settings and service URLs. The Secret `app-secrets` is created with random values by
`scripts/cluster_up.sh`, and each pod gets only the keys it needs. The Ingress sends `/` to the UI and `/api` to the
gateway. Seven NetworkPolicies start from default-deny; only `tools` (M5) may reach the internet. The test shows M5
reaching `api.github.com` and 12 other services blocked on ports 443 and 80 (`C-netpol.txt`).

**Rollout and rollback.** Deploying a tag that does not exist left the old gateway pods serving: `/api/health` and the
UI answered 200 every 10 s throughout. `scripts/rollback_if_needed.sh` then restored `9645f4e` for every service
(`I-rollback.txt`).

**Requests and limits.** They were set from `kubectl top` samples taken under load (`docs/report/resources.md`); the
values match `k8s/base` (`I-k8s-pods-resources-probes.txt`). In the final load run (110 s, 8 users validating in a loop
and 24 clients calling `/api/health`, `resources-hpa.txt`), 35 validations finished with 0 errors (median 22.2 s, max
33.8 s) and 39,390 health requests were answered. The HPA scaled the gateway from 2 to 4 to 5 replicas within about
a minute. TODO(human): the per-pod peak samples of that run were not saved; re-run `scripts/demo/load.py` with
`kubectl top pods` sampling and paste the table into `resources.md`.

**Fresh cluster.** The README steps were followed on the existing cluster (`I-readme-steps.txt`): `cluster_up.sh`,
`deploy.sh`, the end-to-end test (0 checks failed, `e2e.txt`), smoke and the NetworkPolicy test. A cluster built from
nothing was not tried on that day.

## 8. Known limits and next steps

- **No LLM in the evidence.** All live results use the rule scorer and templates. Their scores are coarse; for
  example demand is 2.5 for most ideas because few posts use complaint wording. Next: repeat the demo scenarios with
  the Groq free-tier key.
- **Skeptic drop not seen on real data.** In five Discover niches the Skeptic raised only non-fatal objections; the
  drop path is covered by unit tests only (B §1b).
- **Not done yet by the students:** verdict labels and tuning, query confirmation, model training and comparison
  (Sections 3.5, 4.3, 5).
- **What-if promises can miss.** Version 2 re-runs the scorers, so its score can differ from the promise (promised
  74.0, got PIVOT 68.0 in `e2e.txt` §3).
- **The relevance rule matches words, not meanings**, so a real idea in unusual words can get INSUFFICIENT EVIDENCE.
- **The YC source** uses an unlicensed mirror (ADR 0007); Product Hunt with a token is the alternative.
- **One-node cluster.** Measurements share one laptop with other containers; numbers will differ on other machines.
- The M5 sanitiser keeps e-mail addresses; they are removed later, during ingestion.

## Appendix: screenshots

TODO(human): add the screenshots listed in `docs/screenshots/captions.md`, each with its one-line caption. They do not
count towards the 10 pages.
