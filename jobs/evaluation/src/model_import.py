"""Model-import Job: fetch the GGUF through M5 (GET /model), check its sha256, then put it in place for the scorer."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path


def main() -> int:
    want = os.environ.get("MODEL_SHA256", "").lower()
    if len(want) != 64:
        print("MODEL_SHA256 is not set (k8s/generate.py, MODEL)")
        return 2
    dest = Path(os.environ.get("MODEL_DEST", "/models/scorer.gguf"))
    part = dest.with_suffix(".part")
    req = urllib.request.Request(
        os.environ.get("TOOLS_URL", "http://tools:8000") + "/model",
        headers={"X-Internal-Token": os.environ.get("INTERNAL_TOKEN", "")},
    )
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as r, part.open("wb") as f:
        while chunk := r.read(1 << 20):
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != want:
        part.unlink()
        print(f"sha256 mismatch: got {h.hexdigest()}, expected {want}; nothing installed")
        return 1
    part.replace(dest)
    print(f"installed {dest} ({dest.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
