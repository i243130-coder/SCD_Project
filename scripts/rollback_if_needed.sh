#!/usr/bin/env bash
# After a failed deploy or smoke test: put EVERY service back on the last good release (scripts/mark_good.sh).
# Without a recorded release (first deploy) only the unhealthy deployments can be undone, and the script says so.
set -uo pipefail
cd "$(dirname "$0")/.."
NS=idea-validator
TAG=$(kubectl -n "$NS" get configmap last-good-release --ignore-not-found -o jsonpath='{.data.tag}') || exit 1
if [ -n "$TAG" ]; then
  echo "restoring release $TAG for all services"
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  kubectl -n "$NS" get configmap last-good-release -o jsonpath='{.data.manifest\.yaml}' >"$TMP/m.yaml" || exit 1
  MANIFEST="$(cygpath -m "$TMP/m.yaml" 2>/dev/null || echo "$TMP/m.yaml")" bash scripts/deploy.sh || exit 1
  echo "all services are back on $TAG"
  exit 0
fi
echo "no recorded good release: undoing unhealthy deployments only, the others stay on the new tag"
for d in $(kubectl -n "$NS" get deploy -o name); do
  if ! kubectl -n "$NS" rollout status "$d" --timeout=20s >/dev/null 2>&1; then
    echo "rolling back $d"
    kubectl -n "$NS" rollout undo "$d"
  fi
done
exit 1
