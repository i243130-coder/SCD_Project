"""H: one trace (steps, tool calls, tokens, cost), budget stop, registry versions, drift report."""

import json

from ev import User, close, dump, header, internal, show_verdict

PORTFOLIO = {
    "skills": ["python", "react", "javascript", "html", "backend", "api"],
    "hours_per_week": 10,
    "weeks_available": 12,
    "team_size": 3,
    "compute": "laptop",
    "goal": "portfolio",
    "interests": ["web", "events"],
}
header("H: trace, budget stop, registry versions, drift", "python scen_h.py  (through http://127.0.0.1:8088/api)")
a = User("h").start(PORTFOLIO)

print("== 1. one trace: steps, tool calls, tokens, cost")
r = a.run(
    "/validate",
    {
        "idea_text": "A browser extension that warns students when a lecture video they bookmarked is about to be removed"
    },
    {"q_scope": "one core feature", "q_platform": "web only"},
)
show_verdict("run", r, 60)
tr = a.ok("GET", f"/runs/{r['run_id']}/trace")
print(f"$ GET /runs/{r['run_id']}/trace   summary:")
dump(tr["summary"], 1500)
flat = []


def walk(n, depth=0):
    flat.append((depth, n))
    for ch in n.get("children", []):
        walk(ch, depth + 1)


for n in tr["tree"]:
    walk(n)
print(
    f"  {len(flat)} steps; kinds: { {k: sum(1 for _, n in flat if n['kind'] == k) for k in ('tool_call', 'llm_call', 'decision')} }"
)
print(
    "  step  agent                  kind       tool        tokens in/out  cost $  est. $   ms  model      cache  output"
)
for d, n in sorted(flat, key=lambda x: x[1]["step_id"]):
    print(
        f"  #{n['step_id']:<4}{'  ' * d}{n['agent']:<22} {n['kind']:<10} {str(n.get('tool') or ''):<11} "
        f"{n['tokens_in']:>5}/{n['tokens_out']:<6} {n['cost_usd']:<7} {n['cost_estimated_usd']:<7} {n['latency_ms']:>5} "
        f"{str(n.get('model') or ''):<10} {str(n['cache_hit']):<5} {str(n['output'])[:70]!r}"
    )
print("  Tokens are 0 and cost_usd is 0 because no LLM key is configured (rule scorer, templates): nothing was")
print("  measured; the budget books the estimated cost (cost_estimated_usd) for every call that would use a model.")

print("\n== 2. registry versions in the trace / verdict and in the verdict cache key")
print(f"  verdict.versions = {json.dumps(r['verdict'].get('versions'))}")
st, reg, _ = internal("agentops", "GET", "/registry")
print(f"  -> {st}")
dump(reg, 1500)
ri = next((n for _, n in flat if n["agent"] == "run_input"), None)
if ri:
    print(f"  trace run_input step: {str(ri['output'])[:300]}")
dec = [n for _, n in flat if n["agent"] in ("verdict_engine", "verdict_cache")]
for n in dec:
    print(f"  #{n['step_id']} {n['agent']} input={str(n['input'])[:200]!r}")

print("\n== 3. the per-run budget stops a run until the user decides")
NONSENSE = "Wristband that translates whale songs into knitting patterns for lighthouse keepers"
rid = a.ok("POST", "/validate", {"idea_text": NONSENSE})["run_id"]
w = a.wait(rid, approve=None)
print(f"  run {rid}: state={w['state']} (stopped by the budget)")
print(f"  pending_approval: {json.dumps(w.get('pending_approval'))}")
print(f"  budget snapshot:  {json.dumps(w.get('budget'))}")
a.ok("POST", f"/runs/{rid}/approve", {"approve": False})
d = a.wait(rid)
show_verdict("after decline", d, 80)
tr = a.ok("GET", f"/runs/{rid}/trace")
flat.clear()
for n in tr["tree"]:
    walk(n)
for _, n in sorted(flat, key=lambda x: x[1]["step_id"]):
    if n["agent"] in ("orchestrator", "user"):
        print(
            f"    #{n['step_id']} {n['agent']:<12} {n['kind']} {str(n['input'])[:40]!r} -> {str(n['output'])[:100]!r}"
        )

print("\n== 4. drift report (written by the ingestion job, served by M13)")
st, out = a.call("GET", "/drift/latest")
print(f"$ GET /drift/latest -> {st}")
dump(out, 3000)
close()
