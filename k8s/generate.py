"""Generates k8s/base/*.yaml (committed). Re-run after changing a module list:  python k8s/generate.py
Every workload: probes, requests/limits (from `kubectl top`, docs/report/resources.md),
non-root + read-only root FS, pinned image `registry/<module>:<sha>` (set by scripts/deploy.sh), RollingUpdate
maxUnavailable 0 / maxSurge 1, envFrom ConfigMaps/Secrets, no localhost."""

from __future__ import annotations

from pathlib import Path

import yaml

NS = "idea-validator"
BASE = Path(__file__).parent / "base"
TAG = "set-by-deploy"

# name: (replicas, extra env, volumes, resources override, tier)
SERVICES: dict[str, dict] = {
    "gateway": {"replicas": 2, "tier": "edge"},
    "profile": {},
    "orchestrator": {
        "cm": ["budgets"],
        "res": ({"cpu": "100m", "memory": "96Mi"}, {"cpu": "1", "memory": "256Mi"}),
    },
    # memory: the YC file is sanitised in one piece
    "tools": {
        "cm": ["tools-allowlist", "model-config"],
        "res": ({"cpu": "50m", "memory": "96Mi"}, {"cpu": "500m", "memory": "512Mi"}),
    },
    "scouts": {"raw": True},  # on-demand scouting (POST /scout); the scheduled scouts are CronJobs
    "kb": {"data": True, "res": ({"cpu": "100m", "memory": "256Mi"}, {"cpu": "1", "memory": "512Mi"})},
    # clustering the full card set (TF-IDF + SVD + KMeans) needs far more memory than serving requests
    "analyst": {"data": True, "res": ({"cpu": "100m", "memory": "512Mi"}, {"cpu": "1", "memory": "1Gi"})},
    "ideation": {},
    "validators": {},
    # measured with the rule backend (40 Mi); raise the request to 2Gi when SCORER_BACKEND=gguf loads the model
    "scorer": {"res": ({"cpu": "100m", "memory": "256Mi"}, {"cpu": "2", "memory": "3Gi"}), "model": True},
    "verdict": {"replicas": 2, "cm": ["verdict-config"]},
    "critic": {},
    "agentops": {"traces": True},
    "ui": {"tier": "ui", "port": 8080, "probe": "/"},
}

# The fine-tuned model's release asset and its sha256 (both public). Fill in and re-run this file after training.
MODEL = {"MODEL_URL": "", "MODEL_SHA256": ""}

# Which keys of the Secret `app-secrets` each workload gets, as {env name: key}. Nothing else reaches the container.
# The provider's LLM key stays in M5; the LLM callers authenticate to M5's proxy with the internal token.
TOKEN = {"INTERNAL_TOKEN": "INTERNAL_TOKEN"}
DB = {"POSTGRES_PASSWORD": "POSTGRES_PASSWORD"}
LLM_CALLER = TOKEN | {"HOSTED_MODEL": "HOSTED_MODEL"}
SECRET_KEYS: dict[str, dict[str, str]] = {
    "ui": {},
    "gateway": TOKEN | {"JWT_SECRET": "JWT_SECRET"},
    "profile": TOKEN | DB,
    "kb": TOKEN | DB,
    "tools": TOKEN | {k: k for k in ("LLM_API_KEY", "HOSTED_MODEL", "GITHUB_TOKEN", "PRODUCTHUNT_TOKEN")},
    "ideation": LLM_CALLER,
    "scorer": LLM_CALLER,
    "critic": LLM_CALLER,
}
REQUIRED = {"INTERNAL_TOKEN", "JWT_SECRET", "POSTGRES_PASSWORD"}


def secret_env(keys: dict[str, str]) -> list[dict]:
    return [
        {
            "name": env,
            "valueFrom": {"secretKeyRef": {"name": "app-secrets", "key": k, "optional": k not in REQUIRED}},
        }
        for env, k in keys.items()
    ]


