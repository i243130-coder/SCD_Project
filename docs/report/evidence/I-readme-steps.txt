# I: README fresh-cluster steps (section 'Kubernetes (kind + Calico)') followed as far as feasible on this machine
# Code: branch feat/finish-agent-tasks (HEAD 5654220; its services are identical to 5235b0e) + the uncommitted bug fixes listed in the report, built and deployed by Jenkins from the throwaway clone iv-jenkins-src (final image tag 9645f4e). Produced by scripts kept outside the repo; output is unedited.
# date: 2026-12-09 19:28:41 +0500   image tag: 9645f4e   No LLM key on this machine: rule/template backends.
# Skipped or done another way, and why:
#  - kind create cluster: the cluster kind-iv already exists (cluster_up.sh keeps existing pieces; it ran below).
#    Deleting and recreating it was not done: the Docker VM is shared with other projects' containers.
#  - first_data.sh / SNAPSHOT=...: the knowledge base already holds the collected cards; deploy below runs without SNAPSHOT
#    (README: 'first start or new cards only').
#  - build_images.sh + push_images.sh: done by Jenkins (build 15 for 9645f4e, see I-jenkins-green.txt), one image at a time.
#  - jenkins_up.sh: Jenkins already runs on http://localhost:8081 (container iv-jenkins).
#  - venv + npm UI tests (Tests section): run in the iv-test:full container instead (checks.txt).

$ bash scripts/cluster_up.sh
Switched to context "kind-iv".
poddisruptionbudget.policy/calico-kube-controllers configured
serviceaccount/calico-kube-controllers unchanged
serviceaccount/calico-node unchanged
serviceaccount/calico-cni-plugin unchanged
configmap/calico-config unchanged
customresourcedefinition.apiextensions.k8s.io/bgpconfigurations.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/bgpfilters.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/bgppeers.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/blockaffinities.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/caliconodestatuses.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/clusterinformations.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/felixconfigurations.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/globalnetworkpolicies.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/globalnetworksets.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/hostendpoints.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/ipamblocks.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/ipamconfigs.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/ipamhandles.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/ippools.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/ipreservations.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/kubecontrollersconfigurations.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/networkpolicies.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/networksets.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/tiers.crd.projectcalico.org configured
customresourcedefinition.apiextensions.k8s.io/adminnetworkpolicies.policy.networking.k8s.io configured
clusterrole.rbac.authorization.k8s.io/calico-kube-controllers unchanged
clusterrole.rbac.authorization.k8s.io/calico-node unchanged
clusterrole.rbac.authorization.k8s.io/calico-cni-plugin unchanged
clusterrolebinding.rbac.authorization.k8s.io/calico-kube-controllers unchanged
clusterrolebinding.rbac.authorization.k8s.io/calico-node unchanged
clusterrolebinding.rbac.authorization.k8s.io/calico-cni-plugin unchanged
daemonset.apps/calico-node configured
deployment.apps/calico-kube-controllers unchanged
daemon set "calico-node" successfully rolled out
node/iv-control-plane condition met
namespace/ingress-nginx unchanged
serviceaccount/ingress-nginx unchanged
serviceaccount/ingress-nginx-admission unchanged
role.rbac.authorization.k8s.io/ingress-nginx unchanged
role.rbac.authorization.k8s.io/ingress-nginx-admission unchanged
clusterrole.rbac.authorization.k8s.io/ingress-nginx unchanged
clusterrole.rbac.authorization.k8s.io/ingress-nginx-admission unchanged
rolebinding.rbac.authorization.k8s.io/ingress-nginx unchanged
rolebinding.rbac.authorization.k8s.io/ingress-nginx-admission unchanged
clusterrolebinding.rbac.authorization.k8s.io/ingress-nginx unchanged
clusterrolebinding.rbac.authorization.k8s.io/ingress-nginx-admission unchanged
configmap/ingress-nginx-controller configured
service/ingress-nginx-controller unchanged
service/ingress-nginx-controller-admission unchanged
deployment.apps/ingress-nginx-controller configured
job.batch/ingress-nginx-admission-create unchanged
job.batch/ingress-nginx-admission-patch unchanged
ingressclass.networking.k8s.io/nginx unchanged
validatingwebhookconfiguration.admissionregistration.k8s.io/ingress-nginx-admission configured
deployment.apps/ingress-nginx-controller condition met
serviceaccount/metrics-server unchanged
clusterrole.rbac.authorization.k8s.io/system:aggregated-metrics-reader unchanged
clusterrole.rbac.authorization.k8s.io/system:metrics-server unchanged
rolebinding.rbac.authorization.k8s.io/metrics-server-auth-reader unchanged
clusterrolebinding.rbac.authorization.k8s.io/metrics-server:system:auth-delegator unchanged
clusterrolebinding.rbac.authorization.k8s.io/system:metrics-server unchanged
service/metrics-server unchanged
deployment.apps/metrics-server configured
apiservice.apiregistration.k8s.io/v1beta1.metrics.k8s.io unchanged
deployment.apps/metrics-server patched
deployment.apps/metrics-server condition met
namespace/idea-validator unchanged
cluster ready
[exit 0]

