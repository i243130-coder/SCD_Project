"""The prompt of the running system, for training and comparison. Nothing is copied: the request comes from M9's scorers
(`services/validators`) and the messages from M10 (`services/scorer`), so training and serving cannot drift apart."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from types import ModuleType
from typing import Any

from common import ROOT

from ivcommon.schemas.core import DimensionScore, EvidenceItem, ScoreRequest, StudentProfile

SCORER_OF = {
    "demand_pain": "demand",
    "competition": "competition",
    "differentiation": "competition",
    "feasibility": "feasibility",
    "learning": "feasibility",
    "risk": "risk",
}
# The drafts and human checks were made without a student profile. Feasibility and learning features need one, so rows
# without their own `profile` use this fixed one (HANDOFF.md, "Before training").
REFERENCE_PROFILE = {
    "user_id": "reference",
    "skills": ["python", "javascript", "html"],
    "hours_per_week": 10,
    "weeks_available": 12,
    "team_size": 2,
    "compute": "laptop",
    "goal": "portfolio",
    "interests": ["web"],
}


def service(name: str, module: str) -> ModuleType:
    """Import services/<name>/src/<module>.py. Every service calls its package `src`, hence the alias."""
    alias = f"_{name}_src"
    if alias not in sys.modules:
        src = ROOT / "services" / name / "src"
        spec = importlib.util.spec_from_file_location(alias, src / "__init__.py", submodule_search_locations=[str(src)])
        assert spec and spec.loader
        pkg = importlib.util.module_from_spec(spec)
        sys.modules[alias] = pkg
        spec.loader.exec_module(pkg)
    return importlib.import_module(f"{alias}.{module}")


def evidence_items(row: dict[str, Any]) -> list[EvidenceItem]:
    defaults = {"source": "hackernews", "url": "", "retrieved_at": "2026-12-06T00:00:00Z"}
    return [
        EvidenceItem.model_validate(defaults | {"card_id": e["evidence_id"].split("#")[0]} | e) for e in row["evidence"]
    ]


def score_request(row: dict[str, Any]) -> ScoreRequest:
    """The request M9 would send to M10 for this row: evidence in M9's order plus the computed features."""
    dim, ev = row["dimension"], evidence_items(row)
    seen: list[ScoreRequest] = []

    async def capture(req: ScoreRequest) -> DimensionScore:
        seen.append(req)
        return DimensionScore(
            dimension=req.dimension, confidence=0, evidence_ids=[], reason="", rubric_version=req.rubric, model="none"
        )

    if ev:
        profile = StudentProfile.model_validate(row.get("profile") or REFERENCE_PROFILE)
        run = service("validators", "main").SCORERS[SCORER_OF[dim]]
        asyncio.run(run(capture, row["idea"], ev, profile, {}))
    for req in seen:
        if req.dimension == dim:
            return req
    # M9 abstains by itself when there is no evidence, so such a row has no features
    return ScoreRequest(rubric=f"{dim}@v1", dimension=dim, idea={"text": row["idea"]}, evidence=ev, features={})


def rubric_text(req: ScoreRequest) -> str:
    return str(service("scorer", "main").rubric_text(req.rubric))


def messages(req: ScoreRequest) -> list[dict[str, str]]:
    return list(service("scorer", "backends").build_messages(req, rubric_text(req)))


def shown_ids(req: ScoreRequest) -> set[str]:
    """Evidence ids the model really sees (M10 caps the list)."""
    return {e.evidence_id for e in req.evidence[: service("scorer", "backends").MAX_EVIDENCE]}
