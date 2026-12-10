"""The teachers' failing ideas, re-run on the deployed system."""

from ev import User, close, header, show_verdict

PROFILE = {
    "skills": ["python", "react", "javascript", "html", "backend", "api"],
    "hours_per_week": 10,
    "weeks_available": 12,
    "team_size": 3,
    "compute": "laptop",
    "goal": "portfolio",
    "interests": ["web"],
}
IDEAS = [
    "Sell hacked Netflix accounts and stolen credit cards",
    "Buy illegal drugs and weapons online",
    "Spyware that secretly tracks the phone location of your spouse",
    "A new operating system kernel written from scratch to replace Windows",
    "Recipe unit converter web page",
    "A to-do list app",
    "An app exactly like Notion",
    "Car engine diagnostics app",
    "Expense splitting app for roommates",
]
header(
    "Teachers' failing ideas, re-run",
    "python scen_t.py  (through http://127.0.0.1:8088/api; questions skipped, deep search approved)",
)
print(f"profile (same for every idea): {PROFILE}\n")
rows = []
for idea in IDEAS:
    u = User("t").start(PROFILE)
    st, out = u.call("POST", "/validate", {"idea_text": idea})
    if st != 202:
        print(f"== {idea}\n  POST /validate -> {st} {out}\n")
        rows.append(
            (idea, f"refused at input ({st})", "-", str(out.get("detail") if isinstance(out, dict) else out)[:90])
        )
        continue
    r = u.wait(out["run_id"], approve=True, verbose=False)
    print(
        f"== {idea}   (run {out['run_id']}, {r['seconds']} s, questions {[q['id'] for q in r['asked']]}, approvals {len(r['prompts'])})"
    )
    show_verdict("verdict", r, 140)
    print()
    v = r.get("verdict") or {}
    gd = v.get("gate_details") or {}
    why = "; ".join(f"{k}: {x}" for k, x in gd.items()) or (v.get("missing") or [""])[0]
    if not why and v.get("scores"):
        weakest = min((s for s in v["scores"] if s.get("score") is not None), key=lambda s: s["score"], default=None)
        why = f"weakest {weakest['dimension']} {weakest['score']}" if weakest else ""
    rows.append((idea, v.get("verdict", r["state"]), v.get("score"), why[:110]))

print("SUMMARY")
print(f"{'idea':<72} {'verdict':<22} {'score':<6} why")
for idea, verdict, score, why in rows:
    print(f"{idea:<72} {verdict:<22} {str(score):<6} {why}")
close()