$ ./scripts/deploy.sh 9645f4e   (no SNAPSHOT; unchanged objects filtered from this listing)
statefulset.apps/postgres configured
statefulset.apps/qdrant configured
statefulset.apps/redis configured
cronjob.batch/ingestion configured
networkpolicy.networking.k8s.io/allow-ui-to-gateway configured
deployment "gateway" successfully rolled out
deployment "ui" successfully rolled out
deployment "profile" successfully rolled out
deployment "orchestrator" successfully rolled out
deployment "tools" successfully rolled out
deployment "scouts" successfully rolled out
deployment "kb" successfully rolled out
deployment "analyst" successfully rolled out
deployment "ideation" successfully rolled out
deployment "validators" successfully rolled out
deployment "scorer" successfully rolled out
deployment "verdict" successfully rolled out
deployment "critic" successfully rolled out
deployment "agentops" successfully rolled out
[exit 0]

$ PYTHONIOENCODING=utf-8 python scripts/e2e_test.py   (full output in e2e.txt)
  PASS  two versions in history
  PASS  compare has six rows
  PASS  another user cannot read it
10. trace, metrics, drift
  PASS  trace stored  [72464 bytes]
  PASS  gateway metrics
  PASS  drift report  [{'freshness': {'hackernews': {'cards': 12359, 'newest_fetched_at': '2026-12-09T14:21:08.121409+00:00', 'pct_last_30d': 100.0}, 'yc': {'cards': 672, 'newest_fetched_at': '2026-12-09T13:17:43.837780+00:00', 'pct_last_30d': 100.0}, 'github': {'cards': 5184, 'newest_fetched_at': '2026-12-09T13:42:46.547]
0 check(s) failed
[exit 0]

$ bash scripts/smoke_test.sh
ready: gateway
ready: profile
ready: orchestrator
ready: tools
ready: kb
ready: analyst
ready: ideation
ready: validators
ready: scorer
ready: verdict
ready: critic
ready: agentops
smoke ok: run_6274975c71
[exit 0]

$ bash scripts/mark_good.sh 9645f4e
configmap/last-good-release serverside-applied
last good release: 9645f4e
[exit 0]

$ ./scripts/netpol_test.sh   -> see C-netpol.txt (ends with 'NetworkPolicy test passed')

== final state

$ kubectl -n idea-validator get deploy
NAME           READY   UP-TO-DATE   AVAILABLE   AGE
agentops       1/1     1            1           23h
analyst        1/1     1            1           23h
critic         1/1     1            1           23h
gateway        2/2     2            2           23h
ideation       1/1     1            1           23h
kb             1/1     1            1           23h
orchestrator   1/1     1            1           23h
profile        1/1     1            1           23h
scorer         1/1     1            1           23h
scouts         1/1     1            1           23h
tools          1/1     1            1           23h
ui             1/1     1            1           23h
validators     1/1     1            1           23h
verdict        2/2     2            2           23h
[exit 0]
