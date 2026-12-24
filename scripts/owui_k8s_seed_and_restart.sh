#!/usr/bin/env bash
# Run the Open WebUI config-seed Job AND the mandatory follow-up rollout-restart
# as one step. OWUI caches its config (incl. the seeded snflwr-api proxy bearer)
# at boot, so it must be restarted after the seed — this wrapper makes that
# impossible to forget. No in-cluster RBAC is granted; the operator's own
# kubeconfig drives the restart.
#
# scripts/k8s_deploy.sh calls this. Run it by hand after changing INTERNAL_API_KEY.
#
# Usage: scripts/owui_k8s_seed_and_restart.sh
set -euo pipefail

NS=snflwr-ai
JOBS="$(cd "$(dirname "$0")/.." && pwd)/enterprise/k8s/jobs"

echo "==> Seeding Open WebUI proxy-bearer config (namespace: ${NS})"
# Re-runnable: clear any prior completed Job first (Jobs are immutable).
kubectl -n "$NS" delete job open-webui-config-seed --ignore-not-found
kubectl apply -k "$JOBS" -l component=config-seed
kubectl -n "$NS" wait --for=condition=complete job/open-webui-config-seed --timeout=300s

echo "==> Restarting Open WebUI so it reloads the seeded config"
kubectl -n "$NS" rollout restart deployment/open-webui
kubectl -n "$NS" rollout status deployment/open-webui --timeout=600s

echo "==> Done — Open WebUI restarted with the seeded proxy bearer."
