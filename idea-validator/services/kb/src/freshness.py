"""Freshness and coverage stats (GET /stats). The computation is shared with the M6i drift trigger."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ivcommon.kbtext import coverage_stats

from .index import Index


def stats(idx: Index, now: datetime | None = None) -> dict[str, Any]:
    return coverage_stats(list(idx.all_cards()), idx.n_chunks(), now)
