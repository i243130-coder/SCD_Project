"""Print cards by id so a human can check a query's relevant set.
python eval/retrieval/show_cards.py card_356ec3eb card_fed86918 [--snapshot data/snapshot/cards.jsonl.gz]"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str]) -> int:
    snap = ROOT / "data/snapshot/cards.jsonl.gz"
    if "--snapshot" in argv:
        i = argv.index("--snapshot")
        snap, argv = Path(argv[i + 1]), argv[:i] + argv[i + 2 :]
    with gzip.open(snap, "rt", encoding="utf-8") as f:
        cards = {c["id"]: c for c in map(json.loads, f)}
    for cid in argv:
        c = cards.get(cid)
        print(
            f"{cid}: NOT IN SNAPSHOT"
            if c is None
            else f"{cid} [{c['source']}] {c['name']}\n  {c['url']}\n  {c['text'][:300]}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
