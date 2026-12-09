"""YC companies from the unofficial yc-oss/api mirror of YC's public directory (no licence; see decision record
0007-yc-source.md, Status: Proposed). The URL is configured with YC_DATASET_URL and its host must be on M5's allow-list
(`yc-oss.github.io`). ycombinator.com's robots.txt disallows `/companies?*`, so we never fetch the directory itself."""

from __future__ import annotations

import os
from datetime import UTC, datetime

from .base import RawItem, Source


def _date(v: object) -> str | None:
    """yc-oss gives `launched_at` as a unix timestamp; other datasets may give an ISO string."""
    if isinstance(v, int | float) and v > 0:
        return datetime.fromtimestamp(v, UTC).date().isoformat()
    return str(v)[:10] if v else None


class YC(Source):
    name = "yc"
    connector = "yc"
    rate_per_s = 0.5

    async def fetch_since(
        self, cursor: str | None, query: str | None = None, max_pages: int = 1
    ) -> tuple[list[RawItem], str | None]:
        url = os.environ.get("YC_DATASET_URL", "https://yc-oss.github.io/api/companies/all.json")
        rows: list[dict] = []
        for u in [u.strip() for u in url.split(",") if u.strip()]:  # one or more dataset files (e.g. per-batch JSON)
            data = await self.fetch(u)
            rows += data if isinstance(data, list) else data.get("companies", []) if isinstance(data, dict) else []
        rows = list({str(c.get("id") or c.get("slug")): c for c in rows}.values())
        rows = [c for c in rows if c.get("name") and (c.get("one_liner") or c.get("long_description"))]
        cap = int(os.environ.get("YC_MAX_ITEMS", "0") or 0)
        if cap:  # keep the KB balanced across sources: most recently launched companies first
            rows = sorted(rows, key=lambda c: c.get("launched_at") or 0, reverse=True)[:cap]
        items = [
            RawItem(
                source=self.name,
                external_id=str(c.get("id") or c.get("slug")),
                url=c.get("website") or c.get("url", ""),
                title=c.get("name", ""),
                text=f"{c.get('one_liner', '')}. {c.get('long_description', '')}",
                published_at=_date(c.get("launched_at")),
                extra={
                    "batch": c.get("batch"),
                    "status": c.get("status"),
                    "industry": c.get("industry"),
                    "topics": c.get("tags") or [],
                },
            )
            for c in rows
            if c.get("name")
        ]
        return items, cursor
