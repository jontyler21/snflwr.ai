#!/usr/bin/env bash
# Deploy or update snflwr.ai on Kubernetes. Safe to run again at any time.
#
# Checks that everything the deployment depends on is there, applies
# enterprise/k8s, installs the models, and connects the student chat to the API.
# It stops at the first step that fails and says what to do.
#
# First-time setup is in enterprise/k8s/README.md.
#
# Usage: scripts/k8s_deploy.sh [--skip-models]
#   --skip-models   do not check for missing models (they are kept between deploys)
set -euo pipefail

NS=snflwr-ai
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
K8S="${ROOT}/enterprise/k8s"
INSTALL_MODELS=true

for arg in "$@"; do
    case "$arg" in
        --skip-models) INSTALL_MODELS=false ;;
        -h|--help) sed -n '2,/^set -/{/^set -/!s/^# \{0,1\}//p}' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# ── Checks ───────────────────────────────────────────────────────────────────

step "Checking the settings"
# Before anything changes, so that a school that upgrades keeps what it runs now.
grep -Eq '^  SAFETY_CONTACT_EMAIL: *"?[^@"[:space:]]+@[^@"[:space:]]+\.[^@"[:space:]]+' "${K8S}/configmap.yaml" \
    || fail "SAFETY_CONTACT_EMAIL in enterprise/k8s/configmap.yaml is not an email address.
Name the adult who is told when a child reports harm by a parent, such as the school
counselor. It must be somebody who has no account here. Nothing was changed."
grep -Eq '^  SMTP_ENABLED: *"?true' "${K8S}/configmap.yaml" \
    || fail "SMTP_ENABLED in enterprise/k8s/configmap.yaml is not \"true\".
Without email that adult can't be told anything, and students cannot use the tutor.
Nothing was changed."

step "Checking the cluster"
command -v kubectl >/dev/null || fail "kubectl is not installed."
kubectl version >/dev/null 2>&1 || fail "kubectl cannot reach a cluster."
echo "Cluster: $(kubectl config current-context)"

require_crd() {  # $1 = CRD, $2 = what provides it
    kubectl get crd "$1" >/dev/null 2>&1 \
        || fail "$2 is not installed. See \"Install the cluster services\" in enterprise/k8s/README.md."
}
require_crd clusters.postgresql.cnpg.io "The CloudNativePG operator"
require_crd middlewares.traefik.io "Traefik"
require_crd certificates.cert-manager.io "cert-manager"
kubectl get clusterissuer letsencrypt-prod >/dev/null 2>&1 \
    || fail "ClusterIssuer letsencrypt-prod is missing. Run: kubectl apply -f enterprise/k8s/platform/cluster-issuer.yaml"

gpus=$(kubectl get nodes -o jsonpath='{range .items[*]}{.status.allocatable.nvidia\.com/gpu}{"\n"}{end}')
grep -q '[1-9]' <<<"$gpus" \
    || fail "No node offers nvidia.com/gpu, so the tutor cannot run. Install the NVIDIA device plugin or GPU operator."

for secret in snflwr-master-key snflwr-secrets snflwr-pg-app openwebui-db-app open-webui-admin chat-sessions; do
    kubectl -n "$NS" get secret "$secret" >/dev/null 2>&1 \
        || fail "Secret $secret is missing. Run: python3 scripts/k8s_create_secrets.py --help"
done

# ── Apply ────────────────────────────────────────────────────────────────────

step "Applying enterprise/k8s"
applied=$(kubectl apply -k "$K8S")
echo "$applied"

# Pods read these settings only when they start.
if grep -q '^configmap/snflwr-config configured' <<<"$applied"; then
    step "Settings changed, restarting the API and the workers"
    kubectl -n "$NS" rollout restart deployment/snflwr-api deployment/celery-worker deployment/celery-beat
fi

step "Waiting for the databases"
kubectl -n "$NS" wait --for=condition=Ready cluster/snflwr-pg --timeout=900s
kubectl -n "$NS" wait --for=jsonpath='{.status.applied}'=true database/openwebui --timeout=300s
if kubectl -n "$NS" get statefulset redis-sentinel >/dev/null 2>&1; then
    kubectl -n "$NS" rollout status statefulset/redis --timeout=300s
    kubectl -n "$NS" rollout status statefulset/redis-sentinel --timeout=300s
else
    kubectl -n "$NS" rollout status deployment/redis --timeout=300s
fi

step "Waiting for the API and the workers"
kubectl -n "$NS" rollout status deployment/snflwr-api --timeout=900s
kubectl -n "$NS" rollout status deployment/celery-worker --timeout=600s
kubectl -n "$NS" rollout status deployment/celery-beat --timeout=300s

# ── Models ───────────────────────────────────────────────────────────────────

step "Waiting for Ollama"
kubectl -n "$NS" rollout status deployment/ollama --timeout=900s

if [ "$INSTALL_MODELS" = true ]; then
    step "Installing the models (the first time downloads about 25 GB)"
    echo "Progress: kubectl -n $NS logs -f job/install-models"
    kubectl -n "$NS" delete job install-models --ignore-not-found
    kubectl apply -k "${K8S}/jobs" -l app=install-models
    # `kubectl wait` can wait for success or for failure but not for either, so ask
    # for both. Otherwise a refused configuration would look like a slow download.
    until [ -n "${result:-}" ]; do
        sleep 5
        result=$(kubectl -n "$NS" get job install-models \
            -o jsonpath='{.status.conditions[?(@.status=="True")].type}')
    done
    if grep -q Failed <<<"$result"; then
        kubectl -n "$NS" logs job/install-models --all-containers --tail=20 || true
        fail "The models could not be installed. The reason is above."
    fi
fi

# ── Student chat ─────────────────────────────────────────────────────────────

step "Waiting for the student chat"
kubectl -n "$NS" rollout status deployment/chat-sessions --timeout=300s
kubectl -n "$NS" rollout status deployment/open-webui --timeout=900s
"${ROOT}/scripts/owui_k8s_seed_and_restart.sh"

step "Deployed"
kubectl -n "$NS" get pods
echo
kubectl -n "$NS" get certificate
echo
echo "Next: \"Check it works\" in enterprise/k8s/README.md."
