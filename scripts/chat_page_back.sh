#!/usr/bin/env bash
# Get the chat page (Open WebUI) of a school ready for an older version.
#
# A newer Open WebUI changes the shape of its database when it first starts, and an older
# one can't read the new shape. The newer version can change it back. All chats stay, also
# those written since the update. This does so for the school stack (Docker Compose) and
# for Kubernetes. Homes use "./deploy.sh --upgrade owui VERSION" instead.
#
# Run it from the release that is in use now, BEFORE you check out the older one:
#
#   scripts/chat_page_back.sh compose v0.11.3
#   scripts/chat_page_back.sh k8s v0.11.3
#
# The version is the one that the older release uses for the chat page. The chat page is
# stopped afterwards. It starts again with the older release. If the database can't be
# changed all the way, the chat page starts again as it was: the newer version completes
# its shape by itself, and no chat is lost.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE=ghcr.io/open-webui/open-webui
ALEMBIC='cd /app/backend/open_webui && python -m alembic -c alembic.ini'
NS=snflwr-ai

usage() { sed -n '2,/^set -/{/^set -/!s/^# \{0,1\}//p}' "$0"; }
step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

case "${1:-}" in
    compose | k8s) ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac
older="${2:-}"
[[ "$older" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { usage >&2; exit 2; }

not_changed() {
    fail "The chat database could not be changed for $older. The reason is above.
No chat is lost, and the chat page is starting again with the version in use.
Run this from the release that is in use now, before you check out the older one."
}

# ── Docker Compose ───────────────────────────────────────────────────────────

compose() {
    docker compose --env-file "$ROOT/.env.production" \
        -f "$ROOT/docker/compose/docker-compose.yml" "$@"
}

change_back_compose() {
    [ -f "$ROOT/.env.production" ] || fail "There is no .env.production in $ROOT."

    step "Asking Open WebUI $older which shape it needs"
    local shape
    # Every version wants a key in order to start, also for this question.
    shape=$(docker run --rm -e WEBUI_SECRET_KEY=unused -e ENABLE_DB_MIGRATIONS=false \
        --entrypoint sh "$IMAGE:$older" -c "$ALEMBIC heads" |
        awk '$2 == "(head)" { print $1 }')
    [[ "$shape" =~ ^[0-9a-z_]+$ ]] || fail "Open WebUI $older did not say. Nothing was changed."

    step "Changing the chat database back"
    compose stop open-webui
    if ! compose run --rm --no-deps -T -e ENABLE_DB_MIGRATIONS=false open-webui \
        sh -c "$ALEMBIC downgrade $shape"; then
        compose start open-webui || true
        not_changed
    fi
}

# ── Kubernetes ───────────────────────────────────────────────────────────────

# A Job that is the chat page's own pod with another image and command, so that it reaches
# the same database with the same password and keeps the same limits.
# job NAME IMAGE SECONDS COMMAND, with the deployment as JSON on stdin. Without IMAGE it
# uses the version in use.
job() {
    python3 -c '
import json, sys

name, image, seconds, command = sys.argv[1:]
deployment = json.load(sys.stdin)
pod = deployment["spec"]["template"]["spec"]
chat = next(c for c in pod["containers"] if c["name"] == "open-webui")
container = {
    "name": name,
    "image": image or chat["image"],
    "command": ["sh", "-c", command],
    # Without this it would change the database forward by itself.
    "env": [e for e in chat["env"] if e["name"] != "ENABLE_DB_MIGRATIONS"]
    + [{"name": "ENABLE_DB_MIGRATIONS", "value": "false"}],
}
for key in ("envFrom", "securityContext", "resources"):
    if key in chat:
        container[key] = chat[key]
spec = {
    "restartPolicy": "Never",
    "automountServiceAccountToken": False,
    "containers": [container],
}
for key in (
    "securityContext", "nodeSelector", "tolerations", "affinity", "imagePullSecrets"
):
    if key in pod:
        spec[key] = pod[key]
labels = {"component": name}
if not image:
    # Lets it reach the database (network-policies.yaml). It also makes it one of the
    # pods that visitors are sent to, so only while the chat page is stopped.
    labels["app"] = "open-webui"
print(json.dumps({
    "apiVersion": "batch/v1",
    "kind": "Job",
    "metadata": {
        "name": f"open-webui-{name}",
        "namespace": deployment["metadata"]["namespace"],
        "labels": labels,
    },
    "spec": {
        "backoffLimit": 0,
        "activeDeadlineSeconds": int(seconds),
        "ttlSecondsAfterFinished": 3600,
        "template": {"metadata": {"labels": labels}, "spec": spec},
    },
}))
' "$@"
}

# run_job NAME, with the Job on stdin. Prints what it said, and fails if it failed.
run_job() {
    local result=""
    kubectl -n "$NS" delete job "open-webui-$1" --ignore-not-found >&2
    kubectl apply -f - >&2 || return 1
    # `kubectl wait` can wait for success or for failure but not for either.
    until grep -Eq 'Complete|Failed' <<<"$result"; do
        sleep 3
        result=$(kubectl -n "$NS" get job "open-webui-$1" \
            -o jsonpath='{.status.conditions[?(@.status=="True")].type}') || return 1
    done
    kubectl -n "$NS" logs "job/open-webui-$1" || true
    # Before it, the pod is there, and the reason for a failure can still be read.
    grep -q Complete <<<"$result" || return 1
    kubectl -n "$NS" delete job "open-webui-$1" >&2
}

change_back_k8s() {
    local deployment shape
    deployment=$(kubectl -n "$NS" get deployment open-webui -o json) ||
        fail "The deployment open-webui could not be read. Nothing was changed."

    # While the chat page still runs, because this may have to download that version.
    step "Asking Open WebUI $older which shape it needs (up to 20 minutes)"
    shape=$(job ask-older-version "$IMAGE:$older" 1200 "$ALEMBIC heads" <<<"$deployment" |
        run_job ask-older-version | awk '$2 == "(head)" { print $1 }') || true
    [[ "$shape" =~ ^[0-9a-z_]+$ ]] || fail "Open WebUI $older did not say. Nothing was changed."

    step "Stopping the chat page"
    kubectl -n "$NS" scale deployment/open-webui --replicas=0
    # Also while it finishes its last answers, it writes to the database.
    kubectl -n "$NS" wait --for=delete pod \
        -l 'app=open-webui,component!=config-seed' --timeout=300s

    step "Changing the chat database back"
    if ! job change-back "" 21600 "$ALEMBIC downgrade $shape" <<<"$deployment" |
        run_job change-back; then
        kubectl -n "$NS" scale deployment/open-webui --replicas=1
        not_changed
    fi
}

"change_back_$1"
printf '\nDone. The chat database fits Open WebUI %s, and the chat page is stopped.\n' "$older"
echo "Now check out the older release and start it. The chat page starts with it."
