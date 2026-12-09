import json

import httpx
import pytest
import respx

from src import main
from src.sources.base import SourceDown
from src.sources.hn import HackerNews

TOOLS = "http://tools.test"


async def no_sleep(_):
    return None


def fetch_ok(content):
    return httpx.Response(
        200, json={"status": 200, "content": json.dumps(content), "injection_flags": [], "from_cache": False}
    )


@pytest.fixture(autouse=True)
def raw_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "RAW_DIR", tmp_path)
    monkeypatch.setattr(main, "CURSORS", tmp_path / "cursors.json")


def hn():
    return HackerNews(client=httpx.AsyncClient(), tools_url=TOOLS, sleep=no_sleep)


@respx.mock
async def test_empty_source_no_crash():
    respx.post(f"{TOOLS}/fetch").mock(return_value=fetch_ok({"hits": [], "nbPages": 0}))
    rep = await main.run_sources(["hn"], factory=lambda n: hn())
    assert rep["hn"] == {"status": "ok", "items": 0, "file": rep["hn"]["file"]}


@respx.mock
async def test_429_backoff_then_success():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json={"status": 429, "content": "", "injection_flags": [], "from_cache": False})
        return fetch_ok({"hits": [{"objectID": "1", "title": "Show HN: X", "created_at_i": 1760000000}], "nbPages": 1})

    respx.post(f"{TOOLS}/fetch").mock(side_effect=handler)
    items, cur = await hn().fetch_since(None, max_pages=1)
    assert len(calls) >= 2 and items[0].title == "Show HN: X" and cur == "1760000000"


@respx.mock
async def test_source_down_others_succeed():
    def handler(req):
        url = json.loads(req.content)["url"]
        if "algolia" in url:
            return httpx.Response(502)
        return fetch_ok(
            {
                "items": [
                    {
                        "id": 7,
                        "html_url": "https://github.com/a/b",
                        "name": "b",
                        "description": "d",
                        "created_at": "2026-01-02T00:00:00Z",
                    }
                ]
            }
        )

    respx.post(f"{TOOLS}/fetch").mock(side_effect=handler)
    from src.sources.github import GitHub

    fac = {"hn": hn, "github": lambda: GitHub(client=httpx.AsyncClient(), tools_url=TOOLS, sleep=no_sleep)}
    rep = await main.run_sources(["hn", "github"], factory=lambda n: fac[n]())
    assert rep["hn"]["status"] == "degraded" and rep["github"] == {**rep["github"], "status": "ok", "items": 1}


@respx.mock
async def test_circuit_breaker_marks_degraded():
    respx.post(f"{TOOLS}/fetch").mock(return_value=httpx.Response(200, json={"status": 404, "content": ""}))
    s = hn()
    for _ in range(3):
        with pytest.raises(SourceDown):
            await s.fetch("https://hn.algolia.com/x")
    assert s.degraded


@respx.mock
async def test_on_demand_scout_hands_items_to_the_kb(monkeypatch):
    monkeypatch.setitem(main.SOURCES, "hn", lambda run_id=None: hn())
    hit = {"objectID": "1", "title": "Rota tool", "created_at_i": 1760000000}
    respx.post(f"{TOOLS}/fetch").mock(return_value=fetch_ok({"hits": [hit], "nbPages": 1}))
    kb = respx.post(url__regex=r".*/ingest$").respond(200, json={"added": 1, "accepted_urls": []})
    rep = await main.scout(main.ScoutRequest(source="hn", query="rota tool", max_pages=1), None)
    assert rep["kb"] == {"added": 1} and json.loads(kb.calls[0].request.content)["items"][0]["title"] == "Rota tool"
    assert not list(main.RAW_DIR.glob("*.jsonl"))  # nothing accepted: nothing left for the nightly ingestion


@respx.mock
async def test_scheduled_runs_ask_m5_for_fresh_pages_and_searches_may_use_its_cache():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return fetch_ok({"hits": [], "nbPages": 0})

    respx.post(f"{TOOLS}/fetch").mock(side_effect=handler)
    await main.run_sources(["hn"], factory=lambda n: hn())
    assert bodies and all(b["fresh"] is True for b in bodies)
    bodies.clear()
    await main.run_sources(["hn"], query="invoices", factory=lambda n: hn(), write=False)
    assert bodies and all(b["fresh"] is False for b in bodies)
