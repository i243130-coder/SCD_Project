# 0007 — Third data source: Y Combinator companies from the `yc-oss/api` mirror

- **Status:** Proposed. Humans must accept it (or pick an alternative) before the YC data is used for anything beyond
  local development. The agent that drafted it did not decide it.
- **Context:** Requirement R-M6 asks for at least 3 sources, and the project brief names "YC directory" as one of them.
  Today we have two (Hacker News, GitHub). A YC scout already exists (`services/scouts/src/sources/yc.py`); the open
  question is where it may read from.
- **Facts (checked 2026-12-08):**
  - `yc-oss/api` (https://github.com/yc-oss/api, served at `https://yc-oss.github.io/api/`) is an **unofficial mirror**
    of YC's public company-directory index. It is not run by YC.
  - It has **no licence file**. Without a licence, the default is "all rights reserved": we have no explicit
    permission to copy or redistribute the data.
  - `https://www.ycombinator.com/robots.txt` **disallows `/companies?*`**, which is the directory's query interface.
    The mirror exists because of that; using it avoids our crawler touching the disallowed paths, but it does not make
    the licence question go away.
  - The scout's old default, `https://www.ycombinator.com/companies/export.json`, is **not a real, documented
    endpoint**. It was never what we used.
  - What was actually used (the M5 log does not record URLs, so this is inferred from the data): the 700 raw items in
    `data/raw/yc-1796373878.jsonl` all exist in `https://yc-oss.github.io/api/companies/all.json` (700 of 700 ids, 697
    of 700 identical `website`), with the scout's `YC_MAX_ITEMS=700` cap keeping the most recently launched companies
    (batches Winter 2025 to Winter 2026). `https://yc-oss.github.io/api/companies/all.json` is now the scout's default.
  - Fields we keep: name, website, one-liner, long description, batch, status, industry/tags, launch date. They are
    business descriptions written by the companies for a public directory. No personal data is collected (founder
    names are not stored). Our PII scrub (e-mails, @mentions) still runs over the text.
- **Risk:**
  1. Licence: using unlicensed third-party data in a university project is low-stakes, but redistribution is not
     allowed by default, so the data must never leave our machines.
  2. Terms: YC's own terms may restrict automated copying of the directory. We have not obtained a permission.
  3. Reliability: the mirror may stop updating or disappear; a single file of about 6,400 companies (2.2 MB at the
     time of checking).
  4. Skew: 673 of our 15,612 cards (4.3%) come from YC, and all are launched in the last two years. The source adds a
     platform for the evidence gate, not volume.
- **Options:**
  1. **`yc-oss/api` mirror, text kept local (proposed).** Works today, free, no account. Risks above.
  2. **Product Hunt API with a developer token.** Official, documented API with its own terms; needs a token in
     `.env` / the `app-secrets` Secret (a team member creates it). Commercial-use limits in Product Hunt's terms
     apply; our use is non-commercial coursework. The scout (`producthunt.py`) already exists.
  3. **Reddit OAuth app.** Official API, needs an OAuth app and user agent; rate limits are strict, and posts contain
     usernames (more PII to scrub). The scout (`reddit.py`) already exists.
  4. **Drop the third source** and say so in the report. Fails R-M6 as written.
- **Decision (proposed):** Option 1 for now, **with the condition that YC text stays local and uncommitted**: `data/`
  is git-ignored on purpose, no card text goes into git, the report, or the committed evidence files (counts and ids
  only), and no model weights or fine-tuning data derived from it are published. If the team is not comfortable with
  the licence risk, take option 2 (Product Hunt) and keep YC as an optional, off-by-default source. Nothing in code
  depends on this choice: `YC_DATASET_URL` selects the file.
- **Operational note:** M5's allow-list must contain the host the scout reads from. The mirror's host is
  `yc-oss.github.io`; M5's default list (`services/tools/src/allowlist.py`, and `ALLOWED_DOMAINS` in `k8s/generate.py` /
  `k8s/base/configmaps.yaml`) has `www.ycombinator.com` instead. In the cluster the YC scout fails with "domain not
  allow-listed" until `yc-oss.github.io` is added (keeping `www.ycombinator.com` out would be the stricter choice,
  since nothing now fetches from it). M5 also checks `robots.txt` on the host it fetches; on 2026-12-08
  `https://yc-oss.github.io/robots.txt` returned HTTP 404 (no rules), and `https://www.ycombinator.com/robots.txt`
  does contain `Disallow: /companies?*`.
- **Cost:** none (free, one file). A person has to accept or reject this record.
- **AI use:** Drafted by an AI agent (Claude via Claude Code) from facts supplied by the team lead, plus the
  data comparison above (run on 2026-12-08). TODO(human): review, then change the Status.