def dump(name: str, docs: list[dict]) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    (BASE / name).write_text("---\n".join(yaml.safe_dump(d, sort_keys=False) for d in docs))


def security() -> dict:
    return {
        "runAsNonRoot": True,
        "runAsUser": 10001,
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }


def container(name: str, cfg: dict) -> dict:
    port = cfg.get("port", 8000)
    req, lim = cfg.get("res", ({"cpu": "50m", "memory": "96Mi"}, {"cpu": "500m", "memory": "256Mi"}))
    env_from = [
        {"configMapRef": {"name": "service-urls"}},
        {"configMapRef": {"name": "common-config"}},
    ]
    env_from += [{"configMapRef": {"name": c}} for c in cfg.get("cm", []) if c != "verdict-config" and c != "budgets"]
    mounts = [{"name": "tmp", "mountPath": "/tmp"}]
    if "verdict-config" in cfg.get("cm", []):
        mounts.append({"name": "verdict-config", "mountPath": "/config/verdict.yaml", "subPath": "verdict.yaml"})
    if "budgets" in cfg.get("cm", []):
        mounts.append({"name": "budgets", "mountPath": "/config/budgets.yaml", "subPath": "budgets.yaml"})
    if cfg.get("data"):
        mounts.append({"name": "snapshot", "mountPath": "/data/snapshot", "readOnly": True})
    if cfg.get("raw"):
        mounts.append({"name": "raw", "mountPath": "/data/raw"})
    if cfg.get("traces"):
        mounts.append({"name": "traces", "mountPath": "/traces"})
    if cfg.get("model"):
        mounts.append({"name": "models", "mountPath": "/models", "readOnly": True})
    probe = cfg.get("probe")
    c = {
        "name": name,
        "image": f"registry/{name}:{TAG}",
        "ports": [{"containerPort": port}],
        "envFrom": env_from,
        "readinessProbe": {"httpGet": {"path": probe or "/ready", "port": port}, "periodSeconds": 10},
        "livenessProbe": {
            "httpGet": {"path": probe or "/health", "port": port},
            "periodSeconds": 20,
            "initialDelaySeconds": 10,
        },
        "resources": {"requests": req, "limits": lim},
        "securityContext": security(),
        "volumeMounts": mounts,
    }
    if name == "ui":
        c["env"] = [{"name": "API_BASE_URL", "value": "/api"}]
        c["securityContext"]["runAsUser"] = 101
        c["volumeMounts"] = [
            {"name": "tmp", "mountPath": "/tmp"},
            {"name": "nginx-conf", "mountPath": "/usr/share/nginx/html/runtime"},
        ]
    if name == "gateway":
        # Only ingress-nginx and the UI can reach this pod (NetworkPolicy) and nginx overwrites X-Forwarded-For, so it is
        # safe to trust it. Without it every user shares the ingress pod's IP, and so one login rate limit.
        c["env"] = [{"name": "FORWARDED_ALLOW_IPS", "value": "*"}]
    if name == "analyst":
        # one CPU: without this the maths library starts a thread per host core and they throttle each other
        c["env"] = [{"name": "OMP_NUM_THREADS", "value": "1"}, {"name": "OPENBLAS_NUM_THREADS", "value": "1"}]
    if name == "scorer":
        c["env"] = [{"name": "SCORER_BACKEND", "value": "rule"}, {"name": "MODEL_PATH", "value": "/models/scorer.gguf"}]
    keys = SECRET_KEYS.get(name, TOKEN)
    if keys is LLM_CALLER:
        c["env"] = [*c.get("env", []), {"name": "LLM_BASE_URL", "value": "http://tools:8000/llm/v1"}]
    if keys:
        c["env"] = [*c.get("env", []), *secret_env(keys)]
    return c


