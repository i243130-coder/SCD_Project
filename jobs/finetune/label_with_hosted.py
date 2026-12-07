"""Draft labels with the hosted model using each rubric -> drafts.jsonl with "checked": false.
The hosted model's output is only a DRAFT; humans check >= 60 with review_tool.py.
    set -a; . ./.env; set +a; python jobs/finetune/label_with_hosted.py   (LLM_BASE_URL / LLM_API_KEY / HOSTED_MODEL)

Free-tier friendly: waits and retries on rate limits (HTTP 429, honouring retry-after), saves progress every few
rows and RESUMES (rows already drafted are kept, failed ones are retried), so a crash or the daily cap loses nothing.
Model output is checked like everywhere else: scores outside 0-5 become null, evidence ids not in the shown evidence
are dropped (and counted)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from common import ROOT, read_jsonl, write_jsonl

sys.path.insert(0, str(ROOT / "libs/common"))
from ivcommon.llm import DATA_SYSTEM_LINE, LLMClient, data_block  # noqa: E402

HERE = Path(__file__).parent
CANDIDATES = HERE / "data/raw/candidates.jsonl"
DRAFTS = HERE / "data/raw/drafts.jsonl"
MAX_RETRIES = 8
SAVE_EVERY = 1  # save after every row: a stopped run loses nothing
# Groq free tier: 8,000 tokens/minute and 1,000 requests/day; one call is ~900-1,400 tokens. Without pacing the
# client's instant retries on 429 burned ~5 requests per row (measured 2026-12-07), which would exhaust the daily
# request quota before 360 rows. One call every 9 s keeps almost every request inside the token budget.
MIN_INTERVAL_S = float(os.environ.get("LABEL_MIN_INTERVAL_S", "9"))
CALL_TIMEOUT_S = float(os.environ.get("LABEL_CALL_TIMEOUT_S", "60"))
# a rolling tokens-per-day cap frees a little every few minutes: short waits are fine, hours are not
MAX_WAIT_S = float(os.environ.get("LABEL_MAX_WAIT_S", "900"))


class QuotaExhausted(Exception):
    """The provider asked us to wait longer than MAX_WAIT_S (a daily quota): stop and resume later."""


class Pacer:
    """Leaves at least `interval` seconds between the starts of consecutive model calls."""

    def __init__(self, interval: float, sleep: Any = asyncio.sleep, clock: Any = time.monotonic) -> None:
        self.interval, self.sleep, self.clock = interval, sleep, clock
        self.last: float | None = None

    async def wait(self) -> None:
        if self.last is not None:
            gap = self.interval - (self.clock() - self.last)
            if gap > 0:
                await self.sleep(gap)
        self.last = self.clock()


def messages(r: dict[str, Any]) -> list[dict[str, str]]:
    rubric = (ROOT / f"rubrics/{r['dimension']}@v1.yaml").read_text()
    ev = "\n".join(f"[{e['evidence_id']}] {e['quote']}" for e in r["evidence"])
    return [
        {
            "role": "system",
            "content": f"Score with this rubric. {DATA_SYSTEM_LINE} Reply JSON only: "
            '{"score": 0-5|null, "confidence": 0-1, "evidence_ids": [], "reason": ""}\n' + rubric,
        },
        {"role": "user", "content": f"IDEA: {data_block(r['idea'])}\nEVIDENCE:\n{data_block(ev)}"},
    ]


def clean_label(raw: dict[str, Any], shown_ids: set[str]) -> dict[str, Any]:
    """Keep the model honest: score 0-5 or null, confidence 0-1, only evidence ids it was actually shown."""
    score = raw.get("score")
    score = float(score) if isinstance(score, int | float) and 0 <= score <= 5 else None
    conf = raw.get("confidence")
    conf = float(conf) if isinstance(conf, int | float) and 0 <= conf <= 1 else 0.0
    ids = [i for i in raw.get("evidence_ids") or [] if isinstance(i, str)]
    kept = [i for i in ids if i in shown_ids]
    return {
        "score": score,
        "confidence": conf,
        "evidence_ids": kept,
        "reason": str(raw.get("reason", ""))[:1000],
        "dropped_invented_ids": len(ids) - len(kept),
    }


def is_done(row: dict[str, Any]) -> bool:
    return bool(row.get("label")) and not str(row["label"].get("reason", "")).startswith("draft failed")


def _retry_after(e: Exception) -> float:
    resp = getattr(e, "response", None)
    try:
        return max(1.0, float(resp.headers.get("retry-after", 10))) if resp is not None else 10.0
    except (TypeError, ValueError):
        return 10.0


async def draft_one(
    llm: Any, r: dict[str, Any], sleep: Any = asyncio.sleep, pacer: Pacer | None = None
) -> dict[str, Any]:
    shown = {e["evidence_id"] for e in r["evidence"]}
    for attempt in range(MAX_RETRIES):
        try:
            if pacer is not None:
                await pacer.wait()
            # hard per-call timeout: a hung connection (e.g. after the laptop suspended) stalled a whole run for 7 h
            reply = await asyncio.wait_for(llm.chat(messages(r)), CALL_TIMEOUT_S)
            return clean_label(json.loads(reply.content), shown)
        except QuotaExhausted:
            raise
        except Exception as e:
            if getattr(e, "status_code", None) == 429 and attempt < MAX_RETRIES - 1:
                wait = _retry_after(e)
                msg = str(e)[:160]
                print(f"  429 (attempt {attempt + 1}): waiting {wait:.0f}s: {msg}", file=sys.stderr, flush=True)
                if wait > MAX_WAIT_S:  # e.g. a tokens-per-DAY limit: stop cleanly instead of sleeping for hours
                    raise QuotaExhausted(f"rate limit resets in {wait:.0f}s: {msg}") from e
                await sleep(wait)  # free-tier tokens-per-minute limit: wait, then retry the same row
                continue
            if getattr(e, "status_code", None) == 400 and "JSON" in str(e) and attempt < 2:
                continue  # the model produced invalid JSON in JSON mode (~1 in 4 on gpt-oss-20b): ask again
            if isinstance(e, json.JSONDecodeError | TimeoutError) and attempt < 2:
                continue
            return {"score": None, "confidence": 0, "evidence_ids": [], "reason": f"draft failed: {e!r}"[:500]}
    raise AssertionError("unreachable")


async def run(
    llm: Any, rows: list[dict[str, Any]], previous: list[dict[str, Any]], save: Any, pacer: Pacer | None = None
) -> list[dict[str, Any]]:
    done = {(p["idea_id"], p["dimension"]): p for p in previous if is_done(p)}
    out: list[dict[str, Any]] = []
    for n, r in enumerate(rows, 1):
        key = (r["idea_id"], r["dimension"])
        if key in done:
            out.append(done[key])
        else:
            label = await draft_one(llm, r, pacer=pacer)
            out.append({**r, "label": label, "draft_model": llm.model, "checked": False, "checked_by": None})
            status = "failed" if label["reason"].startswith("draft failed") else f"score={label['score']}"
            print(
                f"[{time.strftime('%H:%M:%S')}] {n}/{len(rows)} {r['dimension']} {status}", file=sys.stderr, flush=True
            )
        if n % SAVE_EVERY == 0:
            save(
                out
                + [
                    p
                    for p in previous
                    if (p["idea_id"], p["dimension"]) not in {(o["idea_id"], o["dimension"]) for o in out}
                ]
            )
    save(out)
    return out


async def main() -> None:
    llm = LLMClient()
    rows = read_jsonl(CANDIDATES)
    try:
        out = await run(llm, rows, read_jsonl(DRAFTS), lambda rs: write_jsonl(DRAFTS, rs), Pacer(MIN_INTERVAL_S))
    except QuotaExhausted as e:
        done = sum(is_done(r) for r in read_jsonl(DRAFTS))
        print(f"stopped: {e}\n{done}/{len(rows)} drafted and saved; re-run later to continue", file=sys.stderr)
        return
    failed = sum(not is_done(r) for r in out)
    invented = sum(r["label"].get("dropped_invented_ids", 0) for r in out)
    print(
        json.dumps(
            {
                "drafts": len(out),
                "failed": failed,
                "null_scores": sum(r["label"]["score"] is None for r in out),
                "dropped_invented_evidence_ids": invented,
                "model": llm.model,
            }
        )
    )
    print("re-run to retry failed rows" if failed else "now hand-check >= 60 with review_tool.py")


if __name__ == "__main__":
    asyncio.run(main())
