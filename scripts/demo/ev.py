"""Evidence helpers: gateway user sessions (through the ingress) and internal calls (port-forward + the cluster's
INTERNAL_TOKEN read into memory only, never printed). Standard library only."""

from __future__ import annotations

import base64
import json
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
BASE = "http://127.0.0.1:8088/api"
NS = "idea-validator"


def now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def sh(cmd: list[str], show: bool = True) -> str:
    if show:
        print("$ " + " ".join(cmd))
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = (out.stdout + out.stderr).rstrip()
    if show:
        print(text)
    return text


def image_tag() -> str:
    img = sh(
        ["kubectl", "-n", NS, "get", "deploy", "gateway", "-o", "jsonpath={.spec.template.spec.containers[0].image}"],
        False,
    )
    return img.rsplit(":", 1)[-1]


def header(title: str, cmd: str) -> None:
    print(f"# {title}")
    print(f"# date: {now()}   image tag: {image_tag()}   cluster: kind-iv, namespace {NS}")
    print("# No LLM key on this machine: scorer = rule backend, M8 ideation = templates, critic = rules.")
    print(f"# command: {cmd}")
    print()


class User:
    def __init__(self, name: str, base: str = BASE) -> None:
        self.base = base
        self.cred = {"email": f"demo-{name}-{secrets.token_hex(4)}@example.com", "password": secrets.token_hex(12)}
        self.token = ""

    def call(self, method: str, path: str, body: Any = None, retry429: bool = True) -> tuple[int, Any]:
        for _ in range(10):
            req = urllib.request.Request(self.base + path, method=method)
            req.add_header("content-type", "application/json")
            if self.token:
                req.add_header("authorization", f"Bearer {self.token}")
            try:
                data = json.dumps(body).encode() if body is not None else None
                with urllib.request.urlopen(req, data, 180) as r:
                    raw = r.read()
                    return r.status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()
            except urllib.error.HTTPError as e:
                if e.code != 429 or not retry429:
                    raw = e.read().decode(errors="replace")
                    return e.code, json.loads(raw) if raw.startswith(("{", "[")) else raw
                time.sleep(min(60, int(e.headers.get("Retry-After") or 5)))
        return 429, {"detail": "still rate limited"}

    def ok(self, method: str, path: str, body: Any = None) -> Any:
        status, out = self.call(method, path, body)
        if status >= 400:
            raise RuntimeError(f"{method} {path} -> {status}: {str(out)[:300]}")
        return out

    def start(self, profile: dict[str, Any] | None = None) -> User:
        self.ok("POST", "/auth/register", self.cred)
        self.token = self.ok("POST", "/auth/login", self.cred)["token"]
        if profile:
            self.ok("PUT", "/profile", profile)
        return self

    def run(
        self,
        path: str,
        body: dict[str, Any],
        answers: dict[str, str] | None = None,
        approve: bool | None = True,
        limit: int = 900,
        verbose: bool = True,
    ) -> dict[str, Any]:
        rid = self.ok("POST", path, body)["run_id"]
        if verbose:
            print(f"  POST {path} {json.dumps(body)} -> run_id {rid}")
        return self.wait(rid, answers, approve, limit, verbose)

    def wait(
        self,
        run_id: str,
        answers: dict[str, str] | None = None,
        approve: bool | None = True,
        limit: int = 900,
        verbose: bool = True,
    ) -> dict[str, Any]:
        t0, asked, prompts = time.time(), [], []
        while time.time() - t0 < limit:
            run = self.ok("GET", f"/runs/{run_id}")
            if run["state"] in ("DONE", "FAILED"):
                return {**run, "asked": asked, "prompts": prompts, "seconds": round(time.time() - t0, 1)}
            if run["state"] == "WAITING_ANSWER":
                for q in run.get("questions", []):
                    if q["id"] in [a["id"] for a in asked]:
                        continue
                    asked.append({"id": q["id"], "question": q["question"]})
                    text = (answers or {}).get(q["id"], "")
                    if verbose:
                        print(f"  question {q['id']}: {q['question']}  -> answer: {text or '(skip)'}")
                    self.ok(
                        "POST", f"/runs/{run_id}/answer", {"question_id": q["id"], "answer": text, "skip": not text}
                    )
                    if not text:
                        break
            elif run["state"] == "WAITING_APPROVAL":
                if approve is None:
                    return {**run, "asked": asked, "prompts": prompts, "seconds": round(time.time() - t0, 1)}
                prompts.append(run.get("pending_approval"))
                if verbose:
                    print(
                        f"  approval asked: {json.dumps(run.get('pending_approval'))} -> {'approve' if approve else 'decline'}"
                    )
                self.ok("POST", f"/runs/{run_id}/approve", {"approve": approve})
            time.sleep(2)
        raise RuntimeError(f"run {run_id} did not finish in {limit} s")


