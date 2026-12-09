#!/usr/bin/env bash
# Apply the test overlay with every image pinned to TAG, and wait. A failed rollout fails the pipeline.
# The overlay file itself is not rewritten, so patches in it survive and the working tree stays clean.
# MANIFEST=file applies an already rendered release instead (scripts/rollback_if_needed.sh uses this).
set -euo pipefail
cd "$(dirname "$0")/.."
NS=idea-validator
if [ -n "${MANIFEST:-}" ]; then
  kubectl apply -f "$MANIFEST"
else
  TAG="${1:?usage: deploy.sh TAG}"
  bash scripts/render.sh "$TAG" | kubectl apply -f -
fi
# "apply" does not remove policies that older versions had; with these two, other pods than M5 could leave the cluster
kubectl -n "$NS" delete networkpolicy allow-llm-egress allow-model-import --ignore-not-found
# First start: the KB is not ready until it has cards, so load the snapshot before waiting (SNAPSHOT=path).
if [ -n "${SNAPSHOT:-}" ] && [ -n "${TAG:-}" ]; then bash scripts/load_snapshot.sh "$TAG" "$SNAPSHOT"; fi
for d in gateway ui profile orchestrator tools scouts kb analyst ideation validators scorer verdict critic agentops; do
  kubectl -n "$NS" rollout status "deploy/$d" --timeout="${ROLLOUT_TIMEOUT:-180s}"
done
