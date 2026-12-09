# Idea Validator — Idea Generator with Go / No-Go

CS4032 Software Construction and Development, semester project (FAST-NUCES).

An interactive multi-agent system that helps a student choose a project. It collects ideas from public sources,
maps niches and trends, proposes ideas that fit the student's profile (**Discover**), and validates an idea
(**Validate**) into **GO / PIVOT / NO-GO / INSUFFICIENT EVIDENCE** with evidence, gates, six scores, weights,
confidence, stability and "what would make this GO".

> **Decision support, not a prediction of success.** The verdict comes from a deterministic, unit-tested engine
> (M11), never from a language model.

## Modules

| Module | Folder | What it does |
|---|---|---|
| M1 UI + API gateway | `services/ui`, `services/gateway` | the only entrance; JWT, rate limits, input validation, SSE live events |
| M2 Profile/session/cache | `services/profile` | Postgres (Alembic) + Redis; layered `routes → services → repositories` |
| M3 Orchestrator | `services/orchestrator` | Validate + Discover as explicit state machines; budgets, retries, timeouts |
| M4 Scouts | `services/scouts` | HN, GitHub, YC mirror (ADR 0007), Product Hunt (needs a token), Reddit (refused by its robots.txt) — internet **only through M5** |
| M5 Tool layer | `services/tools` | allow-list, robots.txt, rate limit, cache, **sanitiser** |
| M6 Knowledge base | `services/kb` | hybrid BM25 + vector search, RRF fusion, rerank, card-id citations |
| M6i Ingestion | `jobs/ingestion` | normalise, dedupe (canonical URL + near-dup merge), idempotent upsert, snapshot |
| M7 Analyst | `services/analyst` | named niches, monthly series, rising/flat/saturated, gaps |
| M8 Ideation | `services/ideation` | Ideator, Gap Analyst, Skeptic, suggest_change |
| M9 Validators | `services/validators` | 4 parallel scorers → 6 dimensions; computed features; abstain without evidence |
| M10 Scorer | `services/scorer` | fine-tuned GGUF / hosted / rule backends; validate → retry once → fallback |
| M10t Fine-tuning | `jobs/finetune` | dataset, human review tool, group split, QLoRA notebook, merge+quantise, comparison |
| M11 Verdict engine | `services/verdict` | plain deterministic code, rules in a ConfigMap |
| M12 Critic | `services/critic` | claim check, injection defence, input rail, approval policy |
| M13 AgenticOps | `services/agentops`, `jobs/evaluation` | traces + replay, registry, eval harness, drift, dashboard |
| M14 Platform | `.github/`, `Jenkinsfile`, `k8s/` | GitHub Actions, Jenkins, Docker, Kubernetes |

Architecture walkthrough: [docs/architecture.md](docs/architecture.md). Live status: [PROGRESS.md](PROGRESS.md).
Demo plan per rubric line: [docs/demo-checklist.md](docs/demo-checklist.md). Report draft: [docs/report/report.md](docs/report/report.md);
saved run output: `docs/report/evidence/`; the scripts that made it: [scripts/demo/](scripts/demo/README.md).

## Quick start (local, development only)

Prerequisites: Docker 24+, Python 3.12, Node 20.

```bash
cp .env.example .env          # then fill POSTGRES_PASSWORD, JWT_SECRET, INTERNAL_TOKEN (and LLM_* if you have a key)
./scripts/first_data.sh       # once: collects cards from the live sources (the repo ships no third-party data)
./scripts/dev_up.sh           # builds every image and starts compose; stops with an error if there are no cards
```

UI: http://localhost:8080 · API: http://localhost:8000/docs. docker-compose is for development only; the target is Kubernetes.

Without an LLM key the system still runs end to end: the scorer uses the transparent `rule` backend and M8 uses
templates (`model: "rule"` / `"template"` is shown on the card).

