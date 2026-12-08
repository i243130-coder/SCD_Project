"""Human check of drafted labels: python jobs/finetune/review_tool.py --member "Name"  -> http://127.0.0.1:8765
Checks are written to labels/human_checks.jsonl (committed) (keyed by idea|dimension), NOT into drafts.jsonl, so reviewing is safe
while label_with_hosted.py is still running and rewriting the drafts. Failed drafts are not shown."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

import uvicorn
from common import CHECKS, ROOT, key, read_jsonl, with_checks, write_jsonl
from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, RedirectResponse

DRAFTS = Path(__file__).parent / "data/raw/drafts.jsonl"
app = FastAPI()
MEMBER = {"name": ""}


def _ready(r: dict) -> bool:
    lab = r.get("label") or {}
    return bool(lab) and not str(lab.get("reason", "")).startswith("draft failed")


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    rows = [r for r in with_checks(read_jsonl(DRAFTS), read_jsonl(CHECKS)) if _ready(r)]
    todo = [r for r in rows if not r.get("checked")]
    done = len(rows) - len(todo)
    if not todo:
        return f"<p>All {len(rows)} drafted labels reviewed. More appear as labelling continues: reload later.</p>"
    r = todo[0]
    rubric = html.escape((ROOT / f"rubrics/{r['dimension']}@v1.yaml").read_text())
    ev = "".join(
        f"<li><code>{html.escape(e['evidence_id'])}</code> {html.escape(e['quote'])}</li>" for e in r["evidence"]
    )
    lab = r["label"]
    return f"""<h2>{done} checked / {len(rows)} drafted (need >= 60) &mdash; reviewer: {html.escape(MEMBER["name"])}</h2>
<h3>{html.escape(r["dimension"])}: {html.escape(r["idea"])}</h3><ul>{ev or "<li>(no evidence: should abstain)</li>"}</ul>
<form method=post action=/save><input type=hidden name=k value="{html.escape(key(r))}">
score <input name=score value="{"" if lab.get("score") is None else lab["score"]}"> (empty = abstain)
confidence <input name=confidence value="{lab.get("confidence", 0)}"><br>
evidence ids <input size=80 name=ids value="{html.escape(",".join(lab.get("evidence_ids", [])))}"><br>
reason <textarea name=reason cols=100>{html.escape(lab.get("reason", ""))}</textarea><br><button>Accept</button></form>
<details><summary>rubric</summary><pre>{rubric}</pre></details>"""


@app.post("/save")
def save(
    k: str = Form(), score: str = Form(""), confidence: float = Form(0), ids: str = Form(""), reason: str = Form("")
):
    row = next((r for r in read_jsonl(DRAFTS) if key(r) == k), None)
    if row is None:
        return RedirectResponse("/", status_code=303)
    allowed = {e["evidence_id"] for e in row["evidence"]}
    check = {
        "key": k,
        "label": {
            "score": float(score) if score.strip() and 0 <= float(score) <= 5 else None,
            "confidence": min(max(confidence, 0.0), 1.0),
            "evidence_ids": [x.strip() for x in ids.split(",") if x.strip() in allowed],
            "reason": reason,
        },
        "checked_by": MEMBER["name"],
    }
    write_jsonl(CHECKS, [c for c in read_jsonl(CHECKS) if c["key"] != k] + [check])
    return RedirectResponse("/", status_code=303)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--member", required=True)
    MEMBER["name"] = ap.parse_args().member
    print(json.dumps({"drafts": str(DRAFTS), "checks": str(CHECKS)}))
    uvicorn.run(app, host="127.0.0.1", port=8765)
