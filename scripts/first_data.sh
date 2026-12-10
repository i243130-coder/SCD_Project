#!/usr/bin/env bash
# Build the card snapshot from live sources (Hacker News, GitHub, YC) through M5. The repo ships no third-party data, so
# a fresh clone needs this once; run it again for fresher cards. Needs Docker and .env. GITHUB_TOKEN in .env is optional
# but raises GitHub's search limit. YC is decision record 0007 (Proposed): set SOURCES="hn github" to leave it out.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
if [ ! -f .env ]; then echo "copy .env.example to .env and fill the secrets first"; exit 1; fi
mkdir -p data/snapshot
docker compose up -d --build --wait redis tools
# YC_MAX_ITEMS keeps the newest companies only, so one source does not dominate the knowledge base
scout() { docker compose run --rm --no-deps -e YC_MAX_ITEMS="${YC_MAX_ITEMS:-700}" scouts python -m src.main "$@"; }
docker compose build scouts
IFS=',' read -ra TOPICS <<<"${TOPICS:-developer tools,education,freelancers,productivity,small business,health}"
ok=0
for s in ${SOURCES:-hn github yc}; do
  if [ "$s" = yc ]; then
    out=$(scout --source yc --max-pages 1) && echo "$out"
    if grep -q '"status": "ok"' <<<"$out"; then ok=$((ok + 1)); fi
    continue
  fi
  got=0
  for t in "${TOPICS[@]}"; do
    out=$(scout --source "$s" --query "$t" --max-pages "${PAGES:-5}") && echo "$out"
    if grep -q '"status": "ok"' <<<"$out"; then got=1; fi
  done
  ok=$((ok + got))
done
if [ "$ok" -lt 2 ]; then
  echo "ERROR: fewer than 2 sources answered; a verdict needs evidence from 2 platforms. Try again later."
  exit 1
fi
docker compose --profile jobs run --rm --build ingestion
test -s data/snapshot/cards.jsonl.gz || { echo "ERROR: no snapshot was written"; exit 1; }
echo "snapshot ready: data/snapshot/cards.jsonl.gz"
