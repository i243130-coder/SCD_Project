"""M13 AgenticOps: POST /trace, GET /runs/{id}/trace, GET /registry, GET /dashboard, GET /drift/latest, POST /eval/run."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from ivcommon.config import get_settings
from ivcommon.health import health_router
from ivcommon.http import internal_headers
from ivcommon.internal import internal_app
from ivcommon.metrics import metrics_router
from ivcommon.paths import repo_root
from ivcommon.schemas.core import TraceRecord

from .drift import report
from .traces import TraceStore

ROOT = repo_root(__file__)
app = FastAPI(title="agentops (M13)")
internal_app(app, open_paths=("/dashboard",))
app.include_router(health_router("agentops"))
app.include_router(metrics_router())
DRIFT_DIR = Path(os.environ.get("DRIFT_DIR", "/traces/drift"))


def store() -> TraceStore:
    if getattr(app.state, "store", None) is None:
        app.state.store = TraceStore(os.environ.get("TRACE_DIR", "/traces"))
    return app.state.store  # type: ignore[no-any-return]


log = logging.getLogger("agentops")


def index_row(run_id: str) -> dict[str, Any]:
    """The `traces_index` row for a run, from its stored trace (status from the orchestrator's last decision)."""
    s = store().summary(run_id)
    last = s["decisions"][-1] if s["decisions"] else ""
    status = "done" if last.endswith("->DONE") else "failed" if last.endswith("->FAILED") else "running"
    return {
        "cost": s["cost_usd"],
        "latency": s["latency_ms"],
        "status": status,
        "n_steps": s["n_steps"],
        "trace_file": str(store().path(run_id))[:300],
    }


async def update_index(run_ids: set[str]) -> None:
    """Best effort: a profile (M2) outage must never lose trace records, which are already on the PVC."""
    url = get_settings().profile_url
    async with httpx.AsyncClient(timeout=5) as c:
        for rid in sorted(run_ids):
            try:
                r = await c.put(f"{url}/traces_index/{rid}", json=index_row(rid), headers=internal_headers(rid))
                r.raise_for_status()
            except httpx.HTTPError as e:
                log.warning("traces_index not updated for %s: %s", rid, e.__class__.__name__)


@app.post("/trace")
async def post_trace(recs: list[TraceRecord]) -> dict[str, int]:
    stored = store().append(recs)
    await update_index({r.run_id for r in recs})
    return {"stored": stored}


@app.get("/runs/{run_id}/trace")
async def get_trace(run_id: str) -> dict[str, Any]:
    tree = store().tree(run_id)
    if not tree:
        raise HTTPException(404, "no trace")
    return {"summary": store().summary(run_id), "tree": tree}


@app.get("/registry")
async def registry() -> dict[str, Any]:
    lock = Path(os.environ.get("REGISTRY_LOCK", str(ROOT / "registry.lock")))
    if not lock.exists():
        raise HTTPException(404, "registry.lock missing")
    return json.loads(lock.read_text())  # type: ignore[no-any-return]


@app.post("/drift")
async def post_drift(body: dict[str, Any]) -> dict[str, Any]:
    r = report(
        body.get("prev_stats", {}),
        body.get("cur_stats", {}),
        body.get("prev_verdicts", []),
        body.get("cur_verdicts", []),
    )
    DRIFT_DIR.mkdir(parents=True, exist_ok=True)
    (DRIFT_DIR / "latest.json").write_text(json.dumps(r, indent=2))
    return r


@app.get("/drift/latest")
async def drift_latest() -> dict[str, Any]:
    p = DRIFT_DIR / "latest.json"
    if not p.exists():
        raise HTTPException(404, "no drift report yet")
    return json.loads(p.read_text())  # type: ignore[no-any-return]


@app.post("/eval/run", status_code=202)
async def eval_run() -> dict[str, str]:
    return {
        "status": "the evaluation harness runs as the Kubernetes Job eval-job (kubectl apply -f k8s/base/jobs/eval-job.yaml)"
    }


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard() -> str:
    rows = "".join(
        f"<tr><td>{r}</td><td>{s['n_steps']}</td><td>{s['cost_usd']}</td><td>{s['latency_ms']}</td>"
        f"<td>{s['cache_hits']}</td><td>{s['errors']}</td></tr>"
        for r in store().runs()[-50:]
        for s in [store().summary(r)]
    )
    return (
        "<html><head><title>AgenticOps</title></head><body><h1>Runs (fallback dashboard; Grafana is the main one)"
        "</h1><table border=1><tr><th>run</th><th>steps</th><th>cost $</th><th>latency ms</th><th>cache hits</th>"
        f"<th>errors</th></tr>{rows}</table></body></html>"
    )
