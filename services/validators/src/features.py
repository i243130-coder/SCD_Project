"""Computed features (plain code) for the four scorers (§8 M9)."""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import UTC, date, datetime

from ivcommon.schemas.core import EvidenceItem, StudentProfile

from .risk_rules import risk_flags

COMPLAINT = re.compile(
    r"\b(is there a tool|i wish|frustrat\w*|annoy\w*|painful|struggl\w*|tired of|hate|"
    r"no good way|feature request|why can't|complain\w*)\b",
    re.I,
)
COMPONENTS = {  # effort heuristic: base 40h + per component
    "auth": (r"\b(login|account|auth|sign ?up)\b", 20),
    "ui": (r"\b(app|dashboard|web|page|ui|interface)\b", 40),
    "ml": (r"\b(ml|ai|model|predict\w*|recommend\w*|classif\w*|llm|fine-tun\w*)\b", 80),
    "scraping": (r"\b(scrap\w*|crawl\w*|aggregat\w*)\b", 30),
    "payments": (r"\b(payment|checkout|billing|subscription)\b", 30),
    "mobile": (r"\b(mobile|android|ios|phone app)\b", 60),
    "realtime": (r"\b(real-?time|chat|live|notification)\b", 25),
    "integrations": (r"\b(api|integrat\w*|whatsapp|slack|calendar|sms)\b", 25),
    "marketplace": (r"\b(marketplace|buyers and sellers|buy and sell|social network|ride[- ]?(sharing|hailing))\b", 80),
    "hardware": (r"\b(arduino|esp32|raspberry pi|microcontroller|wristband|wearable|pcb|drones?|hardware|iot)\b", 60),
    "video": (r"\b(video (call\w*|stream\w*|edit\w*)|livestream\w*)\b", 80),
}
BASE_HOURS = 40.0
MIN_SCOPE_SHARE = 0.4  # same value as whatif.min_scope_share in config/verdict.yaml
# How big the first version is, when the idea (or the answer to the scope question) says so. The factors are the ones
# the orchestrator's clarify step assumes: 80 h (one feature) and 400 h (full platform) around a typical 120 h.
SMALL_SCOPE = re.compile(r"\b((one|single|1) (core |main |small )?feature|mvp|prototype)\b", re.I)
LARGE_SCOPE = re.compile(r"\b(full platform|complete platform|all features|end-to-end platform)\b", re.I)
WEB_ONLY = re.compile(r"\bweb[- ]only\b|\bonly (on )?(the )?web\b|\bno mobile\b", re.I)
SKILL_HINTS = {
    "ml": ["python", "ml", "pytorch"],
    "ui": ["react", "javascript", "html"],
    "mobile": ["flutter", "kotlin", "swift"],
    "auth": ["backend"],
    "payments": ["backend"],
    "scraping": ["python"],
    "realtime": ["websockets", "backend"],
    "integrations": ["backend", "api"],
    "marketplace": ["backend"],
    "hardware": ["c", "c++", "arduino", "electronics"],
    "video": ["webrtc", "backend"],
}
# Systems far bigger than the sum of their screens: hours of a first usable version (orders of magnitude, not
# measurements). "One core feature" does not shrink them.
SYSTEMS = {
    "operating system": (
        r"\b(new|own|custom|complete|alternative)\b.{0,30}\boperating system\b(?! (course|exam|quiz|notes|class))"
        r"|\boperating system\b.{0,50}\b(replac\w*|from scratch)\b|\bkernel\b.{0,40}\bfrom scratch\b",
        3000,
    ),
    "self-driving": (r"\b(self-?driving|autonomous (car|vehicle|driving)s?)\b", 3000),
    "foundation model": (r"\b(foundation model|(llm|language model|gpt)\b.{0,30}\bfrom scratch)\b", 3000),
    "browser": (
        r"\bbrowser engine\b|\b(new|own|custom) (web )?browser\b(?! (extension|plugin|add-?on|game))",
        2000,
    ),
    "web search engine": (r"\b(web search engine|(replac\w*|alternative to|competitor to) google)\b", 2000),
    "financial exchange": (r"\b((crypto|stock) exchange|neobank|digital bank)\b", 1500),
    "game engine or online world": (r"\b(game engine|mmo(rpg)?|metaverse)\b", 1000),
    "language or database": (
        r"\b(new|own|custom) (programming language|compiler|database engine)\b"
        r"|\b(compiler|programming language|database( engine)?)\b.{0,30}\bfrom scratch\b",
        600,
    ),
    "robot": (r"\b(humanoid|robot arm|robotic arm)\b", 400),
}
TINY = re.compile(
    r"\b(static (web ?)?(page|site)|single[- ]page (site|website)|landing page|web ?page that (converts|calculates|shows)|converter|calculator|countdown)\b",
    re.I,
)
TINY_HOURS = 20.0
LAUNCHED = {"producthunt", "yc", "github"}
LAUNCH_POST = re.compile(r"^\s*(show|launch) hn\b", re.I)
# words that describe any software project, not what it is about
GENERIC = set(
    "the and for with that this from your you our their they them its are can who which into all any one new more than "
    "app apps tool tools web website site platform software service system open source self hosted simple easy free "
    "based using use uses user users help helps make makes build built building create creates let lets get show hn "
    "launch way not has have will what how when where without between also automatically first people company "
    "companies teams team online mobile dashboard product products like exactly same clone command line cli".split()
)
CLOSE_SIM = 0.25  # related products at or above this count as close
COPY_SHARE = 0.85  # the idea repeats nearly all of what a product says about itself
_NAME = r"(?P<name>(?!(?:A|An|The|My) )[A-Z][\w+-]*(?: [A-Z][\w+-]*)?)"
_COPY = r"(?i:exactly like|exactly the same as|the same as|identical to|clone of|copy of|replica of)"
COPY_OF = [re.compile(rf"\b{_COPY} {_NAME}"), re.compile(rf"{_NAME} (?:clone|copy)\b")]
TWIST = re.compile(r"\b(but|unlike|except|instead|however|only for|focused on|missing from)\b", re.I)


