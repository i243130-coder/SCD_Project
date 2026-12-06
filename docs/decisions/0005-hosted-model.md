# 0005 — Hosted model: Groq free tier, `llama-3.1-8b-instant`

- **Status:** Proposed — TODO(human): create the Groq key, run the label-drafting step, then mark Accepted.
- **Context:** The hosted model is (1) the teacher that drafts fine-tuning labels (`jobs/finetune/label_with_hosted.py`),
  (2) the scorer's fallback after one failed retry, and (3) the model behind ideation and the critic. Constraints from
  the team: **free** (no card, no billing), **nothing to host or keep running ourselves**, lightweight and fast, and an
  OpenAI-compatible API (our `LLMClient` speaks that protocol only).
- **Options:**
  1. **Groq free tier, `llama-3.1-8b-instant`.** OpenAI-compatible endpoint, no credit card; small, fast model.
  2. Google AI Studio (Gemini Flash / Flash-Lite) through its OpenAI-compatible endpoint. Free tier, but free-tier
     prompts may be used to improve Google's products, and model ids change often.
  3. OpenRouter `:free` models. Free, but availability of individual free models varies.
  4. Ollama on our own laptop. Free, but it is self-hosting (must keep a machine running, and the cluster needs egress
     to it); rejected by the team.
- **Decision:** (1). `LLM_BASE_URL=https://api.groq.com/openai/v1`, `HOSTED_MODEL=llama-3.1-8b-instant` (see
  `.env.example`). For drafting teacher labels only, a larger model from Groq's free list may be used for one run:
  `HOSTED_MODEL=<larger free model> python jobs/finetune/label_with_hosted.py`; record which one in the AI-usage log.
- **Why:** Meets all four constraints. Over the limit, the free tier returns HTTP 429 instead of charging, so it cannot
  cost money; our client already retries with back-off, and the scorer falls back to the `rule` backend.
  Not measured yet: TODO(human) add the measured label-drafting time, 429 count and valid-JSON rate here.
- **Limits (check the Groq console → Limits page; third-party pages disagree):** per-model requests/min,
  requests/day and tokens/min caps, applied per organisation. 360 label drafts fit within a day's quota, but they must
  be paced (≈ 30 requests/min), so the run takes ≈ 15 min.
- **Cost:** $0. `max_cost_usd` budgets stay as they are (they also cover a paid provider later).
- **Network:** `allow-llm-egress` lets only ideation, scorer and critic open HTTPS (443) to public addresses; M5 stays
  the only service with general egress. NetworkPolicies cannot match DNS names, so the rule is "public 443", not
  "api.groq.com" only.
- **Privacy:** only idea text and public card snippets are sent; no user e-mail or profile fields.
- **AI use:** Drafted by AI (Claude via Claude Code) from the team's constraints; TODO(human): review.