def volumes(cfg: dict, name: str) -> list[dict]:
    v = [{"name": "tmp", "emptyDir": {}}]
    if "verdict-config" in cfg.get("cm", []):
        v.append({"name": "verdict-config", "configMap": {"name": "verdict-config"}})
    if "budgets" in cfg.get("cm", []):
        v.append({"name": "budgets", "configMap": {"name": "budgets"}})
    if cfg.get("data"):
        v.append({"name": "snapshot", "persistentVolumeClaim": {"claimName": "card-snapshot"}})
    if cfg.get("raw"):
        v.append({"name": "raw", "persistentVolumeClaim": {"claimName": "scout-raw"}})
    if cfg.get("traces"):
        v.append({"name": "traces", "persistentVolumeClaim": {"claimName": "agentops-traces"}})
    if cfg.get("model"):
        v.append({"name": "models", "persistentVolumeClaim": {"claimName": "scorer-models"}})
    if name == "ui":
        v.append({"name": "nginx-conf", "emptyDir": {}})
    return v


def deployment(name: str, cfg: dict) -> list[dict]:
    labels = {"app": name, "tier": cfg.get("tier", "internal")}
    dep = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": NS, "labels": labels},
        "spec": {
            "replicas": cfg.get("replicas", 1),
            # orchestrator: Recreate, so the old pod has stopped before the new one resumes its unfinished runs
            # (a rolling update would briefly run both and execute a resumed run twice)
            "strategy": {"type": "Recreate"}
            if name == "orchestrator"
            else {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}},
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {
                    "labels": labels,
                    "annotations": {"prometheus.io/scrape": "true", "prometheus.io/port": str(cfg.get("port", 8000))},
                },
                "spec": {
                    "automountServiceAccountToken": False,
                    "containers": [container(name, cfg)],
                    "volumes": volumes(cfg, name),
                },
            },
        },
    }
    svc = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "namespace": NS},
        "spec": {
            "selector": {"app": name},
            "ports": [{"port": cfg.get("port", 8000) if name != "ui" else 80, "targetPort": cfg.get("port", 8000)}],
        },
    }
    return [dep, svc]


def statefulset(
    name: str,
    image: str,
    port: int,
    env: list[dict],
    mount: str,
    size: str,
    args: list[str] | None = None,
    probe: dict | None = None,
    user: int = 999,
) -> list[dict]:
    c = {
        "name": name,
        "image": image,
        "ports": [{"containerPort": port}],
        "env": env,
        "volumeMounts": [{"name": "data", "mountPath": mount}],
        "resources": {"requests": {"cpu": "100m", "memory": "320Mi"}, "limits": {"cpu": "2", "memory": "1Gi"}},
        "securityContext": {"runAsNonRoot": True, "runAsUser": user, "allowPrivilegeEscalation": False},
    }
    if args:
        c["args"] = args
    if probe:
        c["readinessProbe"] = probe
        c["livenessProbe"] = probe
    ss = {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": name, "namespace": NS},
        "spec": {
            "serviceName": name,
            "replicas": 1,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name, "tier": "data"}},
                "spec": {"securityContext": {"fsGroup": user}, "containers": [c]},
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": "data"},
                    "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": size}}},
                }
            ],
        },
    }
    svc = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "namespace": NS},
        "spec": {"clusterIP": "None", "selector": {"app": name}, "ports": [{"port": port}]},
    }
    return [ss, svc]


def job_spec(
    name: str,
    image: str,
    args: list[str],
    app: str,
    mounts: list[dict] | None = None,
    vols: list[dict] | None = None,
    env_from: bool = True,
    keys: dict[str, str] | None = None,
) -> dict:
    c = {
        "name": name,
        "image": f"registry/{image}:{TAG}",
        "args": args,
        "envFrom": [
            {"configMapRef": {"name": "service-urls"}},
            {"configMapRef": {"name": "common-config"}},
        ]
        if env_from
        else [],
        "env": secret_env(keys or {}),
        "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"cpu": "500m", "memory": "512Mi"}},
        "securityContext": security(),
        "volumeMounts": [{"name": "tmp", "mountPath": "/tmp"}, *(mounts or [])],
    }
    return {
        "metadata": {"labels": {"app": app, "tier": "internal"}},
        "spec": {
            "restartPolicy": "OnFailure",
            "containers": [c],
            "volumes": [{"name": "tmp", "emptyDir": {}}, *(vols or [])],
        },
    }


