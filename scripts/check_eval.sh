#!/usr/bin/env bash
# Waits for the eval Job to finish, prints its result, and fails on regression or missing labels.
set -euo pipefail
NS=idea-validator
for _ in $(seq 1 360); do
  S=$(kubectl -n "$NS" get job eval-job -o jsonpath='{.status.succeeded}/{.status.failed}')
  case "$S" in
    1/*) kubectl -n "$NS" logs job/eval-job | tail -5; exit 0 ;;
    */1) kubectl -n "$NS" logs job/eval-job | tail -20; echo "evaluation Job failed"; exit 1 ;;
  esac
  sleep 5
done
echo "evaluation Job did not finish in 30 minutes"
exit 1
