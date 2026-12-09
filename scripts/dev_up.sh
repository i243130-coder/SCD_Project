#!/usr/bin/env bash
# Local dev: build + start everything (migrations run in the profile container). Needs .env and the card snapshot.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then echo "copy .env.example to .env and fill the secrets first"; exit 1; fi
if [ ! -s data/snapshot/cards.jsonl.gz ]; then
  echo "ERROR: data/snapshot/cards.jsonl.gz is missing, and without cards every verdict is INSUFFICIENT EVIDENCE."
  echo "Run ./scripts/first_data.sh first (collects cards from the live sources)."
  exit 1
fi
docker compose up -d --build
docker compose restart kb analyst # they read the snapshot at start
echo "gateway: http://localhost:8000   ui: http://localhost:8080"
