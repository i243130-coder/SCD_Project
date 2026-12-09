# AI-usage log (R-02)

The "What you changed" and "Why" columns are filled in by the **humans** who reviewed the output.
The AI agents ran on the members' own machines and committed under the member's git account (commits since 2026-12-09
on `feat/finish-agent-tasks` carry a `Co-Authored-By: Claude` line).

| Date | Tool | What you asked for | What you changed | Why |
|---|---|---|---|---|
| 2026-11-27 | Claude (Opus) via Claude Code | Phase 0 scaffold: repo layout, PROGRESS.md, configs, CI templates, docs templates | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | `libs/common` (schemas, LLM record/replay client, tracing, health, metrics, budget) + JSON-Schema export | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | M11 Verdict Engine (`services/verdict`) + the full §9.5 test list incl. worked example | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | M5 tool layer (allow-list, robots, rate limit, sanitiser) + tests | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | M12 critic (input rail, injection detector, claim check, approval policy) + tests | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | M2 profile (layered routes/services/repositories, Alembic), M1 gateway (JWT, rate limit, SSE), M3 orchestrator state machines | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | Service stubs, Dockerfiles, docker-compose, Kubernetes manifests, NetworkPolicies, GitHub Actions, Jenkinsfile, scripts | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | Six rubrics @v1 and prompt files @v1 + registry lock | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | M4 scouts, M6 KB hybrid search, M6i ingestion, M7 analyst, M8 ideation, M9 validators, M10 scorer, M13 agentops + replay script | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | Retrieval eval harness, proposed queries on a synthetic fixture, behaviour tests §15, evaluation harness, tuning script, labelling helper | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | Fine-tuning pipeline (dataset, review tool, split, train script/notebook, merge+quantise, comparison) | TODO(human) | TODO(human) |
| 2026-11-27 | Claude (Opus) via Claude Code | React UI + component tests, Grafana dashboard JSON, README, architecture doc, report draft, PROGRESS.md | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus, Sonnet) via Claude Code | Draft idea texts lab_003-lab_040 (no verdicts), labelling helper, tuning script with a held-out set, ADR 0006 | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus, Sonnet) via Claude Code | Wider spam filter, YC source (ADR 0007), ingestion of 17,789 cards, retrieval benchmark tooling | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus, Sonnet) via Claude Code | kind cluster and Jenkins bring-up, Postgres/Qdrant KB, end-to-end, network, load and rollback tests, and the bug fixes they led to | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus, Sonnet) via Claude Code | Update of PROGRESS.md, HANDOFF.md and the report draft; three AI review passes against the brief | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Review of the teachers' failing test ideas; fixes to the risk gate (fraud, drugs, weapons, malware, covert surveillance), effort sizes, "like X" duplicates and what-if limits (commit 16a39ee); re-run in `teacher-ideas.txt` | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Internal token on every service, one-time stream tickets, UI error states, honest challenge and claim check, real usage and budgets, replay (commits 5235b0e, 44e682e) | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Fixes for bugs found on the cluster: robots.txt matching, atomic rate limit, fresh scheduled scouts, double resume, duplicate events, eval with cached verdicts (commits ae3f4b7, 8a70ba6) | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Jenkins last-good-release and full rollback (a926f7f); deploy of tag 9645f4e by Jenkins; green and deliberately red builds; rollback, NetworkPolicy and load tests | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Prometheus and Grafana in the cluster with the project dashboard (commit 1c463cc, `monitoring.txt`) | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Demo scenario scripts `scripts/demo/` and the saved evidence for every rubric section (commit 5689a6b) | TODO(human) | TODO(human) |
| 2026-12-09 | Claude (Opus) via Claude Code | Documentation pass: demo checklist, report draft, resources, captions, contribution-table facts, PROGRESS/HANDOFF/README/architecture made consistent with the evidence | TODO(human) | TODO(human) |
