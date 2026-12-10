"""Connectors: how each source is fetched (headers, auth). Tokens come from Secrets via env."""

from __future__ import annotations

import os

# `host`: the only host that may receive this connector's token
CONNECTORS: dict[str, dict[str, str]] = {
    "hn": {"accept": "application/json"},
    "hn_algolia": {"accept": "application/json"},
    "github": {
        "accept": "application/vnd.github+json",
        "token_env": "GITHUB_TOKEN",
        "auth": "Bearer",
        "host": "api.github.com",
    },
    "producthunt": {
        "accept": "application/json",
        "token_env": "PRODUCTHUNT_TOKEN",
        "auth": "Bearer",
        "host": "api.producthunt.com",
    },
    "yc": {"accept": "application/json", "total_timeout_s": "90"},  # one bulk file
    "reddit": {"accept": "application/json"},
    "generic": {"accept": "*/*"},
}


def host_ok(connector: str, host: str) -> bool:
    want = CONNECTORS.get(connector, {}).get("host")
    return want is None or host.lower() == want


def total_timeout_s(connector: str) -> float:
    return float(CONNECTORS.get(connector, {}).get("total_timeout_s", "15"))


def headers_for(connector: str, user_agent: str) -> dict[str, str]:
    c = CONNECTORS.get(connector, CONNECTORS["generic"])
    h = {"User-Agent": user_agent, "Accept": c["accept"]}
    tok = os.environ.get(c.get("token_env", ""), "") if c.get("token_env") else ""
    if tok:
        h["Authorization"] = f"{c['auth']} {tok}"
    return h