def main() -> None:
    (BASE / "files").mkdir(parents=True, exist_ok=True)
    for f in ("verdict.yaml", "budgets.yaml"):  # kustomize cannot read outside k8s/; CI checks these copies are in sync
        (BASE / "files" / f).write_text((Path(__file__).parents[1] / "config" / f).read_text())
    dump("namespace.yaml", [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NS}}])
    urls = {f"{k.upper()}_URL": f"http://{k}:8000" for k in SERVICES if k not in ("ui",)}
    urls |= {
        "REDIS_URL": "redis://redis:6379/0",
        "QDRANT_URL": "http://qdrant:6333",
        "POSTGRES_HOST": "postgres",
        "GATEWAY_URL": "http://gateway:8000",
    }
    dump(
        "configmaps.yaml",
        [
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "service-urls", "namespace": NS},
                "data": urls,
            },
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "common-config", "namespace": NS},
                "data": {
                    "ENV": "test",
                    "LOG_LEVEL": "INFO",
                    "LLM_MODE": "live",
                    "POSTGRES_DB": "ideas",
                    "POSTGRES_USER": "ideas",
                    "POSTGRES_PORT": "5432",
                    "KB_SNAPSHOT": "/data/snapshot/cards.jsonl.gz",
                    "KB_BACKEND": "postgres",
                    "TRACE_DIR": "/traces",
                    "DRIFT_DIR": "/traces/drift",
                    "UI_ORIGIN": "",
                    "BUDGET_MAX_PAGES": "30",
                },
            },
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "tools-allowlist", "namespace": NS},
                "data": {
                    "ALLOWED_DOMAINS": "hacker-news.firebaseio.com,hn.algolia.com,api.github.com,api.producthunt.com,"
                    "yc-oss.github.io,oauth.reddit.com,www.reddit.com",
                    # hosted model behind M5's /llm proxy (Groq free tier, decision record 0005)
                    "LLM_UPSTREAM_URL": "https://api.groq.com/openai/v1",
                },
            },
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "model-config", "namespace": NS},
                "data": MODEL,
            },
        ],
    )
    dump(
        "secrets.example.yaml",
        [
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "app-secrets", "namespace": NS},
                "type": "Opaque",
                "stringData": {
                    # non-secret defaults for the Groq free tier (decision record 0005); the key itself stays CHANGE_ME
                    **{"HOSTED_MODEL": "openai/gpt-oss-20b"},
                    **{
                        k: "CHANGE_ME"
                        for k in (
                            "POSTGRES_PASSWORD",
                            "JWT_SECRET",
                            "INTERNAL_TOKEN",
                            "LLM_API_KEY",
                            "GITHUB_TOKEN",
                            "PRODUCTHUNT_TOKEN",
                        )
                    },
                },
            }
        ],
    )
    docs: list[dict] = []
    for n, cfg in SERVICES.items():
        docs += deployment(n, cfg)
    dump("deployments.yaml", docs)
    pw = {
        "name": "POSTGRES_PASSWORD",
        "valueFrom": {"secretKeyRef": {"name": "app-secrets", "key": "POSTGRES_PASSWORD"}},
    }
    dump(
        "statefulsets.yaml",
        [
            *statefulset(
                "postgres",
                "postgres:16.4-alpine",
                5432,
                [
                    {"name": "POSTGRES_DB", "value": "ideas"},
                    {"name": "POSTGRES_USER", "value": "ideas"},
                    pw,
                    {"name": "PGDATA", "value": "/var/lib/postgresql/data/pgdata"},
                ],
                "/var/lib/postgresql/data",
                "2Gi",
                probe={"exec": {"command": ["pg_isready", "-U", "ideas"]}, "periodSeconds": 10},
                user=70,
            ),
            *statefulset(
                "redis",
                "redis:7.4.1-alpine",
                6379,
                [],
                "/data",
                "1Gi",
                probe={"exec": {"command": ["redis-cli", "ping"]}, "periodSeconds": 10},
            ),
            *statefulset(
                "qdrant",
                "qdrant/qdrant:v1.12.4",
                6333,
                [
                    # the image's default directory is not writable for a non-root user
                    {"name": "QDRANT__STORAGE__SNAPSHOTS_PATH", "value": "/qdrant/storage/snapshots"},
                    {"name": "QDRANT__STORAGE__TEMP_PATH", "value": "/qdrant/storage/tmp"},
                ],
                "/qdrant/storage",
                "2Gi",
                probe={"httpGet": {"path": "/readyz", "port": 6333}, "periodSeconds": 10},
                user=1000,
            ),
        ],
    )
    pvc = lambda n, s, mode="ReadWriteOnce": {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",  # noqa: E731
        "metadata": {"name": n, "namespace": NS},
        "spec": {"accessModes": [mode], "resources": {"requests": {"storage": s}}},
    }
    dump(
        "pvcs.yaml",
        [
            pvc("agentops-traces", "1Gi"),
            pvc("card-snapshot", "1Gi"),
            pvc("scout-raw", "1Gi"),
            pvc("scorer-models", "3Gi"),
        ],
    )
    raw_m = [{"name": "raw", "mountPath": "/data/raw"}]
    raw_v = [{"name": "raw", "persistentVolumeClaim": {"claimName": "scout-raw"}}]
    snap_m = [{"name": "snapshot", "mountPath": "/data/snapshot"}]
    snap_v = [{"name": "snapshot", "persistentVolumeClaim": {"claimName": "card-snapshot"}}]
    crons = []
    for src, sched in (
        ("hn", "0 */6 * * *"),
        ("github", "30 1 * * *"),
        ("producthunt", "0 2 * * *"),
        ("yc", "0 3 * * 0"),
    ):
        crons.append(
            {
                "apiVersion": "batch/v1",
                "kind": "CronJob",
                "metadata": {"name": f"scout-{src}", "namespace": NS},
                "spec": {
                    "schedule": sched,
                    "concurrencyPolicy": "Forbid",
                    "jobTemplate": {
                        "spec": {
                            "template": job_spec(
                                "scout",
                                "scouts",
                                ["python", "-m", "src.main", "--source", src],
                                "scout-job",
                                raw_m,
                                raw_v,
                                keys=TOKEN,
                            )
                        }
                    },
                },
            }
        )
    # ingestion = two steps in one pod: merge the raw items into the card snapshot (init container), then write the
    # snapshot to Postgres + Qdrant and refresh the KB, the analyst and the drift report (kb image, src/publish.py)
    ingest_pod = job_spec(
        "ingestion", "ingestion", ["python", "-m", "src.ingest"], "ingestion", raw_m + snap_m, raw_v + snap_v
    )
    publish_pod = job_spec(
        "publish", "kb", ["python", "-m", "src.publish"], "ingestion", snap_m, snap_v, keys=TOKEN | DB
    )
    load_job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "publish-snapshot", "namespace": NS},
        "spec": {"backoffLimit": 3, "ttlSecondsAfterFinished": 86400, "template": publish_pod},
    }
    copy_pod = {"apiVersion": "v1", "kind": "Pod"} | job_spec(
        "copy", "kb", ["sleep", "3600"], "snapshot-copy", snap_m, snap_v, env_from=False
    )
    copy_pod["metadata"] |= {"name": "snapshot-copy", "namespace": NS}  # used and deleted by scripts/load_snapshot.sh
    ingest_pod["spec"]["initContainers"] = ingest_pod["spec"]["containers"]
    ingest_pod["spec"]["containers"] = publish_pod["spec"]["containers"]
    crons.append(
        {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "metadata": {"name": "ingestion", "namespace": NS},
            "spec": {
                "schedule": "0 4 * * *",
                "concurrencyPolicy": "Forbid",
                "jobTemplate": {"spec": {"template": ingest_pod}},
            },
        }
    )
    dump("cronjobs.yaml", crons)
    (BASE / "jobs").mkdir(exist_ok=True)
    (BASE / "jobs" / "snapshot-copy-pod.yaml").write_text(yaml.safe_dump(copy_pod, sort_keys=False))
    (BASE / "jobs" / "publish-snapshot-job.yaml").write_text(yaml.safe_dump(load_job, sort_keys=False))
    eval_pod = job_spec("eval", "evaluation", ["python", "-m", "src.harness"], "evaluation")
    eval_pod["spec"]["restartPolicy"] = "Never"  # OnFailure deletes the failed pod, and its log with it
    (BASE / "jobs" / "eval-job.yaml").write_text(
        yaml.safe_dump(
            {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {"name": "eval-job", "namespace": NS},
                "spec": {
                    "backoffLimit": 0,
                    "ttlSecondsAfterFinished": 86400,
                    "template": eval_pod,
                },
            },
            sort_keys=False,
        )
    )
    imp = job_spec(
        "model-import",
        "evaluation",
        ["python", "-m", "src.model_import"],
        "model-import",
        [{"name": "models", "mountPath": "/models"}],
        [{"name": "models", "persistentVolumeClaim": {"claimName": "scorer-models"}}],
        keys=TOKEN,
    )
    imp["spec"]["containers"][0]["envFrom"].append({"configMapRef": {"name": "model-config"}})
    (BASE / "jobs" / "model-import-job.yaml").write_text(
        yaml.safe_dump(
            {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {"name": "model-import", "namespace": NS},
                "spec": {"backoffLimit": 1, "template": imp},
            },
            sort_keys=False,
        )
    )
    dump(
        "ingress.yaml",
        [
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "Ingress",
                "metadata": {
                    "name": "idea-validator",
                    "namespace": NS,
                    "annotations": {
                        "nginx.ingress.kubernetes.io/use-regex": "true",
                        "nginx.ingress.kubernetes.io/rewrite-target": "/$2",
                    },
                },
                "spec": {
                    "ingressClassName": "nginx",
                    "rules": [
                        {
                            "http": {
                                "paths": [
                                    {
                                        "path": "/api(/|$)(.*)",
                                        "pathType": "ImplementationSpecific",
                                        "backend": {"service": {"name": "gateway", "port": {"number": 8000}}},
                                    },
                                    {
                                        "path": "/()(.*)",
                                        "pathType": "ImplementationSpecific",
                                        "backend": {"service": {"name": "ui", "port": {"number": 80}}},
                                    },
                                ]
                            }
                        }
                    ],
                },
            }
        ],
    )
    dump(
        "hpa.yaml",
        [
            {
                "apiVersion": "autoscaling/v2",
                "kind": "HorizontalPodAutoscaler",
                "metadata": {"name": "gateway", "namespace": NS},
                "spec": {
                    "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "gateway"},
                    "minReplicas": 2,
                    "maxReplicas": 5,
                    "metrics": [
                        {
                            "type": "Resource",
                            "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}},
                        }
                    ],
                },
            }
        ],
    )
    np = lambda n, spec: {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",  # noqa: E731
        "metadata": {"name": n, "namespace": NS},
        "spec": spec,
    }
    not_ui = {"matchExpressions": [{"key": "tier", "operator": "NotIn", "values": ["ui"]}]}
    (BASE / "networkpolicies").mkdir(exist_ok=True)
    pols = {
        "default-deny.yaml": np("default-deny", {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}),
        "allow-dns.yaml": np(
            "allow-dns",
            {
                "podSelector": {},
                "policyTypes": ["Egress"],
                "egress": [
                    {
                        "to": [
                            {
                                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                            }
                        ],
                        "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
                    }
                ],
            },
        ),
        "allow-intra-namespace.yaml": np(
            "allow-intra-namespace",
            {
                "podSelector": not_ui,
                "policyTypes": ["Egress", "Ingress"],
                "egress": [{"to": [{"podSelector": not_ui}]}],
                "ingress": [
                    {
                        "from": [
                            {"podSelector": {"matchLabels": {"tier": "internal"}}},
                            {"podSelector": {"matchLabels": {"tier": "edge"}}},
                            {"podSelector": {"matchLabels": {"tier": "data"}}},
                        ]
                    }
                ],
            },
        ),
        "allow-ui-to-gateway.yaml": np(
            "allow-ui-to-gateway",
            {
                "podSelector": {"matchLabels": {"tier": "ui"}},
                "policyTypes": ["Egress", "Ingress"],
                "egress": [{"to": [{"podSelector": {"matchLabels": {"app": "gateway"}}}], "ports": [{"port": 8000}]}],
                "ingress": [
                    {"from": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "ingress-nginx"}}}]}
                ],
            },
        ),
        "allow-ingress-to-gateway.yaml": np(
            "allow-ingress-to-gateway",
            {
                "podSelector": {"matchLabels": {"app": "gateway"}},
                "policyTypes": ["Ingress"],
                "ingress": [
                    {
                        "from": [
                            {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "ingress-nginx"}}},
                            {"podSelector": {"matchLabels": {"tier": "ui"}}},
                        ]
                    }
                ],
            },
        ),
        "allow-tools-internet.yaml": np(
            "allow-tools-internet",
            {
                "podSelector": {"matchLabels": {"app": "tools"}},
                "policyTypes": ["Egress"],
                "egress": [
                    {
                        "to": [
                            {
                                "ipBlock": {
                                    "cidr": "0.0.0.0/0",
                                    "except": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
                                }
                            }
                        ],
                        "ports": [{"protocol": "TCP", "port": 443}],
                    }
                ],
            },
        ),
        "allow-prometheus-scrape.yaml": np(
            "allow-prometheus-scrape",
            {
                "podSelector": {},
                "policyTypes": ["Ingress"],
                "ingress": [
                    {"from": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "monitoring"}}}]}
                ],
            },
        ),
    }
    for old in (BASE / "networkpolicies").glob("*.yaml"):
        if old.name not in pols:
            old.unlink()
    for f, d in pols.items():
        (BASE / "networkpolicies" / f).write_text(yaml.safe_dump(d, sort_keys=False))
    resources = [
        "namespace.yaml",
        "configmaps.yaml",
        "deployments.yaml",
        "statefulsets.yaml",
        "pvcs.yaml",
        "cronjobs.yaml",
        "ingress.yaml",
        "hpa.yaml",
        *[f"networkpolicies/{f}" for f in pols],
    ]
    (BASE / "kustomization.yaml").write_text(
        yaml.safe_dump(
            {
                "apiVersion": "kustomize.config.k8s.io/v1beta1",
                "kind": "Kustomization",
                "namespace": NS,
                "resources": resources,
                "configMapGenerator": [
                    {"name": "verdict-config", "files": ["verdict.yaml=files/verdict.yaml"]},
                    {"name": "budgets", "files": ["budgets.yaml=files/budgets.yaml"]},
                ],
                "generatorOptions": {"disableNameSuffixHash": True},
            },
            sort_keys=False,
        )
    )
    ov = Path(__file__).parent / "overlays" / "test"
    ov.mkdir(parents=True, exist_ok=True)
    mods = [*SERVICES, "ingestion", "evaluation"]
    (ov / "kustomization.yaml").write_text(
        yaml.safe_dump(
            {
                "apiVersion": "kustomize.config.k8s.io/v1beta1",
                "kind": "Kustomization",
                "resources": ["../../base"],
                "images": [{"name": f"registry/{m}", "newName": f"localhost:5001/{m}", "newTag": "dev"} for m in mods],
            },
            sort_keys=False,
        )
    )


if __name__ == "__main__":
    main()
