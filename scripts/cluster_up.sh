#!/usr/bin/env bash
# Create the local test cluster from nothing: registry, kind, Calico, ingress-nginx, metrics-server, namespace, secret.
# Safe to re-run: existing pieces are kept. Secret values are random and exist only inside the cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=iv
NS=idea-validator
export MSYS_NO_PATHCONV=1 # Git Bash must not rewrite container paths
if ! docker inspect kind-registry >/dev/null 2>&1; then
  docker run -d --restart=always -p 127.0.0.1:5001:5000 --network bridge --name kind-registry registry:2
fi
if ! kind get clusters 2>/dev/null | grep -qx "$NAME"; then
  kind create cluster --name "$NAME" --config k8s/kind-config.yaml
fi
kubectl config use-context "kind-$NAME"
docker network connect kind kind-registry 2>/dev/null || true
docker exec -i "$NAME-control-plane" sh -c \
  'mkdir -p /etc/containerd/certs.d/localhost:5001 && cat > /etc/containerd/certs.d/localhost:5001/hosts.toml' <<'TOML'
[host."http://kind-registry:5000"]
TOML
kubectl apply -f https://raw.githubusercontent.com/projectcalico/calico/v3.29.1/manifests/calico.yaml
kubectl -n kube-system rollout status ds/calico-node --timeout=3600s
kubectl wait --for=condition=Ready nodes --all --timeout=600s
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.12.0/deploy/static/provider/kind/deploy.yaml
# "wait", not "rollout status": the latter gives up after the 10-minute progress deadline on a slow image pull
kubectl -n ingress-nginx wait --for=jsonpath='{.status.readyReplicas}'=1 deploy/ingress-nginx-controller --timeout=3600s
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.7.2/components.yaml
# kind's kubelet certificate is self-signed
if ! kubectl -n kube-system get deploy metrics-server -o jsonpath='{.spec.template.spec.containers[0].args}' | grep -q insecure; then
  kubectl -n kube-system patch deploy metrics-server --type=json \
    -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
fi
kubectl -n kube-system wait --for=jsonpath='{.status.readyReplicas}'=1 deploy/metrics-server --timeout=3600s
kubectl apply -f k8s/base/namespace.yaml
if ! kubectl -n "$NS" get secret app-secrets >/dev/null 2>&1; then
  # Optional keys, read only by M5 (HOSTED_MODEL also switches M8, M10 and M12 from rules to the model). Add them with
  # `kubectl -n idea-validator edit secret app-secrets`: LLM_API_KEY, HOSTED_MODEL, GITHUB_TOKEN, PRODUCTHUNT_TOKEN;
  # then `kubectl -n idea-validator rollout restart deploy/tools deploy/ideation deploy/scorer deploy/critic`.
  kubectl -n "$NS" create secret generic app-secrets \
    --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
    --from-literal=JWT_SECRET="$(openssl rand -hex 32)" \
    --from-literal=INTERNAL_TOKEN="$(openssl rand -hex 32)"
fi
echo "cluster ready"
