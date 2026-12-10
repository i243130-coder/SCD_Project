"""Shared helpers for the fine-tuning pipeline."""

from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "libs/common"))
from ivcommon.spam import spam_reason  # noqa: E402  (the ONE spam filter, shared with ingestion)

SNAPSHOT = ROOT / "data/snapshot/cards.jsonl.gz"
DIMS = ["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"]


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def labelled_ideas(path: Path | None = None) -> set[str]:
    p = path or ROOT / "eval/labelled/ideas.yaml"
    if not p.exists():
        return set()
    return {norm(i["idea"]) for i in (yaml.safe_load(p.read_text()) or {}).get("ideas", [])}


def read_jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def write_jsonl(p: Path, rows: list[dict[str, Any]]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def to_chat(ex: dict[str, Any]) -> dict[str, Any]:
    """One training/test row: the exact prompt the running scorer sends (serving.py), answered with the label."""
    from serving import messages, score_request, shown_ids  # needs the services' dependencies, so not at import time

    label, req = ex["label"], score_request(ex)
    ids = [i for i in label.get("evidence_ids") or [] if i in shown_ids(req)]
    answer = {
        "score": label.get("score"),
        "confidence": label.get("confidence", 0.0),
        "evidence_ids": ids,
        "reason": label.get("reason", ""),
    }
    return {
        "messages": [*messages(req), {"role": "assistant", "content": json.dumps(answer)}],
        "idea_id": ex["idea_id"],
        "dimension": ex["dimension"],
    }


CHECKS = Path(__file__).parent / "labels/human_checks.jsonl"  # committed: ids + human labels only, no post text


def key(r: dict[str, Any]) -> str:
    return f"{r['idea_id']}|{r['dimension']}"


def with_checks(drafts: list[dict[str, Any]], checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Overlay human checks (kept in their own file, which the labelling run never writes) onto the drafts."""
    by_key = {c["key"]: c for c in checks}
    out = []
    for d in drafts:
        c = by_key.get(key(d))
        out.append(d | {"label": c["label"], "checked": True, "checked_by": c["checked_by"]} if c else d)
    return out


def filter_spam(cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Drop spam cards (ivcommon.spam). Returns (kept, {rule: n dropped})."""
    kept, dropped = [], {}
    for c in cards:
        rule = spam_reason(c)
        if rule:
            dropped[rule] = dropped.get(rule, 0) + 1
        else:
            kept.append(c)
    return kept, dropped


def spam_ids(snapshot: Path | None = None) -> dict[str, str] | None:
    """{card id: rule} for spam cards in the snapshot, or None when there is no snapshot to look them up in."""
    p = snapshot or SNAPSHOT
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        cards = [json.loads(line) for line in f if line.strip()]
    return {c["id"]: r for c in cards if (r := spam_reason(c))}


def idea_item(row: dict[str, Any]) -> dict[str, Any]:
    """Rebuild a scout-like item from a draft row (`idea` = "<card name>: <summary>"), so the shared filter can run
    on drafts made from an older snapshot whose spam cards are no longer in the current one. Ideas that start with
    "Show HN" / "Ask HN" are hackernews (never filtered); everything else was sampled from GitHub."""
    name, _, summary = str(row.get("idea", "")).partition(": ")
    src = "hackernews" if re.match(r"(show|ask|launch|tell) hn", name, re.I) else "github"
    return {"source": src, "title": name, "text": summary, "url": f"https://github.com/_/{name}"}


def spam_by_idea(rows: list[dict[str, Any]], snapshot_spam: dict[str, str] | None = None) -> dict[str, str]:
    """{idea_id: rule} for every spam idea among `rows`: known from the snapshot, or recognised from the idea text."""
    out: dict[str, str] = {}
    for r in rows:
        rule = (snapshot_spam or {}).get(r["idea_id"]) or spam_reason(idea_item(r))
        if rule:
            out[r["idea_id"]] = rule
    return out


def drop_spam_rows(
    rows: list[dict[str, Any]], spam: dict[str, str] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split draft rows into (kept, dropped) by whether their idea (card id) is spam. Hand-checked rows that are spam
    are dropped too, but the caller must report them: the human verdict is never edited, only left out of the data."""
    if not spam:
        return rows, []
    kept = [r for r in rows if r["idea_id"] not in spam]
    return kept, [r for r in rows if r["idea_id"] in spam]
