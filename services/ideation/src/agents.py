"""M8 agents. With an LLM configured (HOSTED_MODEL, or LLM_MODE=replay) they use the versioned prompts in
prompts/*.md; otherwise a transparent template fallback keeps the system usable (model="template")."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from ivcommon.llm import DATA_SYSTEM_LINE, LLMClient, data_block
from ivcommon.paths import repo_root

PROMPTS = Path(os.environ.get("PROMPTS_DIR", str(repo_root(__file__) / "prompts")))


def prompt(name: str) -> str:
    text = (PROMPTS / f"{name}@v1.md").read_text()
    return text.split("---", 2)[-1].strip()


def llm_enabled() -> bool:
    return bool(os.environ.get("HOSTED_MODEL")) or os.environ.get("LLM_MODE") == "replay"


async def ask_json(llm: LLMClient, name: str, payload: dict[str, Any]) -> Any:
    msgs = [
        {"role": "system", "content": f"{prompt(name)}\n{DATA_SYSTEM_LINE}"},
        {"role": "user", "content": data_block(json.dumps(payload, default=str))},
    ]
    r = await llm.chat(msgs)
    return json.loads(r.content)


def _sim(a: str, b: str) -> float:
    ta = set(re.findall(r"[a-z0-9]{3,}", a.lower()))
    tb = set(re.findall(r"[a-z0-9]{3,}", b.lower()))
    return len(ta & tb) / max(1, len(ta | tb))


def novelty_ok(idea: dict[str, Any], launched_names: list[str], threshold: float = 0.9) -> bool:
    """Reject renamed copies of existing products."""
    t = f"{idea['title']} {idea.get('one_liner', '')}"
    return all(_sim(t, n) <= threshold for n in launched_names)


def as_list(data: Any, key: str) -> list[dict[str, Any]]:
    """Models answer with {"key": [...]} or with the bare list; both are fine."""
    items = data.get(key) if isinstance(data, dict) else data
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


GENERIC = set(
    "the and for with that this from your you our their are can who app tool web website platform software service "
    "open source simple free based using use users help helps make build built create lets show launch".split()
)


def copies(idea: str, product: str) -> bool:
    """The idea repeats nearly all of what the product says about itself (like the M9 duplicate check)."""

    def words(t: str) -> set[str]:
        return {w for w in re.findall(r"[a-z0-9]{3,}", t.lower()) if w not in GENERIC}

    sents = re.split(r"(?<=[.!?])\s+", product)[1:5] or [product]
    pitches = [words(" ".join(sents[: i + 1])) for i in range(len(sents))]
    return any(len(p & words(idea)) / len(p) >= 0.85 for p in pitches if len(p) >= 5)


def rule_objections(about: str, evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Existing products among the evidence. A copy of one is fatal; a neighbour only lowers the score."""
    out = []
    for e in evidence:
        launch = re.match(r"\s*(show|launch) hn\b", e.get("name") or e["text"], re.I)
        if e["source"] not in ("producthunt", "yc", "github") and not launch:
            continue
        fatal = copies(about, e["text"])
        if fatal or e["source"] in ("producthunt", "yc"):
            quote = " ".join(e["text"].split())[:120].replace('"', "'")
            text = f'{"This already exists" if fatal else "An existing product covers this"}: "{quote}"'
            out.append({"dimension": "competition", "text": text, "evidence_ids": [e["id"]], "fatal": fatal})
    return sorted(out, key=lambda o: not o["fatal"])[:3]


def template_ideas(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Without a language model an idea is a need someone stated, worded as a product (M7 parses `need`, `title` and
    `customer`). Gaps that state none are skipped. In a debate round only the revised ideas are returned."""
    if payload.get("revise"):
        return [
            {
                **{k: v for k, v in r.items() if k != "objections"},
                "one_liner": r.get("one_liner", "") + " (narrowed to a single first customer segment)",
            }
            for r in payload["revise"]
        ]
    gaps = [g for g in payload.get("gaps") or [] if g.get("need")]
    return [
        {
            "title": g["title"],
            "one_liner": f"{g['title']}, for {g['customer']}",
            "problem": g["description"],
            "customer": g["customer"],
            "niche_id": g.get("niche_id"),
            "gap_evidence_ids": g["evidence_ids"][:2],
            "id": f"t{payload.get('round', 1)}_{i}",
        }
        for i, g in enumerate(gaps[: payload.get("count", 8)])
    ]


def extract_fields_rule(text: str) -> dict[str, Any]:
    low = text.lower()
    platform = (
        "mobile"
        if re.search(r"\b(mobile|android|ios)\b", low)
        else "web"
        if re.search(r"\b(web|website|browser)\b", low)
        else None
    )
    customer = re.search(r"\bfor ([a-z][a-z \-]{3,40})", low)
    scope = re.search(r"\b(mvp|one feature|single feature|small|full platform|end-to-end)\b", low)
    feats = re.search(r"\b(features?|lets? (users|you)) ([^.]{5,80})", low)
    return {
        "customer": customer.group(1).strip() if customer else None,
        "platform": platform,
        "scope": scope.group(1) if scope else None,
        "core_features": feats.group(3).strip() if feats else None,
    }


def suggest_change_rule(p: dict[str, Any]) -> str:
    hints = {
        "demand_pain": "Target the group with the most documented complaints and validate with 5 of them first",
        "competition": "Narrow to one underserved segment the funded competitors ignore",
        "differentiation": "Build around the unaddressed complaint that existing products miss",
        "feasibility": "Cut the first version to one core feature on web only",
        "risk": "Remove the feature that touches sensitive data or a single platform's API",
        "learning": "Add one component that teaches a skill you want (e.g. a small ML model)",
    }
    change = p.get("change", "")
    parts = []
    if change.startswith("add "):
        parts.append("Plan more hours per week")
    elif change.startswith("reduce scope"):
        parts.append("Cut features from the first version")
    dims = re.findall(r"raise (\w+)", change) or ([p["dimension"]] if p.get("dimension") and not parts else [])
    parts += [hints[d] for d in dims if d in hints]
    return "; ".join(parts) or "Narrow the scope of the first version"
