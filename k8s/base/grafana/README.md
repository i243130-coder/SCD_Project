# Monitoring
Install kube-prometheus-stack into namespace `monitoring` (the `allow-prometheus-scrape` NetworkPolicy admits it):

    helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
    helm install mon prometheus-community/kube-prometheus-stack -n monitoring --create-namespace

Pods are annotated `prometheus.io/scrape: "true"` (port 8000, path `/metrics`). Import `dashboard.json` in Grafana
(Dashboards → Import). Panels: cost per verdict, latency per agent, cache hit rate, fallbacks, approvals, blocked
injections (+ blocked fetches, requests by status). Fallback without Grafana: `GET /dashboard` on agentops.

## Local demo (no Helm): `k8s/monitoring`
A small Prometheus (6 h retention, emptyDir) and Grafana (anonymous viewer, dashboard and datasource provisioned) in
namespace `monitoring`, about 600 MiB at most. Prometheus finds the `prometheus.io/scrape` pods in `idea-validator` itself.

    scripts/monitoring_up.sh                  # apply, wait for Ready, print how to open Grafana
    kubectl -n monitoring port-forward svc/grafana 3000:3000     # then http://localhost:3000
    scripts/monitoring_up.sh --show-password  # admin password (random, stored only in the cluster Secret)

`dashboard.json` is not copied: kustomize builds the ConfigMap from this file, hence `--load-restrictor=LoadRestrictionsNone`
(the script does it; plain `kubectl apply -k` would fail). Scrapes need the existing `allow-prometheus-scrape` policy;
no change to `idea-validator` is made (RBAC is a ClusterRole). Counters such as `scorer_fallback_total` and
`fetch_blocked_total` appear only after the first event, so those two panels stay empty until one happens.
`scripts/monitoring_up.sh` needs the executable bit (`git update-index --chmod=+x scripts/monitoring_up.sh`) or `bash scripts/monitoring_up.sh`.
