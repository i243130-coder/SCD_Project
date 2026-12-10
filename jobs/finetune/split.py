"""Group-aware split BY IDEA (seed fixed): ~70% train / 10% val / 20% test; one idea never appears in two sets.
Hand-checked examples go to test (final comparison only); training early-stops on val. Writes train.jsonl,
val.jsonl, test.jsonl, checked_ids.txt, dataset_card.md."""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from pathlib import Path
from typing import Any

from common import (
    CHECKS,
    drop_spam_rows,
    key,
    labelled_ideas,
    norm,
    read_jsonl,
    spam_by_idea,
    spam_ids,
    to_chat,
    with_checks,
    write_jsonl,
)
from serving import score_request

HERE = Path(__file__).parent
SEED = 42


def usable(r: dict[str, Any]) -> bool:
    """A training target must be a real label: drafts that failed are never taught to the model."""
    lab = r.get("label") or {}
    return bool(lab) and not str(lab.get("reason", "")).startswith("draft failed")


def split(
    rows: list[dict[str, Any]],
    test_frac: float = 0.2,
    val_frac: float = 0.1,
    seed: int = SEED,
    spam: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Group-aware split BY IDEA into train / val / test. Hand-checked ideas go to test, which is used ONLY for the
    final comparison (compare_models.py); val (held out from the rest) is what training early-stops on."""
    excl = labelled_ideas()
    rows, _ = drop_spam_rows(rows, spam)  # spam ideas (ivcommon.spam) never reach any set
    rows = [r for r in rows if norm(r["idea"].split(":", 1)[-1]) not in excl and norm(r["idea"]) not in excl]
    ideas = {r["idea_id"] for r in rows}
    checked_ideas = {r["idea_id"] for r in rows if r.get("checked")}
    others = sorted(ideas - checked_ideas)
    random.Random(seed).shuffle(others)
    n_test_extra = max(0, int(test_frac * len(ideas)) - len(checked_ideas))
    test_ideas = checked_ideas | set(others[:n_test_extra])
    rest = others[n_test_extra:]
    val_ideas = set(rest[: max(1, int(val_frac * len(ideas)))]) if rest else set()
    test = [r for r in rows if r["idea_id"] in test_ideas]
    val = [r for r in rows if r["idea_id"] in val_ideas and usable(r)]
    train = [r for r in rows if r["idea_id"] not in test_ideas | val_ideas and usable(r)]
    return train, val, test


def main() -> None:
    rows = with_checks(read_jsonl(HERE / "data/raw/drafts.jsonl"), read_jsonl(CHECKS))
    snapshot_spam = spam_ids()  # None when there is no snapshot; the idea-text check below still runs
    if snapshot_spam is None:
        print("NOTE: data/snapshot/cards.jsonl.gz not found; spam is recognised from the idea text only")
    spam = spam_by_idea(rows, snapshot_spam)
    rows, spam_rows = drop_spam_rows(rows, spam)
    spam_checked = [r for r in spam_rows if r.get("checked")]
    for r in spam_checked:  # never silent: a human spent time on these rows
        print(f"DROPPED hand-checked spam row {key(r)} (rule {spam[r['idea_id']]}); human_checks.jsonl untouched")
    train, val, test = split(rows)
    write_jsonl(HERE / "data/train.jsonl", [to_chat(r) for r in train])
    write_jsonl(HERE / "data/val.jsonl", [to_chat(r) for r in val])
    write_jsonl(
        HERE / "data/test.jsonl",
        [
            to_chat(r)
            | {
                "checked": r.get("checked", False),
                "human_score": r["label"].get("score"),
                "request": score_request(r).model_dump(mode="json"),  # what compare_models.py sends to each model
            }
            for r in test
        ],
    )
    longest = max((sum(len(m["content"]) for m in to_chat(r)["messages"]) for r in train + val), default=0)
    checked = [r for r in rows if r.get("checked")]
    (HERE / "data/checked_ids.txt").write_text(
        "".join(f"{r['idea_id']}|{r['dimension']}|{r['checked_by']}\n" for r in checked)
    )
    lv = Counter(
        (r["dimension"], None if r["label"].get("score") is None else int(round(r["label"]["score"]))) for r in rows
    )
    h = hashlib.sha256((HERE / "data/train.jsonl").read_bytes()).hexdigest()[:12]
    lines = [
        "# Dataset card",
        "",
        f"- examples: {len(rows)} (train {len(train)}, val {len(val)} for early stopping, test {len(test)})",
        f"- failed drafts left out of train/val: {sum(not usable(r) for r in rows)}",
        f"- spam rows dropped before the split: {len(spam_rows)} (of which hand-checked: {len(spam_checked)})",
        *[f"  - hand-checked row dropped as spam ({spam[r['idea_id']]}): {key(r)}" for r in spam_checked],
        f"- hand-checked: {len(checked)} (all in test)",
        f"- rows without evidence: {sum(not r['evidence'] for r in rows)}; abstentions: "
        f"{sum(r['label'].get('score') is None for r in rows)}",
        f"- longest train/val row: {longest} characters (about {longest // 4} tokens; the limit is max_seq_len 2048)",
        f"- train sha256: {h}",
        "",
        "| dimension | level | n |",
        "|---|---|---|",
    ]
    lines += [
        f"| {d} | {lvl} | {n} |"
        for (d, lvl), n in sorted(lv.items(), key=lambda x: (x[0][0], -1 if x[0][1] is None else x[0][1]))
    ]
    (HERE / "dataset_card.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:5]))


if __name__ == "__main__":
    main()
