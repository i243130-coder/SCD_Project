"""M8 Idea Generator agents: /generate (Ideator), /gap_analyse, /skeptic, /suggest_change, /extract."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import BaseModel

from ivcommon.config import get_settings
from ivcommon.health import health_router
from ivcommon.http import internal_headers
from ivcommon.internal import internal_app
from ivcommon.llm import LLMClient
from ivcommon.metrics import metrics_router
from ivcommon.schemas.core import GeneratedIdea, Objection

from .agents import (
    as_list,
    ask_json,
    extract_fields_rule,
    llm_enabled,
    novelty_ok,
    rule_objections,
    suggest_change_rule,
    template_ideas,
)

app = FastAPI(title="ideation (M8)")
internal_app(app)
app.include_router(health_router("ideation"))
app.include_router(metrics_router())


def llm() -> LLMClient:
    if getattr(app.state, "llm", None) is None:
        app.state.llm = LLMClient(fixtures_dir="/fixtures/llm")
    return app.state.llm  # type: ignore[no-any-return]


async def kb_search(query: str, k: int = 5, relevant_to: str | None = None) -> list[dict[str, Any]]:
    """`relevant_to`: drop cards that are only the nearest match, not about this text."""
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(
                f"{get_settings().kb_url}/search",
                json={"query": query[:1000], "k": k, "relevant_to": relevant_to},
                headers=internal_headers(),
            )
            r.raise_for_status()
            return r.json()["results"]  # type: ignore[no-any-return]
    except httpx.HTTPError:
        return []


@app.post("/generate")
async def generate(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw = as_list(await ask_json(llm(), "ideator", payload), "ideas") if llm_enabled() else template_ideas(payload)
    raw = [i for i in raw if i.get("title")]
    launched = [e["quote"] for i in raw for e in await kb_search(i["title"], 3) if e["source"] in ("producthunt", "yc")]
    out = []
    for idea in raw:
        try:
            GeneratedIdea.model_validate({**idea, "source": "generated"})  # >= 1 gap evidence id
        except ValueError:
            continue
        if novelty_ok(idea, launched):
            out.append(idea)
    return out


@app.post("/gap_analyse")
async def gap_analyse(idea: dict[str, Any]) -> dict[str, Any]:
    about = f"{idea['title']} {idea.get('problem', '')}"
    ev = await kb_search(about, 5, relevant_to=about[:4000])
    complaints = [e["quote"] for e in ev if e["source"] in ("hackernews", "reddit")]
    return {**idea, "complaints": complaints[:3], "extra_evidence_ids": [e["evidence_id"] for e in ev]}


@app.post("/skeptic", response_model=list[Objection])
async def skeptic(payload: dict[str, Any]) -> list[Objection]:
    """`evidence` ([{id, source, name, text}]) and `profile` come from M3; without evidence the KB is searched."""
    idea = payload["idea"]
    about = f"{idea.get('title', '')} {idea.get('text', '')}".strip()
    ev = payload.get("evidence")
    if ev is None:
        found = await kb_search(about, 5, relevant_to=about[:4000])
        ev = [{"id": e["evidence_id"], "source": e["source"], "name": "", "text": e["quote"]} for e in found]
    rules = [Objection.model_validate(o) for o in rule_objections(about, ev)]
    if not llm_enabled():
        return rules
    known = {e["id"] for e in ev}
    out = [o for o in rules if o.fatal]  # a copied product is fatal whatever the model says
    for o in as_list(await ask_json(llm(), "skeptic", {**payload, "evidence": ev}), "objections"):
        try:
            obj = Objection.model_validate(o)
        except ValueError:
            continue
        if obj.evidence_ids and set(obj.evidence_ids) <= known:
            out.append(obj)
    return out


class SuggestIn(BaseModel):
    idea: str = ""
    dimension: str | None = None
    delta: float = 0
    change: str = ""


@app.post("/suggest_change")
async def suggest_change(p: SuggestIn) -> dict[str, str]:
    if llm_enabled() and p.change.startswith("raise "):  # hours and scope options state exact numbers: keep them
        return {"change": str((await ask_json(llm(), "suggest_change", p.model_dump()))["change"])}
    return {"change": f"{suggest_change_rule(p.model_dump())} ({p.change})"}


class ExtractIn(BaseModel):
    text: str


@app.post("/extract")
async def extract(b: ExtractIn) -> dict[str, Any]:
    if llm_enabled():
        return await ask_json(llm(), "extract_fields", {"idea": b.text})  # type: ignore[no-any-return]
    return extract_fields_rule(b.text)
