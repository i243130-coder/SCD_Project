# Contribution table (R-G21, R-S5)

The factual rows were filled by the coding agent on 2026-12-09 from `git shortlog -sn` and
`gh pr list -R i243130-coder/SCD_Project --state all`. **Re-count them after the final PR is merged**: the table must
match the git history of the submitted `main`. Hours, modules owned and signatures are for the members only.

Much of the code was written by AI agents (Claude via Claude Code) running on each member's machine and committing
under that member's git account, as recorded in `docs/ai-usage-log.md`. The commit counts below therefore show whose
account and machine the work came from, not who typed each line.

| Area | Member 1: Talha Sami (24I-3118) | Member 2: Muhammad Zain Bin Jabir (24I-3130) |
|---|---|---|
| Modules owned | TODO(human) | TODO(human) |
| Commits on `origin/main` (`git shortlog -sn origin/main`, merges included) | 1 | 17 (9 without merge commits) |
| Commits on `feat/finish-agent-tasks` at 5689a6b (not merged yet) | 14 (13 of them only on this branch, 2026-12-09) | 17 (9 without merge commits; all already on `main`) |
| Main areas changed in those commits (`git log --name-only`) | k8s, scripts, docs, libs, KB, orchestrator, tools, scouts, validators, UI | initial project (`idea-validator/`), k8s, fine-tuning, UI, profile, orchestrator, schemas, eval |
| Pull requests authored | #2 (merged) | #1, #3, #4, #5, #6, #7, #8, #9 (all merged) |
| Pull requests reviewed | none yet | #2 (approved); comments on own PRs #1 and #8 |
| Approximate hours | | |
| Signature | | |

TODO(human): before signing, open the final PR from `feat/finish-agent-tasks` (Talha), have it reviewed (Muhammad Zain)
and merged, let Talha review at least one PR, then update the commit and PR rows.
