#!/usr/bin/env bash
# Remember TAG as the last good release (its full manifest, in the ConfigMap `last-good-release`).
# Run it only after the smoke test passed; rollback_if_needed.sh restores it. The manifest contains no secret values.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:?usage: mark_good.sh TAG}"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
bash scripts/render.sh "$TAG" >"$TMP/manifest.yaml"
kubectl -n idea-validator create configmap last-good-release --from-literal=tag="$TAG" \
  --from-file=manifest.yaml="$(cygpath -m "$TMP/manifest.yaml" 2>/dev/null || echo "$TMP/manifest.yaml")" \
  --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f -
echo "last good release: $TAG"
