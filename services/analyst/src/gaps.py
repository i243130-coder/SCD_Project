"""Gaps = product needs people state in a niche that few launched products address."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from ivcommon.kbtext import card_chunks

_THING = (
    r"(?P<thing>(?:[\w-]+ ){0,4}?"
    r"(?:tool|app|software|service|library|extension|plugin|website|platform|program|system))s?"
)
_ASK = (
    r"(?:is there (?:an?|any|some)|(?:looking|searching) for (?:an?|some|any)|know (?:of )?(?:an?|any)"
    r"|i wish (?:there (?:was|were)|i had) (?:an?|some)|(?:i|we) need (?:an?|some))"
)
_WHO = (
    r"(?P<who>students|teachers|developers|professionals|parents|freelancers|users|teams|people|small businesses"
    r"|researchers)"
)
# A gap must be a need that software can meet, said as one: "is there a tool to ...", "no good way to ...",
# "students struggle to find ...". Being annoyed or tired is not enough.
NEEDS = [
    re.compile(rf"\b{_ASK} {_THING}(?: \([^)]*\))? (?P<link>to|that|for|which|where) (?P<need>[^?!.;]+)", re.I),
    re.compile(
        r"\b(?:no good|is there (?:a|any)(?: good| easy| simple| better)?) way (?P<link>to) (?P<need>[^?!.;]+)", re.I
    ),
    re.compile(
        rf"\b{_WHO}(?: \w+)? struggl(?:e|ing) (?P<link>to) (?P<need>(?:find|track|manage|organi[sz]e|share|compare"
        r"|schedule|remember|plan|keep track of)\b[^?!.;]+)",
        re.I,
    ),
]
# "I wish there was a fair chore rotation app": the need is in front of the noun
WISH = re.compile(
    r"\bi wish (?:there (?:was|were)|i had) an? (?P<need>(?:[\w-]+ ){2,5}(?:tool|app|service|website|extension))\b",
    re.I,
)
# pronouns point to an earlier sentence ("is there a tool to report them?"): the need is not in this one
VAGUE = set(
    "can could would will that the and for help use make with this any some get more better easier our "
    "them they their theirs its these those".split()
)
# not a product need: hiring, support cases, questions about one site, pointers to an earlier sentence
NOT_A_NEED = re.compile(
    r"\b(intern|engineer|my (claims?|comment|post)|(get )?in contact|get a human|solve this|do (this|that|it)"
    r"|make (this|it|use|that)|(this|that|these|those) (feature|case|thread)|achieve this|your|everything i want"
    r"|for (this|everyone)|my needs|somewhere if it|profit|with this|build trust|neither too)\b",
    re.I,
)


# The author of a launch post already built the answer, so "I was tired of X" in it is not an open request.
LAUNCH = re.compile(r"^\s*(show|launch) hn\b", re.I)


def product_need(sentence: str) -> dict[str, str] | None:
    """{title, need, customer} when the sentence asks for something software can do, else None."""
    s = re.sub(r"^\s*(ask|tell) hn:\s*", "", " ".join(sentence.split()), flags=re.I)
    for rx in NEEDS:
        m = rx.search(s)
        if not m:
            continue
        need = re.sub(r"\s*\([^)]*\)?", "", m["need"])
        need = re.split(r",? (?:but|because|since|afaik)\b| - ", need, flags=re.I)[0].strip(" ,:-\"'")
        if NOT_A_NEED.search(need) or len(set(re.findall(r"[a-z0-9]{3,}", need.lower())) - VAGUE) < 2:
            return None
        g = m.groupdict()
        thing, words = (g.get("thing") or "tool").strip(), need.split()
        short = " ".join(words[:14]) + (" ..." if len(words) > 14 else "")
        return {
            "title": f"{thing[0].upper()}{thing[1:]} {m['link'].lower()} {short}",
            "need": need,
            "customer": (g.get("who") or "people who ask for this").lower(),
        }
    if w := WISH.search(s):
        return {"title": w["need"][0].upper() + w["need"][1:], "need": w["need"], "customer": "people who ask for this"}
    return None


def _request(card: dict[str, Any]) -> str | None:
    """The sentence that states the need (not the post's greeting)."""
    for s in re.split(r"(?<=[.!?])\s+|\n+", f"{card.get('name', '')}\n{card.get('text', '')}"):
        if product_need(s):
            return " ".join(s.split())
    return None


def _evidence_id(card: dict[str, Any], sentence: str) -> str:
    for cid, text in card_chunks(card):
        if sentence[:80] in " ".join(text.split()):
            return cid
    return f"{card['id']}#c0"


def _toks(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 3}


def find_gaps(cards: list[dict[str, Any]], niche_id: str, max_cover: float = 0.35) -> list[dict[str, Any]]:
    asks = [c for c in cards if c["source"] in ("hackernews", "reddit") and not LAUNCH.search(c.get("name", ""))]
    said = {c["id"]: s for c in asks if (s := _request(c))}
    complaints = [c for c in cards if c["id"] in said]
    launched = [
        _toks(c.get("text", ""))
        for c in cards
        if c["source"] in ("producthunt", "yc", "github") and c["id"] not in said
    ]
    gaps = []
    for c in complaints:
        t = _toks(c.get("text", ""))
        cover = max((len(t & p) / max(1, len(t)) for p in launched), default=0.0)
        if cover <= max_cover:
            gid = "gap_" + hashlib.sha1(c["id"].encode()).hexdigest()[:8]
            gaps.append(
                {
                    "id": gid,
                    "niche_id": niche_id,
                    "description": said[c["id"]][:300],
                    **(product_need(said[c["id"]]) or {}),
                    "evidence_ids": [_evidence_id(c, said[c["id"]])],
                    "coverage": round(cover, 3),
                }
            )
    return gaps
