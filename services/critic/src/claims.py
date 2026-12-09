"""Claim check against evidence (R-M12). Conservative: similarity AND entailment must both agree.

similarity: a lexical cosine (bag of words, stop words removed) between the claim and the evidence quotes.
            The KB embedding similarity can replace it via `similarity_fn`; the threshold is configurable.
entailment: an LLM check with strict JSON output ({"supported": bool, "why": str}) using prompt
            critic_entailment@v1, evidence wrapped in DATA blocks.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable

from ivcommon.injection import detect
from ivcommon.llm import DATA_SYSTEM_LINE, LLMClient, data_block
from ivcommon.metrics import INJECTIONS
from ivcommon.schemas.core import Claim, ClaimCheck

STOP = set("a an the and or of to in on for with is are was were be it this that by as at from not no".split())
SIM_THRESHOLD = 0.15
MIN_WORD_SHARE = 0.6  # only without an LLM
PROMPT_VERSION = "critic_entailment@v1"

# words our own reasons and objections put around a quote; everything else outside the quote is a claim of its own
FRAME = set(
    "people users customers say said says complain wrote post evidence closest source existing product products "
    "already covers cover does do same similar duplicate competitor offers idea launched called rule based "
    "related cards platforms complaint complaints wording close found them funded similarity about work available "
    "hours skill match risk patterns text interest new share exists exist".split()
)
NEGATION = re.compile(r"\b(not|no|never|none|nobody|nothing|without|cannot|hardly|rarely)\b|n't\b", re.I)

EvidenceLookup = Callable[[list[str]], Awaitable[dict[str, str]]]  # ids -> quote (missing ids absent)


def _tokens(t: str) -> Counter[str]:
    return Counter(w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP and len(w) > 1)


def lexical_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    dot = sum(ta[w] * tb[w] for w in ta)
    return dot / (math.sqrt(sum(v * v for v in ta.values())) * math.sqrt(sum(v * v for v in tb.values())))


def build_entailment_messages(claim: str, quotes: dict[str, str]) -> list[dict[str, str]]:
    ev = "\n".join(f"[{i}] {q}" for i, q in quotes.items())
    return [
        {
            "role": "system",
            "content": f"You check whether evidence supports a claim. {DATA_SYSTEM_LINE} "
            'Reply with JSON only: {"supported": true|false, "why": "..."}',
        },
        {"role": "user", "content": f"CLAIM: {claim}\nEVIDENCE:\n{data_block(ev)}"},
    ]


async def entailment(llm: LLMClient, claim: str, quotes: dict[str, str]) -> tuple[bool, str]:
    resp = await llm.chat(build_entailment_messages(claim, quotes))
    try:
        data = json.loads(resp.content)
        return data["supported"] is True, str(data.get("why", ""))
    except (ValueError, KeyError, TypeError):
        return False, "entailment output invalid -> treated as unsupported"


def rule_support(claim: str, quotes: dict[str, str]) -> tuple[bool, str] | None:
    """Used when no LLM is configured. A claim that quotes its evidence is supported only if every quote is really in
    the cited text. Returns None when the claim quotes nothing."""
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()  # noqa: E731
    cited = [norm(q) for q in re.findall(r'"([^"]{8,})"', claim)]
    if not cited:
        return None
    texts = [norm(t) for t in quotes.values()]
    if not all(any(q in t for t in texts) for q in cited):
        return False, "quoted text is not in the cited evidence"
    outside = re.sub(r'"[^"]*"|\[[^\]]*\]', " ", claim)
    words = {w for w in _tokens(outside) if w not in FRAME and not re.fullmatch(r"[\d]+h?", w)}
    if re.search(r"[$€£]|\b(million|billion)\b", outside):
        return False, "the amount next to the quote is not in the cited evidence"
    have = set().union(*(set(_tokens(t)) for t in quotes.values()))
    if words and len(words & have) / len(words) < MIN_WORD_SHARE:
        return False, "the text around the quote is not in the cited evidence"
    return True, "quote found in the cited evidence"


def contradicts(claim: str, quotes: dict[str, str]) -> bool:
    """Simple polarity check: the closest sentence says "never" where the claim does not, or the other way round."""
    sentences = [s for q in quotes.values() for s in re.split(r"(?<=[.!?;])\s+|\n+", q) if s.strip()]
    best = max(sentences, key=lambda s: lexical_similarity(claim, s), default="")
    return bool(NEGATION.search(claim)) != bool(NEGATION.search(best))


def word_support(claim: str, quotes: dict[str, str]) -> tuple[bool, str]:
    """No LLM and no quote: most of the claim's words must appear in the cited evidence."""
    words = set(_tokens(claim))
    have = set().union(*(set(_tokens(q)) for q in quotes.values()))
    share = len(words & have) / max(1, len(words))
    if share >= MIN_WORD_SHARE and contradicts(claim, quotes):
        return False, "the cited evidence says the opposite (negation)"
    return share >= MIN_WORD_SHARE, f"{share:.0%} of the claim's words are in the cited evidence"


async def check_claim(
    claim: Claim,
    lookup: EvidenceLookup,
    llm: LLMClient | None,
    similarity_fn: Callable[[str, str], float] = lexical_similarity,
    threshold: float = SIM_THRESHOLD,
) -> ClaimCheck:
    if not claim.evidence_ids:
        return ClaimCheck(text=claim.text, supported=False, reason="no evidence ids")
    quotes = await lookup(claim.evidence_ids)
    unknown = [i for i in claim.evidence_ids if i not in quotes]
    if unknown:
        return ClaimCheck(text=claim.text, supported=False, reason=f"unknown evidence id: {', '.join(unknown)}")
    # second injection detector before evidence goes into a prompt
    for q in quotes.values():
        flags = detect(q)
        if flags:
            INJECTIONS.labels("critic").inc(len(flags))
    if llm is None and (by_quote := rule_support(claim.text, quotes)) is not None:
        return ClaimCheck(text=claim.text, supported=by_quote[0], reason=by_quote[1])
    sim = max(similarity_fn(claim.text, q) for q in quotes.values())
    if sim < threshold:
        return ClaimCheck(
            text=claim.text,
            supported=False,
            similarity=sim,
            reason=f"evidence not similar enough ({sim:.2f} < {threshold})",
        )
    ok, why = word_support(claim.text, quotes) if llm is None else await entailment(llm, claim.text, quotes)
    return ClaimCheck(
        text=claim.text, supported=ok, similarity=sim, reason=why or ("entailed by evidence" if ok else "not entailed")
    )
