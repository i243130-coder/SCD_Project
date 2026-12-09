"""robots.txt check with a 24 h cache per domain.

Rules are matched as RFC 9309 says: `*` is any run of characters, `$` ends the path, the longest matching rule wins
and a tie goes to Allow. (urllib.robotparser reads `Allow: /*.json$` literally, so it refused pages a site allows,
such as every item of the Hacker News API.)"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

TTL_S = 24 * 3600
Fetcher = Callable[[str], Awaitable[tuple[int, str]]]


def _pattern(path: str) -> re.Pattern[str]:
    end = path.endswith("$")
    body = re.escape(path[:-1] if end else path).replace(r"\*", ".*")
    return re.compile(body + ("$" if end else ""))


class Rules:
    """The rules of robots.txt that apply to one user agent (its own groups, else the `*` groups)."""

    def __init__(self, text: str, user_agent: str, everything: bool | None = None) -> None:
        self.everything = everything  # True: all allowed, False: nothing allowed, None: use the rules
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if in_rules:  # a user-agent line after rules starts a new group
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(value.lower())
            elif key in ("allow", "disallow") and agents:
                in_rules = True
                if value:  # an empty Disallow allows everything
                    rules.append((key == "allow", value))
        if agents:
            groups.append((agents, rules))
        token = user_agent.split("/")[0].lower()
        mine = [r for a, r in groups if any(x != "*" and x in token for x in a)]
        chosen = mine or [r for a, r in groups if "*" in a]
        self.rules = [(allow, len(p), _pattern(p)) for group in chosen for allow, p in group]

    def allowed(self, url: str) -> bool:
        if self.everything is not None:
            return self.everything
        p = urlparse(url)
        path = (p.path or "/") + (f"?{p.query}" if p.query else "")
        if path == "/robots.txt":
            return True
        best: tuple[int, bool] | None = None
        for allow, length, rx in self.rules:
            if rx.match(path) and (best is None or (length, allow) > best):
                best = (length, allow)
        return True if best is None else best[1]


class RobotsCache:
    def __init__(self, fetcher: Fetcher, user_agent: str, ttl_s: int = TTL_S) -> None:
        self.fetcher = fetcher
        self.ua = user_agent
        self.ttl = ttl_s
        self._cache: dict[str, tuple[float, Rules]] = {}

    async def allowed(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        hit = self._cache.get(base)
        if hit is None or time.monotonic() - hit[0] > self.ttl:
            try:
                status, text = await self.fetcher(base + "/robots.txt")
            except Exception:
                status, text = 599, ""
            if status in (401, 403):
                rules = Rules("", self.ua, everything=False)
            elif status >= 400:
                rules = Rules("", self.ua, everything=True)  # no robots.txt -> allowed (standard behaviour)
            else:
                rules = Rules(text, self.ua)
            self._cache[base] = (time.monotonic(), rules)
            hit = self._cache[base]
        return hit[1].allowed(url)