def toks(t: str) -> Counter[str]:
    return Counter(w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 2)


def stem(w: str) -> str:
    for end in ("ing", "ers", "er", "es", "ed", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)].rstrip("e")
    return w.rstrip("e")


def content(t: str) -> set[str]:
    """Stems of the words that say what a text is about."""
    t = re.sub(r"\bto[- ]?dos?\b(?=[ -]?(list|app|s\b))", "todo", t, flags=re.I)
    return {stem(w) for w in toks(t) if w not in GENERIC}


def pitches(quote: str) -> list[str]:
    """The name with the first sentence of a product text, with the first two, ...: the rest of the text is detail."""
    sents = re.split(r"(?<=[.!?])\s+", quote)
    return [" ".join(sents[: i + 1]) for i in range(min(1, len(sents) - 1), min(5, len(sents)))]


def closeness(idea: str, product: str) -> float:
    """Cosine of the topic words with the best-matching pitch. One shared word ("list", "system") is a coincidence."""
    a, best = content(idea), 0.0
    for b in map(content, pitches(product)):
        if len(a & b) >= 2:
            best = max(best, len(a & b) / math.sqrt(len(a) * len(b)))
    return best


def is_product(e: EvidenceItem) -> bool:
    return e.source in LAUNCHED or bool(LAUNCH_POST.search(e.quote))


def is_complaint(e: EvidenceItem) -> bool:
    """Someone has the problem. A product describing the problem it solves is competition, not demand."""
    return not is_product(e) and bool(COMPLAINT.search(e.quote))


def product_name(e: EvidenceItem) -> str:
    """The KB quotes a product as "Name. What it does" or "Show HN: Name - what it does"."""
    text = LAUNCH_POST.sub("", e.quote).lstrip(": ")
    return re.split(r"\.\s| [–—-] |, ", text, maxsplit=1)[0].strip()[:80]


def demand(ev: list[EvidenceItem], trend_slope: float = 0.0, today: date | None = None) -> dict[str, float]:
    today = today or datetime.now(UTC).date()
    dates = [e.published_at for e in ev if e.published_at]
    complaints = [e for e in ev if is_complaint(e)]
    return {
        "n_sources": float(len({e.card_id for e in ev})),
        "n_platforms": float(len({e.source for e in ev})),
        "complaint_count": float(len(complaints)),
        "complaint_sources": float(len({e.card_id for e in complaints})),
        "trend_growth": trend_slope,
        "recency_days": float((today - max(dates)).days) if dates else 9999.0,
    }


def find_duplicate(idea: str, products: list[EvidenceItem]) -> str | None:
    """The product this idea copies: the student says so, or the idea repeats the product's own description."""
    twist = bool(TWIST.search(idea))
    for rx in COPY_OF:
        if (said := rx.search(idea)) and not twist:
            return said["name"]
    words = content(idea)
    for e in products:
        texts = [content(x.removeprefix(product_name(e))) for x in pitches(e.quote)]
        share = max((len(d & words) / len(d) for d in texts if len(d) >= 5), default=0.0)
        # a short pitch counts when the idea says all of it and little else
        same = any(len(d) >= 3 and d <= words and len(words) <= 2 * len(d) for d in texts)
        name = product_name(e)
        named = len(name) > 2 and re.search(rf"\blike {re.escape(name)}(?!\w)", idea, re.I)
        if same or share >= COPY_SHARE or (named and not twist and share >= 0.5):
            return name
    return None


