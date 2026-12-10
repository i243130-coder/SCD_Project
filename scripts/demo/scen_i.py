"""I: pods Ready, one container per module, requests/limits + probes, HPA, usage."""

import json
import subprocess

from ev import header, sh

header("I: deployment state: pods Ready, one container per module, requests/limits, probes", "python scen_i.py")
sh(["kubectl", "-n", "idea-validator", "get", "pods", "-o", "wide"])
print()
out = subprocess.run(
    ["kubectl", "-n", "idea-validator", "get", "deploy,statefulset", "-o", "json"], capture_output=True, text=True
).stdout
items = json.loads(out)["items"]
print("$ kubectl -n idea-validator get deploy,statefulset -o json   (summarised)")
print(
    f"{'workload':<26}{'ready':<7}{'ctrs':<5}{'image':<38}{'req cpu/mem':<16}{'lim cpu/mem':<16}{'readiness':<22}{'liveness':<22}strategy"
)
for it in items:
    spec = it["spec"]["template"]["spec"]
    cs = spec["containers"]
    c = cs[0]
    res = c.get("resources", {})
    rq, lm = res.get("requests", {}), res.get("limits", {})

    def probe(p):
        if not p:
            return "-"
        h = p.get("httpGet") or {}
        return f"{h.get('path') or ('tcp' if p.get('tcpSocket') else 'exec')} p={p.get('periodSeconds', 10)}s"

    st = it["status"]
    strat = it["spec"].get("strategy", {})
    s = strat.get("type", it["spec"].get("updateStrategy", {}).get("type", ""))
    if strat.get("rollingUpdate"):
        s += (
            f" maxUnav={strat['rollingUpdate'].get('maxUnavailable')} maxSurge={strat['rollingUpdate'].get('maxSurge')}"
        )
    print(
        f"{it['kind'][0]}/{it['metadata']['name']:<24}{str(st.get('readyReplicas', 0)) + '/' + str(it['spec'].get('replicas')):<7}"
        f"{len(cs):<5}{c['image'][-37:]:<38}{rq.get('cpu', '-') + '/' + rq.get('memory', '-'):<16}"
        f"{lm.get('cpu', '-') + '/' + lm.get('memory', '-'):<16}{probe(c.get('readinessProbe')):<22}{probe(c.get('livenessProbe')):<22}{s}"
    )
print()
sh(["kubectl", "-n", "idea-validator", "get", "hpa"])
sh(["kubectl", "-n", "idea-validator", "get", "cronjobs"])
sh(["kubectl", "-n", "idea-validator", "top", "pods"])
sh(["kubectl", "-n", "idea-validator", "get", "networkpolicy"])
