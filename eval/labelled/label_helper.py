"""Interactive labelling helper: shows each idea + profile and records ONE member's verdict.

    python eval/labelled/label_helper.py --member "Talha Sami"
    python eval/labelled/label_helper.py --resolve        # afterwards, together: settle the disagreements

Labelling is independent: the other member's answer is never shown. Every answer is saved at once (Ctrl+C is safe).
`human_verdict` is set only when both members gave the same verdict, or when a disagreement was resolved together.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml

P = Path(__file__).with_name("ideas.yaml")
CHOICES = {"g": "GO", "p": "PIVOT", "n": "NO-GO", "i": "INSUFFICIENT_EVIDENCE"}
MEMBERS_NEEDED = 2


def record(item: dict[str, Any], member: str, verdict: str) -> None:
    labels = item.setdefault("labels", {})
    labels[member] = verdict
    item["labelled_by"] = sorted(labels)
    agreed = len(labels) >= MEMBERS_NEEDED and len(set(labels.values())) == 1
    item["human_verdict"] = verdict if agreed else None


def disagreement(item: dict[str, Any]) -> bool:
    return len(set(item.get("labels", {}).values())) > 1 and not item.get("human_verdict")


def resolve(item: dict[str, Any], verdict: str, reason: str) -> None:
    said = ", ".join(f"{m}: {v}" for m, v in sorted(item["labels"].items()))
    item["human_verdict"] = verdict
    item["notes"] = f"disagreement ({said}); resolved together: {reason}"


def save(path: Path, data: dict[str, Any]) -> None:
    """Keeps the comment header, which yaml.safe_dump would drop."""
    header = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        if not line.startswith("#"):
            break
        header.append(line)
    body = yaml.safe_dump(data, sort_keys=False, width=120, allow_unicode=True)
    path.write_text("".join(header) + body, encoding="utf-8", newline="\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--member")
    who.add_argument("--resolve", action="store_true")
    a = ap.parse_args()
    data = yaml.safe_load(P.read_text(encoding="utf-8"))
    for it in data["ideas"]:
        if a.resolve and not disagreement(it) or a.member in it.get("labels", {}):
            continue
        print(f"\n[{it['id']}] {it['idea']}\nprofile: {it['profile']}")
        if a.resolve:
            print(f"labels: {it['labels']}")
        c = input("verdict [g=GO p=PIVOT n=NO-GO i=INSUFFICIENT, enter=skip]: ").strip().lower()
        if c not in CHOICES:
            continue
        if a.resolve:
            resolve(it, CHOICES[c], input("why: ").strip())
        else:
            record(it, a.member, CHOICES[c])
        save(P, data)


if __name__ == "__main__":
    main()
