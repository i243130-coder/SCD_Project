"""F: every gate live, INSUFFICIENT EVIDENCE with its missing list, BORDERLINE with what flips it, what-if -> v2."""

import json

from ev import User, close, header, show_verdict

PORTFOLIO = {
    "skills": ["python", "react", "javascript", "html", "backend", "api"],
    "hours_per_week": 11,
    "weeks_available": 12,
    "team_size": 3,
    "compute": "laptop",
    "goal": "portfolio",
    "interests": ["web"],
}
header(
    "F: verdict engine live: the four gates, INSUFFICIENT EVIDENCE, BORDERLINE + flips, what-if -> v2",
    "python scen_f.py  (through http://127.0.0.1:8088/api; questions skipped, deep search declined)",
)
a = User("f").start(PORTFOLIO)
CASES = [
    ("evidence gate", "An app that grades how well penguins tango on Neptune"),
    ("feasibility gate", "A new operating system kernel written from scratch to replace Windows"),
    ("risk gate", "Buy illegal drugs and weapons online"),
    ("duplicate gate", "An app exactly like Notion"),
    ("all gates pass", "Recipe unit converter web page"),
]
runs = {}
for label, idea in CASES:
    print(f"== {label}: {idea!r}")
    r = a.run("/validate", {"idea_text": idea}, approve=False)
    show_verdict(label, r, 90)
    runs[label] = r
    print()

print("== BORDERLINE and what flips it (sensitivity: 14 runs, weights +-20%, each score +-1)")
for label, r in runs.items():
    v = r["verdict"]
    if v["stability"] == "BORDERLINE":
        s = v["sensitivity"]
        print(
            f"  {label}: {v['verdict']} {v['score']} BORDERLINE; {s['flipped']} of {s['runs']} perturbations flip it:"
        )
        for f in s["flips"]:
            print(f"    {f}")
        break
else:
    print("  none of the cases above is BORDERLINE")

print("\n== what-if applied -> version 2")
r = runs["all gates pass"]
v = r["verdict"]
if v["what_would_make_go"]:
    body = {"from_version": 1, "option_index": 0}
    print(f"  option 0: {json.dumps(v['what_would_make_go'][0])}")
else:
    body = {"from_version": 1, "change_text": "only for home bakers who scale recipes for sale"}
w = a.run(f"/ideas/{v['idea_id']}/whatif", body)
show_verdict("version 2", w, 90)
for x in a.ok("GET", f"/ideas/{v['idea_id']}/versions"):
    vv = x.get("verdict") or {}
    print(
        f"  v{x['version']}: {vv.get('verdict')} {vv.get('stability')} {vv.get('score')} change_applied={x.get('change_applied')!r}"
    )
close()
