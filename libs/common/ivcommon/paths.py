from __future__ import annotations

from pathlib import Path


def repo_root(file: str, depth: int = 3) -> Path:
    """The repo root for a file in services/<name>/src (`depth` is 4 for a file in a folder below src).
    In an image the file is /app/src/x.py, which has no such parent: return "/" instead of raising (the image gets the
    real location from a mounted file or an environment variable)."""
    parents = Path(file).resolve().parents
    return parents[min(depth, len(parents) - 1)]
