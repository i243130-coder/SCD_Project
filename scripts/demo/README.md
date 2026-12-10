# Demo scenario scripts

Each script prints one rubric section's live checks against the running cluster; their output is saved in
`docs/report/evidence/` (for example `python scripts/demo/scen_c.py > docs/report/evidence/C-scouts-m5.txt`).

| Script | Rubric section |
|---|---|
| `scen_a.py` | A: profile, gateway, live view, history, cache |
| `scen_b.py` | B: Discover, clarify, scorers, budget, what-if |
| `scen_c.py` | C: scouts, M5 allow-list, robots.txt, sanitiser, cache, rate limit |
| `scen_d.py` | D: knowledge base, search filters, niches, gaps |
| `scen_f.py` | F: verdict gates, worked example, what-if |
| `scen_g.py` | G: challenge, claim check, injection |
| `scen_h.py` | H: trace, budget, registry, drift |
| `scen_i.py` | I: pods, resources, probes |
| `scen_t.py` | the teachers' test ideas (`teacher-ideas.txt`) |
| `load.py` | load test for the HPA (`resources-hpa.txt`) |

Requirements: the cluster from `scripts/cluster_up.sh`, the app at http://127.0.0.1:8088 (the ingress), and
`kubectl` with context `kind-iv`. `ev.py` holds the shared helpers; internal calls use `kubectl port-forward` and
read the internal token from the Kubernetes Secret without printing it. Accounts are throwaway `example.com` users.
Run with the host Python 3 standard library (no packages needed): `cd scripts/demo && python scen_a.py`.
