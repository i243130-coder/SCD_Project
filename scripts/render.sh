#!/usr/bin/env bash
# Print the test overlay with every image pinned to TAG.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${1:?usage: render.sh TAG}"
REGISTRY="${REGISTRY:-localhost:5001}"
kubectl kustomize k8s/overlays/test | sed -E "s#image: localhost:5001/([a-z-]+):dev#image: $REGISTRY/\1:$TAG#"
