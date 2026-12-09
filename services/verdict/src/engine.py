"""M11 Verdict Engine — plain, deterministic Python. NO language model is involved here (rule 6).

Implements Section 9.3 exactly as pure functions:
  0. challenge adjustments  1. hard gates (evidence, feasibility, risk, duplicate)  1b. abstained dims
  2. weighted score  3. confidence  4. thresholds + floor  5. sensitivity (14 runs)  6. what-would-make-GO

Floats are kept at full precision. Comparisons use a value rounded to 9 decimals so that values that are
mathematically on a threshold (e.g. C = 0.5) are not pushed off it by binary floating-point noise.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from itertools import combinations, product
from typing import Any

from ivcommon.schemas.core import (
    DIMENSIONS,
    ChallengeAdjustment,
    DimensionScore,
    Flip,
    StudentProfile,
    Verdict,
    VerdictRequest,
    WhatIfOption,
    WhatIfRequest,
)

from .config import VerdictConfig, deep_merge, validate_weights

EPS_DECIMALS = 9


def _r(x: float) -> float:
    return round(x, EPS_DECIMALS)


def _fmt(x: float) -> str:
    return f"{x:g}" if abs(x - round(x)) > 1e-9 else str(int(round(x)))


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Inputs:
    """Everything the core decision needs, after challenge adjustments."""

    score: dict[str, float | None]
    conf: dict[str, float]
    goal: str
    hours_per_week: float
    weeks_available: int
    team_size: int
    n_sources: int
    n_platforms: int
    effort_hours: float | None
    blocker: str | None
    duplicate_of: str | None
    weights: dict[str, float]

    @property
    def available_hours(self) -> float:
        return self.hours_per_week * self.weeks_available * self.team_size

    def with_score(self, d: str, value: float) -> Inputs:
        s = dict(self.score)
        s[d] = value
        return replace(self, score=s)


@dataclass
class Core:
    label: str
    score: float | None
    confidence: float
    gates: dict[str, str]
    gate_details: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    weakest: str | None = None
    failed_gate: str | None = None


def build_inputs(
    scores: list[DimensionScore],
    profile: StudentProfile,
    n_sources: int,
    n_platforms: int,
    weights: dict[str, float],
    adjustments: list[ChallengeAdjustment],
    cfg: VerdictConfig,
) -> Inputs:
    by_dim = {s.dimension: s for s in scores}
    score: dict[str, float | None] = {}
    conf: dict[str, float] = {}
    for d in DIMENSIONS:
        s = by_dim.get(d)
        if s is None or s.abstained or s.score is None:
            score[d], conf[d] = None, 0.0 if s is None else s.confidence
        else:
            score[d], conf[d] = s.score, s.confidence
    score, conf = apply_challenge(score, conf, adjustments, cfg)

    def extra(dim: str, key: str) -> Any:
        s = by_dim.get(dim)  # type: ignore[call-overload]
        return None if s is None else s.extra.get(key)

    effort = extra("feasibility", "effort_hours")
    dup = extra("competition", "duplicate_of") or extra("differentiation", "duplicate_of")
    return Inputs(
        score=score,
        conf=conf,
        goal=profile.goal,
        hours_per_week=profile.hours_per_week,
        weeks_available=profile.weeks_available,
        team_size=profile.team_size,
        n_sources=n_sources,
        n_platforms=n_platforms,
        effort_hours=None if effort is None else float(effort),
        blocker=extra("risk", "blocker"),
        duplicate_of=dup,
        weights=dict(weights),
    )


# --------------------------------------------------------------------------- step 0


def apply_challenge(
    score: dict[str, float | None], conf: dict[str, float], adjustments: list[ChallengeAdjustment], cfg: VerdictConfig
) -> tuple[dict[str, float | None], dict[str, float]]:
    score, conf = dict(score), dict(conf)
    c = cfg.challenge
    for adj in adjustments:
        k = adj.accepted_objections
        if k <= 0:
            continue
        d = adj.dimension
        cur = score.get(d)
        if cur is not None:
            score[d] = max(0.0, cur - min(c.max_penalty, c.score_penalty_per_objection * k))
        conf[d] = max(0.0, conf.get(d, 0.0) - c.confidence_penalty_per_objection * k)
    return score, conf


# --------------------------------------------------------------------------- steps 1-4


def weighted_score(score: dict[str, float | None], weights: dict[str, float]) -> float:
    return sum(weights[d] * float(score[d] or 0.0) for d in DIMENSIONS) / 5


def overall_confidence(conf: dict[str, float], n_sources: int, cfg: VerdictConfig) -> float:
    c = cfg.confidence
    mean = sum(conf[d] for d in DIMENSIONS) / len(DIMENSIONS)
    return c.w_mean_dim * mean + c.w_sources * min(1.0, n_sources / c.sources_saturation)


def threshold_label(S: float, floor_breach: list[str], cfg: VerdictConfig) -> str:
    t = cfg.thresholds
    if _r(S) >= t["T_go"] and not floor_breach:
        return "GO"
    if _r(S) >= t["T_no"]:
        return "PIVOT"
    return "NO-GO"


def weakest_dimension(inp: Inputs, cfg: VerdictConfig) -> str | None:
    cands = [d for d in cfg.floor_dimensions if inp.score[d] is not None]
    if not cands:
        return None
    # lowest score; tie-break: higher weight first, then lower confidence, then declaration order
    return min(cands, key=lambda d: (inp.score[d], -inp.weights[d], inp.conf[d], DIMENSIONS.index(d)))  # type: ignore[arg-type,index]


def core_decide(inp: Inputs, cfg: VerdictConfig) -> Core:
    gates = {"evidence": "not_run", "feasibility": "not_run", "risk": "not_run", "duplicate": "not_run"}
    conf_all = overall_confidence(inp.conf, inp.n_sources, cfg)
    eg = cfg.evidence_gate

    # 1. hard gates, in order; the first failure decides
    if inp.n_sources < eg.min_sources or inp.n_platforms < eg.min_platforms:
        gates["evidence"] = "fail"
        msg = (
            f"need >={eg.min_sources} independent sources on >={eg.min_platforms} platforms, "
            f"have {inp.n_sources} on {inp.n_platforms}"
        )
        return Core("INSUFFICIENT_EVIDENCE", None, conf_all, gates, {"evidence": msg}, [msg], failed_gate="evidence")
    gates["evidence"] = "pass"

    available = inp.available_hours
    if inp.effort_hours is not None and _r(inp.effort_hours) > _r(available):
        gates["feasibility"] = "fail"
        gap = inp.effort_hours - available
        msg = f"needs {_fmt(inp.effort_hours)}h, has {_fmt(available)}h (gap {_fmt(gap)}h)"
        return Core("NO-GO", None, conf_all, gates, {"feasibility": msg}, failed_gate="feasibility")
    gates["feasibility"] = "pass"

    if inp.blocker is not None:
        gates["risk"] = "fail"
        return Core("NO-GO", None, conf_all, gates, {"risk": f"blocker: {inp.blocker}"}, failed_gate="risk")
    gates["risk"] = "pass"

    diff = inp.score["differentiation"]
    if inp.duplicate_of is not None and (diff is None or _r(diff) < cfg.duplicate_gate.min_differentiation_to_override):
        gates["duplicate"] = "fail"
        return Core(
            "NO-GO",
            None,
            conf_all,
            gates,
            {"duplicate": f"existing product: {inp.duplicate_of}"},
            failed_gate="duplicate",
        )
    gates["duplicate"] = "pass"

    # 1b. abstained dimensions
    abstained = [d for d in DIMENSIONS if inp.score[d] is None]
    if abstained:
        return Core("INSUFFICIENT_EVIDENCE", None, conf_all, gates, {}, [f"no evidence for {d}" for d in abstained])

    # 2. weighted score, 3. confidence
    S = weighted_score(inp.score, inp.weights)
    if _r(conf_all) < cfg.confidence.min_confidence:
        lowest = sorted(DIMENSIONS, key=lambda d: (inp.conf[d], DIMENSIONS.index(d)))[:2]
        missing = [f"overall confidence {conf_all:.2f} < {cfg.confidence.min_confidence}"]
        missing += [f"low confidence on {d} ({inp.conf[d]:.2f})" for d in lowest]
        return Core("INSUFFICIENT_EVIDENCE", None, conf_all, gates, {}, missing, weakest_dimension(inp, cfg))

    # 4. thresholds + floor
    floor = cfg.thresholds["floor"]
    breach = [d for d in cfg.floor_dimensions if _r(inp.score[d]) < floor]  # type: ignore[arg-type]
    label = threshold_label(S, breach, cfg)
    return Core(
        label,
        S,
        conf_all,
        gates,
        {"floor": f"below floor: {', '.join(breach)}"} if breach else {},
        weakest=weakest_dimension(inp, cfg),
    )


# --------------------------------------------------------------------------- step 5


def redistribute(weights: dict[str, float], d: str, f: float) -> dict[str, float]:
    """Change w[d] by factor (1+f); share the difference proportionally over the others (sum stays 100)."""
    w = dict(weights)
    new = weights[d] * (1 + f)
    diff = new - weights[d]
    others = [o for o in DIMENSIONS if o != d]
    total_o = sum(weights[o] for o in others)
    w[d] = new
    for o in others:
        w[o] = weights[o] - (diff * weights[o] / total_o if total_o else 0.0)
    return w


def least_confident(inp: Inputs) -> str:
    cands = [d for d in DIMENSIONS if inp.score[d] is not None] or list(DIMENSIONS)
    return min(cands, key=lambda d: (inp.conf[d], -inp.weights[d], DIMENSIONS.index(d)))


def sensitivity(inp: Inputs, base: Core, cfg: VerdictConfig) -> dict[str, Any]:
    sc = cfg.sensitivity
    runs: list[Flip] = []
    for d in DIMENSIONS:
        for f in (+sc.weight_change, -sc.weight_change):
            r = core_decide(replace(inp, weights=redistribute(inp.weights, d, f)), cfg)
            runs.append(
                Flip(
                    perturbation=f"weight {d} {'+' if f > 0 else '-'}{_fmt(abs(f) * 100)}%",
                    verdict=r.label,
                    score=r.score,
                )
            )  # type: ignore[arg-type]
    lc = least_confident(inp)
    for delta in (+sc.score_change, -sc.score_change):
        cur = inp.score[lc]
        if cur is None:
            r = core_decide(inp, cfg)
        else:
            r = core_decide(inp.with_score(lc, min(5.0, max(0.0, cur + delta))), cfg)
        runs.append(
            Flip(
                perturbation=f"score {lc} {'+' if delta > 0 else '-'}{_fmt(abs(delta))}", verdict=r.label, score=r.score
            )
        )  # type: ignore[arg-type]
    flips = [r for r in runs if r.verdict != base.label]
    return {
        "runs": len(runs),
        "flipped": len(flips),
        "flips": [f.model_dump() for f in flips],
        "all_runs": [r.model_dump() for r in runs],
        "least_confident": lc,
    }


def stability_of(sens: dict[str, Any]) -> str:
    return "BORDERLINE" if sens["flipped"] else "STABLE"


# --------------------------------------------------------------------------- step 6


def _evaluate(inp: Inputs, cfg: VerdictConfig) -> tuple[Core, str]:
    c = core_decide(inp, cfg)
    return c, stability_of(sensitivity(inp, c, cfg))


Raise = tuple[tuple[str, float], ...]  # (dimension, points added)


def _steps(cur: float, step: float) -> list[float]:
    """step, 2*step, ... and the rest up to a score of 5."""
    out, k = [], 1
    while _r(k * step) < _r(5 - cur):
        out.append(k * step)
        k += 1
    return [*out, 5 - cur] if _r(cur) < 5 else []


def _raised(inp: Inputs, raises: Raise) -> Inputs:
    for d, delta in raises:
        inp = inp.with_score(d, float(inp.score[d] or 0.0) + delta)
    return inp


def _raises(inp: Inputs, cfg: VerdictConfig, need_stable: bool = False) -> list[tuple[Raise, Core, str]]:
    """Smallest score increases that give GO: one dimension; if no single one can, two together; then three."""
    wc = cfg.whatif
    start = {d: float(inp.score[d] or 0.0) for d in DIMENSIONS}
    steps = {d: _steps(start[d], wc.step) for d in DIMENSIONS}
    missing = cfg.thresholds["T_go"] - weighted_score(inp.score, inp.weights)
    low = {d for d in cfg.floor_dimensions if _r(start[d]) < cfg.thresholds["floor"]}

    def gain(raises: Raise) -> float:
        return sum(inp.weights[d] * x for d, x in raises) / 5

    for n in range(1, wc.max_changes + 1):
        found: list[tuple[Raise, Core, str]] = []
        for dims in combinations(DIMENSIONS, n):
            if not low <= set(dims):
                continue  # a score below the floor would remain
            # per total increase only the split that adds most to the score
            best: dict[float, list[Raise]] = {}
            for deltas in product(*(steps[d] for d in dims)):
                raises = tuple(zip(dims, deltas, strict=True))
                if _r(gain(raises)) >= _r(missing):
                    best.setdefault(_r(sum(deltas)), []).append(raises)
            seen_go = False
            for total in sorted(best):
                options = sorted(best[total], key=lambda x: (-_r(gain(x)), x))
                new = next((x for x in options if core_decide(_raised(inp, x), cfg).label == "GO"), None)
                if new is None:
                    continue
                r, stab = _evaluate(_raised(inp, new), cfg)
                if stab == "STABLE" or not (seen_go or need_stable):
                    found.append((new, r, stab))
                seen_go = True
                # the smallest GO is always kept; with prefer_stable we keep looking for the smallest STABLE GO
                if stab == "STABLE" or not (wc.prefer_stable or need_stable):
                    break
        if found:
            return found
    return []


def _raise_text(inp: Inputs, raises: Raise) -> str:
    return " and ".join(f"raise {d} by {_fmt(x)} (to {_fmt(float(inp.score[d] or 0.0) + x)})" for d, x in raises)


def _option(raises: Raise, r: Core, stab: str, text: str, apply: dict[str, float] | None = None) -> WhatIfOption:
    # one affected dimension -> only its scorer re-runs; several -> all of them
    dim = (raises[0][0] if len(raises) == 1 else None) if not apply else (None if raises else "feasibility")
    return WhatIfOption(
        change=text,
        dimension=dim,  # type: ignore[arg-type]
        delta=sum(x for _, x in raises),
        new_score=r.score or 0.0,
        new_verdict=r.label,  # type: ignore[arg-type]
        new_stability=stab,  # type: ignore[arg-type]
        apply=apply or {},
    )


def _hours_options(inp: Inputs, cfg: VerdictConfig) -> list[WhatIfOption]:
    """Close the hours gap with exact, realistic numbers. If that alone is not GO, say what else is needed."""
    wc = cfg.whatif
    assert inp.effort_hours is not None
    gap = inp.effort_hours - inp.available_hours
    more = math.ceil(gap / (inp.weeks_available * inp.team_size) * 10) / 10
    hours = inp.hours_per_week + more
    fixes: list[tuple[str, Inputs, dict[str, float]]] = []
    if _r(hours) <= wc.max_hours_per_week:
        text = f"add {_fmt(more)} hours/week (to {_fmt(hours)})"
        fixes.append((text, replace(inp, hours_per_week=hours), {"hours_per_week": hours}))
    if inp.available_hours >= max(wc.min_effort_hours, wc.min_scope_share * inp.effort_hours):
        text = f"reduce scope by {_fmt(gap)} hours (to {_fmt(inp.available_hours)}h)"
        fixes.append((text, replace(inp, effort_hours=inp.available_hours), {"effort_hours": inp.available_hours}))
    out = []
    for text, new, apply in fixes:
        r, stab = _evaluate(new, cfg)
        if r.label == "GO":
            out.append(_option((), r, stab, text, apply))
            continue
        extra = sorted(_raises(new, cfg), key=lambda x: (_r(sum(d for _, d in x[0])), x[0]))[:2]
        out += [_option(x, r2, st, f"{text} and {_raise_text(new, x)}", apply) for x, r2, st in extra]
    return out


def _safer_go(inp: Inputs, base: Core, cfg: VerdictConfig) -> list[WhatIfOption]:
    """A GO that is BORDERLINE: the smallest changes that make it STABLE, and Section 5.4 step 3 (raise the weakest
    dimension by one point, when GO then survives every weight change)."""
    out = [_option(x, r, st, _raise_text(inp, x)) for x, r, st in _raises(inp, cfg, need_stable=True)]
    out = sorted(out, key=lambda o: _rank(o, cfg))[: cfg.whatif.max_options]
    delta, weak = cfg.sensitivity.score_change, base.weakest
    if weak is None or float(inp.score[weak] or 0.0) + delta > 5:
        return out
    step: Raise = ((weak, delta),)
    new, text = _raised(inp, step), _raise_text(inp, step)
    r, stab = _evaluate(new, cfg)
    weights = [x for x in sensitivity(new, r, cfg)["all_runs"] if x["perturbation"].startswith("weight")]
    if any(x["verdict"] != "GO" for x in weights) or any(o.change == text for o in out):
        return out
    return [*out[: cfg.whatif.max_options - 1], _option(step, r, stab, text)]


def _rank(o: WhatIfOption, cfg: VerdictConfig) -> tuple[Any, ...]:
    return (cfg.whatif.prefer_stable and o.new_stability != "STABLE", _r(o.delta), -o.new_score, o.change)


def what_would_make_go(inp: Inputs, base: Core, cfg: VerdictConfig) -> list[WhatIfOption]:
    """The smallest changes whose result is GO; nothing is offered that would end in another verdict."""
    if base.label == "INSUFFICIENT_EVIDENCE" or base.failed_gate == "risk" or None in inp.score.values():
        return []  # needs evidence or another idea, not a better score
    if base.label == "GO":
        return _safer_go(inp, base, cfg) if _evaluate(inp, cfg)[1] == "BORDERLINE" else []
    if base.failed_gate == "feasibility":
        out = _hours_options(inp, cfg)
    else:
        out = [_option(x, r, st, _raise_text(inp, x)) for x, r, st in _raises(inp, cfg)]
        target, cur = cfg.duplicate_gate.min_differentiation_to_override, float(inp.score["differentiation"] or 0.0)
        if base.failed_gate == "duplicate":
            exact: Raise = (("differentiation", target - cur),)
            r, stab = _evaluate(_raised(inp, exact), cfg)
            if r.label == "GO":
                out = [o for o in out if _r(o.delta) != _r(target - cur)]
                out.append(_option(exact, r, stab, f"raise differentiation to {_fmt(target)}"))
    return sorted(out, key=lambda o: _rank(o, cfg))[: cfg.whatif.max_options]


# --------------------------------------------------------------------------- public API


def resolve_config(cfg: VerdictConfig, override: dict[str, Any] | None) -> VerdictConfig:
    if not override:
        return cfg
    return VerdictConfig.model_validate(deep_merge(cfg.model_dump(), override))


def decide(req: VerdictRequest, cfg: VerdictConfig, *, weights: dict[str, float] | None = None) -> Verdict:
    cfg = resolve_config(cfg, req.config_override)
    w = weights or cfg.weights[req.profile.goal]
    validate_weights(w)
    inp = build_inputs(req.scores, req.profile, req.n_sources, req.n_platforms, w, req.challenge_adjustments, cfg)
    return _verdict_from_inputs(req, inp, cfg)


def _verdict_from_inputs(req: VerdictRequest, inp: Inputs, cfg: VerdictConfig) -> Verdict:
    base = core_decide(inp, cfg)
    sens = sensitivity(inp, base, cfg)
    options = what_would_make_go(inp, base, cfg) if req.include_what_if else []
    # scores on the card reflect the challenge adjustments
    adjusted = []
    for s in req.scores:
        new = s.model_copy()
        if inp.score.get(s.dimension) is not None and s.score is not None:
            new.score = inp.score[s.dimension]
        new.confidence = inp.conf.get(s.dimension, s.confidence)
        adjusted.append(new)
    return Verdict(
        idea_id=req.idea_id,
        version=req.version,
        run_id=req.run_id,
        verdict=base.label,  # type: ignore[arg-type]
        stability=stability_of(sens),  # type: ignore[arg-type]
        score=base.score,
        confidence=base.confidence,
        gates=base.gates,  # type: ignore[arg-type]
        gate_details=base.gate_details,
        weights=inp.weights,  # type: ignore[arg-type]
        thresholds=dict(cfg.thresholds),
        scores=adjusted,
        weakest_dimension=base.weakest,  # type: ignore[arg-type]
        missing=base.missing,
        what_would_make_go=options,
        sensitivity=sens,
        versions={
            "engine": cfg.engine_version,
            "rubrics": req.rubric_set_version,
            "profile_weights": cfg.weights_version,
        },
    )


def whatif(req: WhatIfRequest, cfg: VerdictConfig) -> Verdict:
    """Steps 0-6 with a hypothetical override. Never persisted."""
    cfg = resolve_config(cfg, req.config_override)
    profile = req.profile.model_copy(update=req.profile_overrides) if req.profile_overrides else req.profile
    w = req.weight_overrides or cfg.weights[profile.goal]
    validate_weights(dict(w))
    inp = build_inputs(req.scores, profile, req.n_sources, req.n_platforms, dict(w), req.challenge_adjustments, cfg)
    for d, v in req.score_overrides.items():
        inp = inp.with_score(d, min(5.0, max(0.0, float(v))))
    return _verdict_from_inputs(req, inp, cfg)
