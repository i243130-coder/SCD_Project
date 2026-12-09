#!/usr/bin/env bash
# Collect real raw items for the knowledge base through the M5 tool layer (POST /fetch).
# Prereqs: redis + tools service running (see docs/report/data.md), GITHUB_TOKEN only in the tools process env.
# Usage: TOOLS_URL=http://localhost:8101 RAW_DIR=data/raw bash scripts/collect_real_data.sh
set -u
cd "$(dirname "$0")/../services/scouts"
PY="${PY:-../../.venv/Scripts/python.exe}"
HN_QUERIES=("developer tools" "education" "health" "fintech" "climate" "productivity" "AI assistant" "open source" "privacy" \
  "marketplace" "automation" "analytics" "e-commerce" "mental health" "language learning" "freelancers" "small business" \
  "no-code" "accessibility" "food" "travel" "real estate" "legal" "music" "gaming" "security" "api" "data" "writing" "calendar")
GH_QUERIES=("topic:saas" "topic:developer-tools" "topic:education" "topic:healthcare" "topic:fintech" "topic:climate" \
  "topic:productivity" "topic:llm" "topic:ai-agents" "topic:automation" "topic:privacy" "topic:self-hosted" "topic:e-commerce" \
  "topic:analytics" "topic:no-code" "topic:accessibility" "topic:note-taking" "topic:finance" "topic:edtech" "topic:chatbot" \
  "topic:devops" "topic:security" "topic:crm" "topic:open-source-alternative")
hn() { for q in "${HN_QUERIES[@]}"; do echo "hn [$q]"; $PY -m src.main --source hn --query "$q" --max-pages 10; sleep 1.2; done; }
gh_() { for q in "${GH_QUERIES[@]}"; do echo "github [$q]"; $PY -m src.main --source github --query "$q" --max-pages 10; sleep 1.2; done; }
yc() { echo "yc"; $PY -m src.main --source yc --max-pages 1; }
yc & hn & gh_ & wait
