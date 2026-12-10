"""Read-only report on a snapshot: cards per source, published range, balance, PII check, spam check.
    cd jobs/ingestion && python -m src.stats ../../data/snapshot/cards.jsonl.gz
Prints counts only (no post text)."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from ivcommon.spam import is_spam

from .ingest import EMAIL, USER_MENTION, load_jsonl


def report(cards: list[dict]) -> str:
    n = len(cards)
    by_src = Counter(c["source"] for c in cards)
    lines = [
        "| Source | Cards | Share | Published min | Published max | No date | < 40 chars |",
        "|---|---|---|---|---|---|---|",
    ]
    for s, k in sorted(by_src.items()):
        grp = [c for c in cards if c["source"] == s]
        dates = sorted(str(c["published_at"])[:10] for c in grp if c.get("published_at"))
        short = sum(len(c.get("text") or "") < 40 for c in grp)
        lines.append(
            f"| {s} | {k} | {100 * k / n:.1f}% | {dates[0] if dates else '-'} | {dates[-1] if dates else '-'} "
            f"| {len(grp) - len(dates)} | {short} |"
        )
    lines.append(f"| **total** | **{n}** | | | | | |")
    multi = sum(len({s["platform"] for s in c["sources"]}) >= 2 for c in cards)
    emails = sum(bool(EMAIL.search(c.get("text", "") + c.get("name", ""))) for c in cards)
    mentions = sum(bool(USER_MENTION.search(c.get("text", "") + c.get("name", ""))) for c in cards)
    lines += [
        "",
        f"- cards on 2+ platforms: {multi}",
        f"- PII check: cards with an e-mail address left: {emails}; with an @user / u/user mention left: {mentions}",
        f"- spam check: cards that the shared spam filter would still drop: {sum(is_spam(c) for c in cards)}",
        f"- largest source: {by_src.most_common(1)[0][0]} ({100 * by_src.most_common(1)[0][1] / n:.1f}% of cards)",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    print(report(load_jsonl(Path(sys.argv[1] if len(sys.argv) > 1 else "../../data/snapshot/cards.jsonl.gz"))))
