"""Tune T_go / T_no / floor on harness results and print before/after confusion matrices (guide section 10).

    python eval/tune.py eval/results/2026-12-01.json

- Objective = agreement - 3 x (share of ideas the humans marked NO-GO that the system calls GO).
- Verdicts decided by a gate, an abstention or low confidence have no score: thresholds cannot change them, so they
  keep the system's verdict but still count in the matrices.
- 25 % of the ideas are held out of the search. Ties go to the values closest to the current ones (less over-fitting).
- Weights stay at the brief's presets: 18 more free numbers would over-fit about 40 labels.
"""

from __future__ import annotations

import itertools
import json
import random
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
LABELS = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]
Row = dict[str, Any]
Cfg = tuple[float, float, float]  # T_go, T_no, floor


def label(r: Row, cfg: Cfg) -> str:
    if r.get("score") is None:
        return str(r["system"])
    t_go, t_no, floor = cfg
    if round(r["score"], 9) >= t_go and round(r["min_floor_score"], 9) >= floor:
        return "GO"
    return "PIVOT" if round(r["score"], 9) >= t_no else "NO-GO"


def evaluate(rows: list[Row], cfg: Cfg) -> dict[str, Any]:
    m = {h: {s: 0 for s in LABELS} for h in LABELS}
    for r in rows:
        m[r["human"]][label(r, cfg)] += 1
    n = len(rows) or 1
    return {
        "n": len(rows),
        "agreement": round(sum(m[x][x] for x in LABELS) / n, 4),
        "false_go_on_human_no_go": m["NO-GO"]["GO"],
        "matrix": m,
    }


def objective(rows: list[Row], cfg: Cfg) -> float:
    e = evaluate(rows, cfg)
    return float(e["agreement"] - 3 * e["false_go_on_human_no_go"] / (len(rows) or 1))


def tune(rows: list[Row], current: Cfg) -> tuple[Cfg, list[Row], list[Row]]:
    rows = sorted(rows, key=lambda r: r["id"])
    random.Random(7).shuffle(rows)
    cut = max(1, len(rows) // 4)
    held, train = rows[:cut], rows[cut:]
    grid = [current, *itertools.product(range(60, 86), range(35, 66), (1.0, 1.5, 2.0, 2.5))]

    def key(c: Cfg) -> tuple[float, float]:
        distance = abs(c[0] - current[0]) + abs(c[1] - current[1]) + 10 * abs(c[2] - current[2])
        return round(objective(train, c), 9), -distance

    return max((c for c in grid if c[1] < c[0]), key=key), train, held


def main() -> None:
    rows = [r for r in json.loads(Path(sys.argv[1]).read_text())["rows"] if r["system"] in LABELS]
    if not any(r.get("score") is not None for r in rows):
        sys.exit("no scored rows: thresholds cannot change anything")
    t = yaml.safe_load((ROOT / "config/verdict.yaml").read_text())["thresholds"]
    current = (t["T_go"], t["T_no"], t["floor"])
    best, train, held = tune(rows, current)
    report = {
        name: {
            "thresholds": dict(zip(("T_go", "T_no", "floor"), cfg, strict=True)),
            "all": evaluate(rows, cfg),
            "train": evaluate(train, cfg),
            "held_out": evaluate(held, cfg),
        }
        for name, cfg in (("before", current), ("after", best))
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
