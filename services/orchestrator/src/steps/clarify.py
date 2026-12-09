"""Value-of-information for clarifying questions (U5): ask only questions whose answer changes the verdict.

For each open question the idea's effort is estimated twice, with a small and with a large answer added to its text
(the same estimate the feasibility scorer makes later). The engine then decides both; a question is asked only if the
two verdicts differ. The other scores are neutral, because no evidence has been collected yet."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ivcommon.schemas.core import DIMENSIONS, StudentProfile

QUESTIONS = {
    "scope": "How big is the first version? (e.g. 'one core feature, web only' vs 'full platform')",
    "platform": "Web, mobile, or both?",
    "core_features": "What are the 2-3 core features of the first version?",
}
# a small and a large answer to each question
ANSWERS = {
    "scope": ("one core feature", "full platform"),
    "platform": ("web only", "web and mobile app"),
    "core_features": ("a single form", "login, payments, live chat and AI recommendations"),
}
PRIOR_SCORE = 3.4
PRIOR_CONF = 0.7


def prior_request(profile: StudentProfile, effort_hours: float) -> dict[str, Any]:
    scores = [
        {
            "dimension": d,
            "score": PRIOR_SCORE,
            "confidence": PRIOR_CONF,
            "evidence_ids": ["prior#c0"],
            "reason": "prior for value-of-information",
            "rubric_version": f"{d}@v1",
            "model": "rule",
            "extra": {"effort_hours": effort_hours} if d == "feasibility" else {},
        }
        for d in DIMENSIONS
    ]
    return {
        "scores": scores,
        "profile": profile.model_dump(),
        "n_sources": 5,
        "n_platforms": 2,
        "include_what_if": False,
    }


async def questions_that_matter(
    idea_text: str,
    fields: dict[str, Any],
    profile: StudentProfile,
    estimate: Callable[[str], Awaitable[float | None]],
    whatif: Callable[[dict[str, Any]], Awaitable[Any]],
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for name, (small_answer, large_answer) in ANSWERS.items():
        if fields.get(name):
            continue
        small = await estimate(f"{idea_text}\n{name}: {small_answer}")
        large = await estimate(f"{idea_text}\n{name}: {large_answer}")
        if small is None or large is None or small == large:
            continue
        a = await whatif(prior_request(profile, small))
        b = await whatif(prior_request(profile, large))
        if a.verdict != b.verdict:
            why = (
                f"it decides between about {small:g} and {large:g} hours of work; you have {profile.available_hours:g}"
            )
            out.append({"id": f"q_{name}", "field": name, "question": QUESTIONS[name], "why": why})
    return out
