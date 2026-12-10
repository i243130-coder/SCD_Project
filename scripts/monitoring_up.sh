#!/usr/bin/env bash
# Local demo monitoring: Prometheus + Grafana in namespace "monitoring" (manifests: k8s/monitoring).
#   scripts/monitoring_up.sh                 apply, wait for Ready, print how to open Grafana
#   scripts/monitoring_up.sh --show-password print the admin password (anonymous viewer access needs no login)
# Executable bit: git update-index --chmod=+x scripts/monitoring_up.sh   (or run with `bash`).
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
CTX=kind-iv
K="kubectl --context $CTX"

if [ "${1:-}" = "--show-password" ]; then
  $K -n monitoring get secret grafana-admin -o jsonpath='{.data.password}' | base64 -d; echo
  exit 0
fi

$K apply -f k8s/monitoring/namespace.yaml
# the admin password is random, lives only in the cluster, and is never printed unless asked for
if ! $K -n monitoring get secret grafana-admin >/dev/null 2>&1; then
  pw=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)
  $K -n monitoring create secret generic grafana-admin --from-literal=password="$pw" >/dev/null
fi
# dashboard.json is shared with k8s/base/grafana, hence the relaxed load restrictor
$K kustomize --load-restrictor=LoadRestrictionsNone k8s/monitoring | $K apply -f -
$K -n monitoring rollout status deploy/prometheus --timeout=180s
$K -n monitoring rollout status deploy/grafana --timeout=180s
cat <<MSG

Monitoring is up. Open Grafana (anonymous viewer, dashboard "Idea Validator - AgenticOps" is the home page):
  kubectl --context $CTX -n monitoring port-forward svc/grafana 3000:3000
  then browse http://localhost:3000
Prometheus (optional):
  kubectl --context $CTX -n monitoring port-forward svc/prometheus 9090:9090
Admin password: scripts/monitoring_up.sh --show-password
MSG
