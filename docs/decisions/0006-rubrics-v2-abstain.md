# 0006 — Rubrics v2: "no evidence" means abstain, not 0

- **Status:** Proposed (the team decides; the v1 rubrics are unchanged)
- **Context:** Every v1 rubric says "if no evidence supports a score, abstain", but its level-0 example expects
  `score: 0` with no evidence ids. The two rules contradict each other. During the hand checks (69 rows, 39 of them
  abstentions) Muhammad Zain followed the abstain rule.
- **Options:** (1) keep v1 and document the convention; (2) v2: level 0 needs a cited quote showing the worst case, and
  missing evidence always means abstain; (3) drop the abstain rule and score missing evidence as 0.
- **Decision (proposed):** (2).
- **Why:** The brief says "every score cites evidence ids, otherwise the scorer abstains", which rules out (3). It also
  matches the labels the fine-tuned model will learn from.
- **Cost:** Six new `rubrics/*@v2.yaml` files and a `registry.lock` update. Drafted labels that score 0 without
  evidence need redrafting or dropping, and cached verdicts are invalidated because the rubric set is in the cache key.
  Best done before training, not after.
- **AI use:** Drafted by AI (Claude via Claude Code) from the conventions in HANDOFF.md section 2. TODO(human): review.