## Tests

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
PYTHON=.venv/bin/python ./scripts/test_all.sh      # every module, recorded responses, no network
.venv/bin/pytest services/verdict -q               # the verdict engine incl. the worked example (§9.6)
.venv/bin/pytest eval/retrieval -q                 # retrieval quality gate
(cd services/ui && npm ci && npm test -- --run)    # UI component tests
```

## Kubernetes (kind + Calico, which enforces NetworkPolicy)

```bash
./scripts/cluster_up.sh     # registry, kind, Calico, ingress-nginx, metrics-server, namespace, random secrets (safe to re-run)
TAG=$(git rev-parse --short HEAD)
./scripts/build_images.sh $TAG && ./scripts/push_images.sh $TAG
SNAPSHOT=data/snapshot/cards.jsonl.gz ./scripts/deploy.sh $TAG   # SNAPSHOT (from first_data.sh): first start or new cards only
python scripts/e2e_test.py  # a full user session through the ingress, http://localhost:8088 (UI) and /api
./scripts/smoke_test.sh && ./scripts/mark_good.sh $TAG   # remember the release; a failed Jenkins deploy restores it
./scripts/netpol_test.sh                          # only M5 reaches the internet; the LLM goes through M5 too
./scripts/jenkins_up.sh <git url or local clone> main   # Jenkins on http://localhost:8081, this machine only
bash scripts/monitoring_up.sh                     # Prometheus + Grafana in namespace monitoring (see k8s/base/grafana/README.md)
```

An LLM key is optional. Without one, the scorer, M8 and the critic use rules and templates, and traces show 0 tokens.
To use the Groq free tier, add `LLM_API_KEY` and `HOSTED_MODEL` with `kubectl -n idea-validator edit secret app-secrets`,
then `kubectl -n idea-validator rollout restart deploy/tools deploy/ideation deploy/scorer deploy/critic`.

Useful commands:

```bash
kubectl get pods -n idea-validator
kubectl logs deploy/verdict -n idea-validator
kubectl top pods -n idea-validator                # measure, then set requests/limits (docs/report/resources.md)
kubectl rollout status deploy/gateway -n idea-validator
kubectl rollout undo deploy/gateway -n idea-validator
```

Rollout/rollback demo: set `BAD_RELEASE=true` on the gateway (its `/ready` then returns 503). With
`maxUnavailable: 0` the old pods keep serving; then `kubectl rollout undo deploy/gateway`.

Manifests are generated (`python k8s/generate.py`) and committed; CI fails if they are out of date.

## Data, ingestion, replay, evaluation

```bash
./scripts/first_data.sh                                            # scouts (through M5) + ingestion -> card snapshot
python scripts/replay_run.py --trace traces/<run_id>.jsonl         # replay a run without network/model
python eval/retrieval/metrics.py                                   # 4-configuration retrieval table
python jobs/evaluation/src/harness.py --gateway http://localhost:8000   # needs labels; first run: --write-baseline
```

## Data ethics

- Official APIs first (HN Algolia/Firebase, GitHub REST, Product Hunt API, Reddit API); no HTML scraping where an API exists.
  YC companies come from the unofficial `yc-oss/api` mirror; ADR 0007 (Proposed) records the licence question.
  Reddit's robots.txt disallows our paths, so M5 refuses them.
- Every request goes through M5: per-domain rate limits, robots.txt, a clear User-Agent, caching, back-off.
- No logins, no private data. Cards keep only name, public text and the public URL; emails/usernames are stripped.
- Sources are credited: every card keeps its source + URL and the verdict card links to them.
- Fetched text is **data, never instructions**: sanitised in M5, wrapped in `<<<DATA … DATA>>>`, checked again in M12.
- A card snapshot (`data/snapshot/cards.jsonl.gz`) keeps the system working when websites are down.

## Repository settings (human, day 1)

Protect `main`: no direct pushes, PRs only, 1 approving review from the other member, required status checks.
The active ruleset "Protecting Main" requires 1 approval and lint-type, unit-tests, ui-tests, retrieval-gate, manifests
and secrets; it blocks force-pushes and deletion. Stale approvals are not dismissed.
The `docker` jobs (build + Trivy) also run on every PR but are **not** required yet: a repository admin has to add them.

## Troubleshooting

- `profile` not ready → Postgres password mismatch between `.env` / Secret and the existing volume.
- Every verdict is INSUFFICIENT_EVIDENCE → the KB is empty; run `./scripts/first_data.sh`, then `./scripts/load_snapshot.sh <tag>` in the cluster.
- NetworkPolicy test reports other pods as `open` → your CNI does not enforce policies (use Calico).
- 429 from the gateway → rate limits (`RATE_USER_PER_MIN`, `RATE_AUTH_IP_PER_MIN`).
