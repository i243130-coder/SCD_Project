"""Spam filter for collected items and cards: ONE implementation, used by ingestion, build_dataset and split.

GitHub search by topic returns a lot of throw-away repos that are not products. Human review of the 2026-12 data
found three kinds; each is a narrow, auditable pattern (no model, no scoring):

1. `cracked_app`: re-hosted paid desktop apps, "Xmind Pro 2024 for Windows 10/11" (piracy / malware bait). The
   phrase "for Windows 10/11" alone is NOT enough: 3 of the first 97 matches were real projects (Nock, SmoothScroll,
   OpenNiri-Windows). The spam template always starts its description with the repo name ("Mcdsp Fb 6500 V7 for
   Windows 10/11. ..."), so the rule needs the phrase AND a description that starts with the repo name.
2. `setup_guide`: "<App> Setup Guide for Windows 11 and 10 in 2026" SEO repos. The "Windows 11 and 10" phrase alone is
   NOT enough (a real project can say "alternative for Windows 11 and 10"); it must come with an install/setup/guide
   word in the title, text or repo name.
3. `virtual_card_ad`: payment-card advertising (CoreGold style): Chinese 虚拟卡 / 防关联, or English "VCC" / "virtual
   card" together with an ad context word (USDT, top-up, AVS, anti-association, ...).

Only GitHub items are checked: the three patterns were measured on GitHub only. Hacker News and YC items are never
dropped here (a Show HN about a virtual-card API is a real product).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

SOURCE_ALIASES = {"hn": "hackernews", "hackernews": "hackernews", "github": "github", "yc": "yc"}

_WIN = r"windows\s*(?:10\s*(?:/|and|&)\s*11|11\s*(?:/|and|&)\s*10)"
CRACKED_APP = re.compile(r"\bfor Windows 10/11\b", re.I)
SETUP_GUIDE = re.compile(rf"\b{_WIN}\b", re.I)
SETUP_WORD = re.compile(r"\b(?:set-?up|install(?:ation|er)?|guide|configuration|tutorial|download|activat\w*)\b", re.I)
VCARD_CN = re.compile(r"虚拟(?:信用|借记)?卡|防关联")
VCARD_EN = re.compile(r"\bVCC\b|\bvirtual (?:credit |debit |payment |prepaid )?cards?\b", re.I)
VCARD_AD_CONTEXT = re.compile(
    r"\busdt\b|\btrc-?20\b|\btop-?ups?\b|\bavs\b|anti-?(?:association|linking|detect\w*)|multi-?account|coregold",
    re.I,
)


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t.lower())


def _echoes_repo_name(item: dict[str, Any]) -> bool:
    """True when the description starts with the repo name (spam template). Cards store "<name>. <text>"; that prefix
    is removed first so a real project is not matched just because its card text starts with its own name."""
    slug = _norm(urlparse(str(item.get("url") or "")).path.rstrip("/").rsplit("/", 1)[-1])
    text = str(item.get("text") or "")
    name = str(item.get("title") or item.get("name") or "")
    if name and text.startswith(f"{name}. "):
        text = text[len(name) + 2 :]
    return len(slug) >= 3 and _norm(text).startswith(slug)


def _source(item: dict[str, Any]) -> str:
    return SOURCE_ALIASES.get(str(item.get("source")), "")


def _haystack(item: dict[str, Any]) -> str:
    """Title (raw items) or name (cards), text, and the repo path: the slug often holds the giveaway ("...-Setup-Guide")."""
    path = urlparse(str(item.get("url") or "")).path.replace("-", " ").replace("_", " ")
    return f"{item.get('title') or item.get('name') or ''}\n{item.get('text') or ''}\n{path}"


def spam_reason(item: dict[str, Any]) -> str | None:
    """Name of the rule that matches, or None. Works on raw scout items and on stored cards."""
    if _source(item) != "github":
        return None
    h = _haystack(item)
    if CRACKED_APP.search(h) and _echoes_repo_name(item):
        return "cracked_app"
    if SETUP_GUIDE.search(h) and SETUP_WORD.search(h):
        return "setup_guide"
    if VCARD_CN.search(h) or (VCARD_EN.search(h) and VCARD_AD_CONTEXT.search(h)):
        return "virtual_card_ad"
    return None


def is_spam(item: dict[str, Any]) -> bool:
    return spam_reason(item) is not None
