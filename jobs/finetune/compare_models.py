"""Base vs fine-tuned vs hosted on the HAND-CHECKED test examples -> eval/results/finetune_comparison.json + markdown.

Each model gets exactly the prompt the running scorer would send (same code, real quotes and features). The raw reply is
judged, before the scorer's retry, id filter and fallback can hide a mistake. A provider or network error is counted as
an error, not as the model's answer.

    set -a; . ./.env; set +a      # LLM_* for the hosted model
    python jobs/finetune/compare_models.py --base qwen2.5-1.5b-instruct-q4_k_m.gguf --fine-tuned out/scorer-q4_k_m.gguf
(human runs; needs llama-cpp-python)"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

from common import ROOT, read_jsonl
from serving import rubric_text, service, shown_ids

from ivcommon.schemas.core import ScoreRequest


def check_reply(raw: str, shown: set[str]) -> dict[str, Any]:
    """Judge one raw reply. `pred` is None for an abstention, as in the scorer: no score, or no real evidence id."""
    bad = {"valid": False, "pred": None, "ids_real": None}
    try:
        d = json.loads(raw)
    except ValueError:
        return bad
    if not isinstance(d, dict) or "score" not in d:
        return bad
    score, conf, ids = d["score"], d.get("confidence"), d.get("evidence_ids")

    def number(x: Any, hi: float) -> bool:
        return isinstance(x, int | float) and not isinstance(x, bool) and 0 <= x <= hi

    if not (score is None or number(score, 5)) or not number(conf, 1) or not isinstance(d.get("reason"), str):
        return bad
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return bad
    real = [i for i in ids if i in shown]
    return {
        "valid": True,
        "pred": float(score) if score is not None and real else None,
        "ids_real": len(real) == len(ids) if ids else None,
    }


def _share(xs: list[bool]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def metrics(preds: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [p for p in preds if not p.get("error")]
    valid = [p for p in ok if p["valid"]]
    both = [abs(p["pred"] - p["human"]) for p in valid if p["pred"] is not None and p["human"] is not None]
    lat = sorted(p["latency_ms"] for p in ok)
    return {
        "n": len(preds),
        "errors": len(preds) - len(ok),
        "n_both_scored": len(both),
        "mae": round(statistics.mean(both), 3) if both else None,
        "within_1": _share([d <= 1 for d in both]),
        "abstain_agreement": _share([(p["pred"] is None) == (p["human"] is None) for p in valid]),
        "valid_json": _share([p["valid"] for p in ok]),
        "real_evidence_ids": _share([p["ids_real"] for p in valid if p["ids_real"] is not None]),
        "latency_p50_ms": lat[len(lat) // 2] if lat else None,
        "latency_p95_ms": lat[int(0.95 * (len(lat) - 1))] if lat else None,
        "cost_per_score_usd": round(statistics.mean(p["cost"] for p in ok), 6) if ok else None,
    }


async def run(backend: Any, examples: list[dict[str, Any]], pause_s: float = 0.0) -> list[dict[str, Any]]:
    out = []
    for ex in examples:
        req = ScoreRequest.model_validate(ex["request"])
        row: dict[str, Any] = {"example": f"{ex['idea_id']}|{ex['dimension']}", "human": ex["human_score"]}
        for attempt in range(3):
            t0 = time.perf_counter()
            try:
                raw, used = await backend.generate(req, rubric_text(req))
            except Exception as e:
                row["error"] = repr(e)[:200]
                await asyncio.sleep(pause_s * 2**attempt)
                continue
            row.pop("error", None)
            row |= check_reply(raw, shown_ids(req))
            row |= {"latency_ms": int((time.perf_counter() - t0) * 1000), "cost": used.get("cost_usd", 0.0)}
            break
        out.append(row)
        await asyncio.sleep(pause_s)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="GGUF of the untrained base model, same quantisation")
    ap.add_argument("--fine-tuned", required=True)
    ap.add_argument("--pause", type=float, default=9.0, help="seconds between hosted calls (free-tier limit)")
    a = ap.parse_args()
    test = [e for e in read_jsonl(Path(__file__).parent / "data/test.jsonl") if e.get("checked")]
    if not test or "request" not in test[0]:
        print("data/test.jsonl has no hand-checked rows in the current format: run split.py again")
        return 1
    if not os.environ.get("HOSTED_MODEL"):
        print("HOSTED_MODEL is not set: load .env first")
        return 1
    b = service("scorer", "backends")
    res: dict[str, Any] = {}
    rows: dict[str, Any] = {}
    for name, make, pause in (
        ("base", lambda: b.GGUFBackend(a.base, "base"), 0.0),
        ("fine_tuned", lambda: b.GGUFBackend(a.fine_tuned, "fine-tuned"), 0.0),
        ("hosted", b.HostedBackend, a.pause),
    ):
        rows[name] = asyncio.run(run(make(), test, pause))
        res[name] = metrics(rows[name])
    res["cost_note"] = "hosted cost = measured tokens x the list price in ivcommon/llm.py; local models count as 0"
    res["did_not_help_example"] = "TODO(human): pick one example where fine-tuning did not help and explain why"
    res["rows"] = rows
    out = ROOT / "eval/results/finetune_comparison.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2))
    print("| Model | MAE (n) | Within 1 | Abstain agreement | Valid JSON | Real ids | p50/p95 ms | $/score | Errors |")
    print("|---|---|---|---|---|---|---|---|---|")
    for k in ("base", "fine_tuned", "hosted"):
        m = res[k]
        print(
            f"| {k} | {m['mae']} ({m['n_both_scored']}) | {m['within_1']} | {m['abstain_agreement']} | "
            f"{m['valid_json']} | {m['real_evidence_ids']} | {m['latency_p50_ms']}/{m['latency_p95_ms']} | "
            f"{m['cost_per_score_usd']} | {m['errors']} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
