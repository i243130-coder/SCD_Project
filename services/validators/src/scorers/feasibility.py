from __future__ import annotations

import asyncio

from ivcommon.schemas.core import DimensionScore, EvidenceItem, StudentProfile

from .. import features as F
from .base import ScoreFn, score_dim


async def run(
    score_fn: ScoreFn, idea: str, ev: list[EvidenceItem], p: StudentProfile | None, ctx: dict
) -> list[DimensionScore]:
    assert p is not None, "feasibility needs the student profile"
    limit = (ctx.get("option_apply") or {}).get("effort_hours")
    feats = F.feasibility(idea, p, limit)
    heur = feats["effort_hours"]
    feas, learn = await asyncio.gather(
        score_dim(score_fn, "feasibility", idea, ev, feats),
        score_dim(score_fn, "learning", idea, ev, F.learning(idea, p)),
    )
    model_est = feas.extra.get("effort_hours")
    # the model may raise the estimate freely (it knows big systems) but not go below half the heuristic
    effort = heur if model_est is None else max(0.5 * heur, float(model_est))
    feas = feas.model_copy(update={"extra": {**feas.extra, "effort_hours": effort, "effort_heuristic": heur}})
    return [feas, learn]
