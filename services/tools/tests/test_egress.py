import json

import pytest
import respx
from fastapi.testclient import TestClient

from ivcommon.config import get_settings
from src import main

BODY = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
AUTH = {"Authorization": "Bearer internal"}


@pytest.fixture
def client(monkeypatch):
    for k, v in {
        "INTERNAL_TOKEN": "internal",
        "LLM_UPSTREAM_URL": "https://llm.example/v1",
        "LLM_API_KEY": "provider-key",
        "HOSTED_MODEL": "m",
        "MODEL_URL": "https://github.com/o/r/releases/download/v1/s.gguf",
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    with respx.mock(assert_all_called=False) as mock:
        yield TestClient(main.app), mock
    get_settings.cache_clear()


def test_llm_needs_the_internal_token_and_swaps_the_key(client):
    c, mock = client
    up = mock.post("https://llm.example/v1/chat/completions").respond(200, json={"ok": 1})
    assert c.post("/llm/v1/chat/completions", json=BODY).status_code == 401
    assert c.post("/llm/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer no"}).status_code == 401
    r = c.post("/llm/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.json() == {"ok": 1} and up.call_count == 1
    sent = up.calls[0].request
    assert sent.headers["authorization"] == "Bearer provider-key" and json.loads(sent.content) == BODY


def test_llm_limits_and_429_passthrough(client):
    c, mock = client
    mock.post("https://llm.example/v1/chat/completions").respond(429, headers={"retry-after": "7"}, json={})
    r = c.post("/llm/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 429 and r.headers["retry-after"] == "7"
    for bad, code in (
        (BODY | {"model": "other"}, 422),
        (BODY | {"stream": True}, 422),
        (BODY | {"max_tokens": 10**6}, 422),
        (BODY | {"pad": "x" * 300_000}, 413),
    ):
        assert c.post("/llm/v1/chat/completions", json=bad, headers=AUTH).status_code == code


def test_llm_host_is_not_fetchable(client):
    c, _ = client
    r = c.post("/fetch", json={"url": "https://llm.example/v1/models"}, headers={"X-Internal-Token": "internal"})
    assert r.status_code == 403  # the allow-list, not only the token, keeps the LLM host out of /fetch


def test_model_stream_follows_only_github_redirects(client):
    c, mock = client
    src = mock.get("https://github.com/o/r/releases/download/v1/s.gguf")
    src.respond(302, headers={"location": "https://release-assets.githubusercontent.com/f"})
    mock.get("https://release-assets.githubusercontent.com/f").respond(200, content=b"GGUF")
    assert c.get("/model").status_code == 401
    assert c.get("/model", headers=AUTH).content == b"GGUF"
    src.respond(302, headers={"location": "http://169.254.169.254/"})
    assert c.get("/model", headers=AUTH).status_code == 403
