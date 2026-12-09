# Screenshots and captions

The students take every screenshot themselves, on their own runs (deduction 5 forbids anything else). Save each as
`docs/screenshots/NN-name.png`. The caption column is a proposed one-line caption; change it if the screenshot shows
something different. The list follows the brief (Section 6, item 3) and the rubric.

| # | File | Proposed caption | How to produce it |
|---|---|---|---|
| 1a | 01-protected-main.png | The ruleset "Protecting Main" requires a pull request, 1 approval and six status checks. | GitHub → Settings → Rules → Rulesets → Protecting Main. |
| 1b | 01-pr-checks.png | A pull request showing the required checks passing before merge. | Any PR page, "Checks" box at the bottom (e.g. the final PR from `feat/finish-agent-tasks`). |
| 2 | 02-merge-conflict.png | A merge-conflict pull request and how we resolved it. | Not made yet. Two branches change the same lines of `config/verdict.yaml`; open both PRs; merge one; resolve the conflict in the other; screenshot the conflict and the resolved diff. |
| 3a | 03-actions-green.png | GitHub Actions on a pull request: every job green. | Actions → pr-checks → run 48063281977 (PR #9). |
| 3b | 03-actions-red.png | GitHub Actions failing on a pull request. | Actions → run 46046898848 or 46047680282 (PR #1, 2026-11-27). |
| 4a | 04-jenkins-green.png | Jenkins build 15: build, push, deploy and smoke of tag 9645f4e all green. | http://localhost:8081/job/idea-validator/15/ (Stage View). Console text is in `docs/report/evidence/I-jenkins-green.txt`. |
| 4b | 04-jenkins-red.png | Jenkins build 13: the deploy times out on a bad gateway and every service is rolled back. | http://localhost:8081/job/idea-validator/13/ (Stage View and console). See `I-jenkins-red.txt` and the section below. |
| 5 | 05-pods.png | All pods Running on kind, one container per module. | `kubectl -n idea-validator delete job eval-job --ignore-not-found` first, then `kubectl -n idea-validator get pods,svc`. |
| 6a | 06-rollout.png | A rolling update to a bad tag: old pods keep serving while the new pod cannot start. | `ROLLOUT_TIMEOUT=60s bash scripts/deploy.sh bad-demo`, then `kubectl -n idea-validator get pods -l app=gateway`. |
| 6b | 06-rollback.png | Rollback: every service is back on the last good release. | `bash scripts/rollback_if_needed.sh` (ends with "all services are back on …"). See `I-rollback.txt`. |
| 7 | 07-netpol.png | NetworkPolicy test: only M5 reaches the internet; every other module is blocked. | `bash scripts/netpol_test.sh` (ends with "NetworkPolicy test passed"). |
| 8a | 08-ui-profile.png | The profile form with its version badge. | UI http://localhost:8088 → log in → Profile → save. |
| 8b | 08-ui-discover.png | Discover: ranked ideas, each with a verdict and a short reason. | UI → Discover → niche "freelancers invoicing" → Start. |
| 8c | 08-ui-verdict-card.png | A verdict card: gates, six scores with evidence links, weights, confidence and stability. | UI → Validate "Recipe unit converter web page" (GO, BORDERLINE). |
| 8d | 08-ui-challenge.png | Challenge: the critic defends one claim and removes another, and the score changes. | UI → Validate the tenants repair idea → Challenge on two dimensions (see `G-critic-challenge-injection.txt`). |
| 8e | 08-ui-whatif-v2.png | What would make this GO: an option applied, giving version 2 computed by the engine. | On the recipe card, Apply option 0, then History → versions 1 and 2. |
| 8f | 08-ui-insufficient.png | INSUFFICIENT EVIDENCE: the card says what was missing and gives no score. | UI → Validate "An app that grades how well penguins tango on Neptune" → decline the deep search. |
| 9a | 09-trace.png | The trace of one run: agent steps, tool calls, tokens, cost and latency. | On any card → View trace. Without an LLM key tokens and cost show 0; say so in the caption or take it with the key. |
| 9b | 09-dashboard.png | The AgenticOps dashboard in Grafana. | `bash scripts/monitoring_up.sh`, `kubectl -n monitoring port-forward svc/grafana 3000:3000`, run a few validations, open the dashboard. |
| 9c | 09-drift.png | The drift report written after ingestion: freshness, niche coverage and verdict shift. | `GET /api/drift/latest` in the browser, or `python scripts/demo/scen_h.py` section 4. |
| 10a | 10-retrieval.png | Retrieval quality of the search configurations on our confirmed queries. | After confirming at least 20 queries: `python eval/retrieval/metrics.py data/snapshot/cards.jsonl.gz eval/retrieval/queries_real.yaml`. |
| 10b | 10-finetune.png | Base, fine-tuned and hosted models compared against our hand labels. | After training: `python jobs/finetune/compare_models.py`. Not possible yet. |

## How to make the red Jenkins build (screenshot 4)
On a branch Jenkins builds, append this to `k8s/overlays/test/kustomization.yaml` (`deploy.sh` keeps the patch;
check with `kubectl kustomize k8s/overlays/test | grep -A1 BAD_RELEASE`):
```yaml
patches:
- patch: |-
    apiVersion: apps/v1
    kind: Deployment
    metadata: {name: gateway, namespace: idea-validator}
    spec: {template: {spec: {containers: [{name: gateway, env: [{name: BAD_RELEASE, value: "true"}]}]}}}
```
The new gateway pods never become ready (`/ready` → 503), `rollout status --timeout=180s` fails the **Deploy** stage,
and `post { failure }` runs `scripts/rollback_if_needed.sh`. The old pods keep serving (`maxUnavailable: 0`).
Screenshot the red Stage View + console, then delete the patch.
