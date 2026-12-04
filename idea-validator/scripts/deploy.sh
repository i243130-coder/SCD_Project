#!/usr/bin/env bash
# Pin every image to TAG in the test overlay, apply, and wait. A failed rollout fails the pipeline.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:?usage: deploy.sh TAG}"
REGISTRY="${REGISTRY:-localhost:5001}"
# Rewrite the test overlay's image pins with plain shell (no standalone `kustomize` binary needed; works on Windows/Git Bash).
OVERLAY=k8s/overlays/test/kustomization.yaml
{
  printf 'apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
- ../../base
images:
'
  for m in gateway ui profile orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops ingestion evaluation; do
    printf -- '- name: registry/%s
  newName: %s/%s
  newTag: %s
' "$m" "$REGISTRY" "$m" "$TAG"
  done
} > "$OVERLAY"
kubectl apply -k k8s/overlays/test
for d in gateway ui profile orchestrator tools kb analyst ideation validators scorer verdict critic agentops; do
  kubectl -n idea-validator rollout status "deploy/$d" --timeout=180s
done
