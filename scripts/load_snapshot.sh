#!/usr/bin/env bash
# Copy a card snapshot onto the card-snapshot volume and publish it to Postgres + Qdrant (first start, or a new
# snapshot). Usage: REGISTRY=... ./scripts/load_snapshot.sh TAG [data/snapshot/cards.jsonl.gz]
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:?usage: load_snapshot.sh TAG [snapshot]}"
SNAP="${2:-data/snapshot/cards.jsonl.gz}"
REGISTRY="${REGISTRY:-localhost:5001}"
NS=idea-validator
export MSYS_NO_PATHCONV=1
IMG="s#registry/kb:set-by-deploy#$REGISTRY/kb:$TAG#"
kubectl -n "$NS" delete job publish-snapshot --ignore-not-found
kubectl -n "$NS" delete pod snapshot-copy --ignore-not-found
sed "$IMG" k8s/base/jobs/snapshot-copy-pod.yaml | kubectl apply -f -
trap 'kubectl -n "$NS" delete pod snapshot-copy --ignore-not-found --wait=false' EXIT
kubectl -n "$NS" wait --for=condition=Ready pod/snapshot-copy --timeout=600s
kubectl -n "$NS" exec -i snapshot-copy -- sh -c \
  'cat > /data/snapshot/cards.new && mv /data/snapshot/cards.new /data/snapshot/cards.jsonl.gz' <"$SNAP"
kubectl -n "$NS" rollout status statefulset/postgres --timeout=600s
kubectl -n "$NS" rollout status statefulset/qdrant --timeout=600s
sed "$IMG" k8s/base/jobs/publish-snapshot-job.yaml | kubectl apply -f -
kubectl -n "$NS" wait --for=condition=complete job/publish-snapshot --timeout=900s
kubectl -n "$NS" logs job/publish-snapshot | tail -3
