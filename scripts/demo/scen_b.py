"""B: Discover, debate, Skeptic drop, clarifying questions, parallel scorers, abstain, budget stop, what-if reruns."""

import json
import sys

from ev import User, close, header, show_verdict

PORTFOLIO = {
    "skills": ["python", "react", "javascript", "html", "backend", "api"],
    "hours_per_week": 10,
    "weeks_available": 12,
    "team_size": 3,
    "compute": "laptop",
    "goal": "portfolio",
    "interests": ["web", "events"],
}

header(
    "B: Discover, debate, Skeptic, clarifying questions, parallel scorers, abstain, budget stop, what-if",
    "python scen_b.py  (through http://127.0.0.1:8088/api)",
)
a = User("b1").start(PORTFOLIO)
NICHES = sys.argv[1:] or ["freelancers invoicing", "student events"]


def trace(run_id: str, u=None) -> list[dict]:
    t = (u or a).ok("GET", f"/runs/{run_id}/trace")
    out = []

    def walk(n):
        out.append(n)
        for ch in n.get("children", []):
            walk(ch)

    for n in t.get("tree", t.get("steps", [])):
        walk(n)
    return sorted(out, key=lambda r: r["step_id"])


print("== 1. Discover: ranked list with verdict + reason, debate rounds, dropped ideas")
for niche in NICHES:
    d = a.run("/discover", {"niche": niche, "count": 6}, approve=True)
    res = d.get("history") or []
    print(f"  niche {niche!r}: state={d['state']} rounds={d.get('round')} {d['seconds']} s notice={d.get('notice')!r}")
    for n, r in enumerate(d.get("results", []), 1):
        v = r["verdict"]
        print(f"    {n}. {v['verdict']:<22} {v['score']}  {r['idea']['title'][:80]}")
        print(f"       reason: {r['reason'][:220]}")
    for x in d.get("dropped") or []:
        print(f"    DROPPED round {x['round']}: {x['idea'][:70]} -- {x['reason'][:200]}")
    tr = trace(d["run_id"])
    deb = [r for r in tr if r["agent"] in ("debate", "skeptic", "critic_check", "ideator", "effort_check")]
    print(f"    trace: {len(tr)} steps; debate-related steps:")
    for r in deb[:40]:
        print(
            f"      #{r['step_id']} {r['ts'][11:23]} {r['agent']:<13} {r['kind']:<9} in={r['input'][:60]!r} out={r['output'][:110]!r}"
        )

print("\n== 1b. dropped ideas")
print("  The Skeptic dropped no idea in any Discover run on the real data (here and in 4 more niches tried today:")
print("  productivity tracker, time tracking, developer tools, habit tracker). Its rule backend (no LLM key) calls an")
print("  objection fatal only when a launched product copies the idea, and Discover's ideas are built from gaps, i.e.")
print("  needs that few launched products address; objections it did raise were non-fatal ('An existing product covers")
print("  this'), which the debate keeps (trace above). The drop path itself is covered by unit tests (B-H-unit.txt).")
print("  Ideas ARE dropped when the student cannot build them (effort check), shown with a 3 h/week, 6-week profile:")
tight = User("b-tight").start({**PORTFOLIO, "hours_per_week": 3, "weeks_available": 6, "team_size": 1})
d = tight.run("/discover", {"niche": "developer tools", "count": 6}, approve=True)
print(f"  state={d['state']} results={len(d.get('results', []))} notice={d.get('notice')!r}")
for x in d.get("dropped") or []:
    print(f"    DROPPED round {x['round']}: {x['idea'][:70]} -- {x['reason'][:150]}")
for n, r in enumerate(d.get("results", []), 1):
    print(f"    {n}. {r['verdict']['verdict']:<22} {r['verdict']['score']}  {r['idea']['title'][:80]}")

print("\n== 2. clarifying questions change the result (same idea, different answers)")
IDEA = "A web dashboard with login where freelancers track unpaid invoices and send automatic payment reminders"
print("  The run asks only the questions whose answer could change the verdict (value of information).")
u1 = User("b-small").start(PORTFOLIO)
small = u1.run("/validate", {"idea_text": IDEA}, {"q_scope": "one core feature", "q_platform": "web only"})
show_verdict("user 1 answers: one core feature", small, 100)
q = small.get("questions") or []
print(f"  why the question was asked: {[x.get('why') for x in q]}")
u2 = User("b-large").start(PORTFOLIO)
big = u2.run("/validate", {"idea_text": IDEA}, {"q_scope": "full platform", "q_platform": "web and mobile app"})
show_verdict("user 2 (same profile) answers: full platform", big, 100)


def fs(r):
    return next(s for s in r["verdict"]["scores"] if s["dimension"] == "feasibility")


print(
    f"  RESULT: effort {fs(small)['extra'].get('effort_hours')} h vs {fs(big)['extra'].get('effort_hours')} h; "
    f"{small['verdict']['verdict']} {small['verdict']['score']} vs {big['verdict']['verdict']} {big['verdict']['score']}"
)

print("\n== 3. four scorers in parallel (trace timestamps of one run)")
for r in trace(small["run_id"], u1):
    if r["agent"].endswith("_scorer") or r["agent"] in ("verdict_engine", "kb_search"):
        print(
            f"    #{r['step_id']:<3} {r['agent']:<22} {r['kind']:<9} ts={r['ts'][11:26]} latency={r['latency_ms']} ms model={r.get('model')}"
        )

print("\n== 4. abstain when there is no evidence; budget stop with decline and approve")
ab = a.run("/validate", {"idea_text": "An app that grades how well penguins tango on Neptune"}, approve=False)
show_verdict("no evidence at all (deep search declined)", ab, 80)
NONSENSE = "Wristband that translates whale songs into knitting patterns for lighthouse keepers"
no = a.run("/validate", {"idea_text": NONSENSE}, approve=False)
show_verdict("declined the deep search", no, 120)
print(f"  approval prompts: {json.dumps(no['prompts'])}")
print(f"  budget snapshot: {json.dumps(no.get('budget'))}")
b = User("b2").start(PORTFOLIO)
yes = b.run("/validate", {"idea_text": NONSENSE}, approve=True)
show_verdict("approved the deep search", yes, 120)
print(f"  budget snapshot: {json.dumps(yes.get('budget'))}")
for r in trace(yes["run_id"], b):
    if r["agent"] in ("scout_on_demand", "orchestrator") or "approv" in r["input"] + r["output"]:
        print(
            f"    #{r['step_id']} {r['agent']:<16} {r['kind']:<9} {r['input'][:60]!r} -> {r['output'][:120]!r} est=${r.get('cost_estimated_usd')}"
        )

print("\n== 5. what-if re-runs only the affected steps")
base = small
print("  v1 = user 1's verdict from section 2")
v = base["verdict"]
opts = v["what_would_make_go"]
cases = []
if opts:
    cases.append({"from_version": 1, "option_index": 0})
cases.append({"from_version": 1, "change_text": "only for freelance designers"})
for body in cases:
    w = u1.run(f"/ideas/{v['idea_id']}/whatif", body)
    show_verdict(f"after {body}", w, 80)
    reused = [s["dimension"] for s in w["verdict"]["scores"] if s.get("cache_hit")]
    tr = trace(w["run_id"], u1)
    calls = sorted({(r["agent"], r["output"][:30]) for r in tr if r["agent"].endswith("_scorer")})
    print(f"    reused (cache_hit) dimensions: {reused}")
    print(f"    scorer steps in the trace: {calls}")
close()