def competition(idea: str, ev: list[EvidenceItem], saturation: float = 0.0) -> tuple[dict[str, float], str | None]:
    products = {e.card_id: e for e in ev if is_product(e)}
    sims = {cid: closeness(idea, e.quote) for cid, e in products.items()}
    close = [products[cid] for cid, s in sims.items() if s >= CLOSE_SIM]
    best = max(sims.values(), default=0.0)
    duplicate = find_duplicate(idea, list(products.values()))
    if duplicate and not TWIST.search(idea):
        best = max(best, 0.9)
    return (
        {
            "n_direct_competitors": float(len(close)),
            "close_products": float(len(close)),
            "funded_competitors": float(sum(1 for e in close if e.source == "yc")),
            "niche_saturation": saturation,
            "max_similarity_to_existing": round(best, 4),
            "unaddressed_gap_count": float(sum(1 for e in ev if is_complaint(e))),
        },
        duplicate,
    )


def effort_hours(idea: str) -> tuple[float, list[str]]:
    comps = [c for c, (rx, _) in COMPONENTS.items() if re.search(rx, idea, re.I)]
    if WEB_ONLY.search(idea):
        comps = [c for c in comps if c != "mobile"]
    systems = [(k, h) for k, (rx, h) in SYSTEMS.items() if re.search(rx, idea, re.I)]
    if not systems and not set(comps) - {"ui"} and TINY.search(idea) and not LARGE_SCOPE.search(idea):
        return TINY_HOURS, comps
    factor = 400 / 120 if LARGE_SCOPE.search(idea) else 80 / 120 if SMALL_SCOPE.search(idea) else 1.0
    hours = (BASE_HOURS + sum(COMPONENTS[c][1] for c in comps)) * factor + sum(h for _, h in systems)
    return float(round(hours)), comps + [k for k, _ in systems]


def rank_evidence(dim: str, idea: str, ev: list[EvidenceItem]) -> list[EvidenceItem]:
    """The evidence that speaks about this dimension first: products for competition, people's complaints and
    discussions for demand; then by similarity to the idea. Scorers cite from the top."""

    def key(e: EvidenceItem) -> tuple[int, float]:
        kind = 0
        if dim in ("competition", "differentiation"):
            kind = int(is_product(e))
        elif dim == "demand_pain":
            kind = 2 * is_complaint(e) + (not is_product(e))
        return (-kind, -closeness(idea, e.quote))

    return sorted(ev, key=key)


def feasibility(idea: str, p: StudentProfile, effort_limit: float | None = None) -> dict[str, float]:
    """`effort_limit`: the student applied "reduce scope to N hours". Never below the base effort of any project, and a
    cut cannot remove more than 60 % of the work (the engine's `min_scope_share`)."""
    hours, comps = effort_hours(idea)
    if effort_limit is not None:
        hours = min(hours, max(BASE_HOURS, MIN_SCOPE_SHARE * hours, effort_limit))
    req = {s for c in comps for s in SKILL_HINTS.get(c, [])}
    have = {s.lower() for s in p.skills}
    if any(c in SYSTEMS for c in comps):
        overlap = 0.0  # needs specialist skills that no profile entry proves
    elif req:
        overlap = len(req & have) / len(req | have)
    else:
        overlap = 0.5 if have else 0.0  # nothing in the text says which skills are needed
    compute_need = (
        2.0 if "ml" in comps and re.search(r"\b(train|fine-tun\w*)\b", idea, re.I) else 1.0 if "ml" in comps else 0.0
    )
    compute_have = {"laptop": 0.0, "free_gpu": 1.5, "paid": 3.0}[p.compute]
    return {
        "available_hours": p.available_hours,
        "effort_hours": hours,
        "skill_overlap": round(overlap, 4),
        "compute_need": compute_need,
        "compute_gap": max(0.0, compute_need - compute_have),
        "n_components": float(len(comps)),
    }


def risk(idea: str) -> tuple[dict[str, float], list[str]]:
    flags = risk_flags(idea)
    return {"risk_flags": float(len(flags))}, flags


def learning(idea: str, p: StudentProfile) -> dict[str, float]:
    _, comps = effort_hours(idea)
    wanted = {i.lower() for i in p.interests} | ({"ml"} if p.goal == "portfolio" else set())
    words = set(toks(idea)) | set(comps)
    overlap = len(wanted & words) / len(wanted) if wanted else 0.3
    novelty = min(1.0, len({c for c in comps if c in ("ml", "realtime", "mobile")}) / 2)
    return {"interest_overlap": round(overlap, 4), "novelty": novelty}