def show_verdict(title: str, run: dict[str, Any], reasons: int = 150) -> None:
    v = run.get("verdict")
    if not v:
        print(f"  {title}: state={run.get('state')} error={run.get('error')}")
        return
    print(
        f"  {title}: {v['verdict']} {v.get('stability')} score={v['score']} conf={v.get('confidence')} "
        f"v{v['version']} cache_hit={v.get('cache_hit')} {run.get('seconds', '-')}s"
    )
    print(f"    gates {v['gates']} {v.get('gate_details')}")
    print(f"    weights {v.get('weights')}")
    for s in v["scores"]:
        print(
            f"    {s['dimension']:<15} {s['score']} conf={s['confidence']:.2f} model={s['model']} "
            f"ev={len(s['evidence_ids'])} abstain={s.get('abstained', s.get('abstain'))} | {s['reason'][:reasons]}"
        )
    for m in v.get("missing") or []:
        print(f"    missing: {m}")
    for i, o in enumerate(v.get("what_would_make_go") or []):
        print(f"    what would make GO, option {i}: {o['change']} -> {o['new_verdict']} {o['new_score']}")
    if v.get("flips"):
        print(f"    flips: {v.get('flips')}")
    if v.get("sensitivity"):
        print(f"    sensitivity: {str(v.get('sensitivity'))[:400]}")


# ---------------------------------------------------------------- internal services
_TOKEN: str | None = None
_PF: dict[str, tuple[subprocess.Popen[bytes], int]] = {}


def _token() -> str:
    global _TOKEN
    if _TOKEN is None:
        raw = subprocess.run(
            ["kubectl", "-n", NS, "get", "secret", "app-secrets", "-o", "jsonpath={.data.INTERNAL_TOKEN}"],
            capture_output=True,
            text=True,
        ).stdout
        _TOKEN = base64.b64decode(raw).decode()
    return _TOKEN


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return int(p)


def svc_url(svc: str) -> str:
    if svc not in _PF:
        port = _free_port()
        p = subprocess.Popen(
            ["kubectl", "-n", NS, "port-forward", f"svc/{svc}", f"{port}:8000"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _PF[svc] = (p, port)
        for _ in range(40):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                time.sleep(0.5)
    return f"http://127.0.0.1:{_PF[svc][1]}"


def internal(
    svc: str,
    method: str,
    path: str,
    body: Any = None,
    token: bool = True,
    timeout: int = 300,
    show: bool = True,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    """Call an internal service as another service would (X-Internal-Token)."""
    url = svc_url(svc) + path
    if show:
        print(
            f"$ {method} http://{svc}:8000{path}"
            + (f"  body={json.dumps(body)[:300]}" if body is not None else "")
            + ("" if token else "   (no internal token)")
        )
    req = urllib.request.Request(url, method=method)
    req.add_header("content-type", "application/json")
    if token:
        req.add_header("X-Internal-Token", _token())
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, json.dumps(body).encode() if body is not None else None, timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        return e.code, (json.loads(raw) if raw.startswith(("{", "[")) else raw), dict(e.headers)


def close() -> None:
    for p, _ in _PF.values():
        p.terminate()


def dump(x: Any, n: int = 2000) -> None:
    s = json.dumps(x, indent=1, default=str, ensure_ascii=False)
    print(s if len(s) <= n else s[:n] + f"\n  ... ({len(s)} chars, truncated)")


def run_cronjob(cronjob: str, timeout: str = "900s") -> str:
    """Start a Job from a CronJob's template (what the schedule does), wait, print its logs."""
    name = f"{cronjob}-demo-{int(time.time())}"
    sh(["kubectl", "-n", NS, "create", "job", name, f"--from=cronjob/{cronjob}"])
    sh(["kubectl", "-n", NS, "wait", "--for=condition=complete", f"job/{name}", f"--timeout={timeout}"])
    sh(["kubectl", "-n", NS, "get", "job", name])
    sh(["kubectl", "-n", NS, "logs", f"job/{name}", "--all-containers", "--tail=40"])
    return name
