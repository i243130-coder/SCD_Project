# 0005 — Hosted model: Groq free tier, `openai/gpt-oss-20b`

- **Status:** Proposed — TODO(human): create the Groq key, run the label-drafting step, then mark Accepted.
- **Context:** The hosted model is (1) the teacher that drafts fine-tuning labels (`jobs/finetune/label_with_hosted.py`),
  (2) the scorer's fallback after one failed retry, and (3) the model behind ideation and the critic. Constraints from
  the team: **free** (no card, no billing), **nothing to host or keep running ourselves**, lightweight and fast, and an
  OpenAI-compatible API (our `LLMClient` speaks that protocol only).
- **Options:**
  1. **Groq free tier, `openai/gpt-oss-20b`.** OpenAI-compatible endpoint, no credit card; small, fast open-weight model.
  2. Google AI Studio (Gemini Flash / Flash-Lite) through its OpenAI-compatible endpoint. Free tier, but free-tier
     prompts may be used to improve Google's products, and model ids change often.
  3. OpenRouter `:free` models. Free, but availability of individual free models varies.
  4. Ollama on our own laptop. Free, but it is self-hosting (must keep a machine running, and the cluster needs egress
     to it); rejected by the team.
- **Decision:** (1). `LLM_BASE_URL=https://api.groq.com/openai/v1`, `HOSTED_MODEL=openai/gpt-oss-20b` (see
  `.env.example`). For drafting teacher labels only, a larger model from Groq's free list may be used for one run:
  `HOSTED_MODEL=<larger free model> python jobs/finetune/label_with_hosted.py`; record which one in the AI-usage log.
- **Why:** Meets all four constraints. Over the limit, the free tier returns HTTP 429 instead of charging, so it cannot
  cost money; our client already retries with back-off, and the scorer falls back to the `rule` backend.
  Not measured yet: TODO(human) add the measured label-drafting time, 429 count and valid-JSON rate here.
- **Measured 2026-12-06 with our key:** `llama-3.1-8b-instant` (first choice) no longer exists on Groq
  (`model_not_found`); `GET /models` listed gpt-oss-20b/120b, qwen3.8-27b and others. One real labelling prompt on
  gpt-oss-20b: 0.8 s, 679 prompt + 221 completion tokens (182 of them reasoning), valid JSON, and it correctly
  abstained (`score: null`) when shown no evidence. Free-tier limits from the response headers: **1,000 requests/day,
  8,000 tokens/minute**, so ~6 labels/minute: the 360 drafts take about an hour. `label_with_hosted.py` waits on
  HTTP 429 (honours `retry-after`), saves every row and resumes.
- **Measured 2026-12-07:** a third limit, **200,000 tokens/day** (rolling 24 h) for this model; one labelling call is
  ~1,250 tokens, so **~160 labels/day** on the free tier. Lessons, all fixed in `label_with_hosted.py`: the client's
  instant retries on 429 burned ~5 requests/row (now one call per 9 s); a hung connection after a laptop suspend stalled
  a run for 7 h (now a 60 s per-call timeout); a tokens-per-day 429 with a long `retry-after` slept silently (now the run
  stops with `QuotaExhausted` and is simply re-run later). ~1 in 5 replies fail Groq's JSON check and are retried.
- **Cost:** $0. `max_cost_usd` budgets stay as they are (they also cover a paid provider later).
- **Network:** `allow-llm-egress` lets only ideation, scorer and critic open HTTPS (443) to public addresses; M5 stays
  the only service with general egress. NetworkPolicies cannot match DNS names, so the rule is "public 443", not
  "api.groq.com" only.
- **Privacy:** only idea text and public card snippets are sent; no user e-mail or profile fields.
- **AI use:** Drafted by AI (Claude via Claude Code) from the team's constraints; TODO(human): review.
