#!/usr/bin/env bash
# List the database backups of a Kubernetes installation, or restore from them.
#
# A restore REPLACES the current data. It stops everything that writes to the
# databases, restores, and starts the installation again. A night's backup is two
# files, one per database. Restore both from the same night:
#   snflwr_postgres_...        the app: accounts, children, safety incidents
#   snflwr_owui_postgres_...   the student chat: sign-ins and conversations
#
# The Secret snflwr-master-key must hold the key that was in use when the backup
# was made. Otherwise the restored data cannot be read.
#
# Usage:
#   scripts/k8s_restore.sh list
#   scripts/k8s_restore.sh restore NAME [NAME]
set -euo pipefail

NS=snflwr-ai
JOB=snflwr-db-restore
BACKUPS=/app/data/backups
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

usage() { sed -n '2,/^set -/{/^set -/!s/^# \{0,1\}//p}' "$0"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# Runs scripts/backup_database.py with the given arguments in a Job with the same
# image, settings and volumes as the nightly backup.
run_job() {
    kubectl -n "$NS" delete job "$JOB" --ignore-not-found >/dev/null
    kubectl -n "$NS" create job "$JOB" --from=cronjob/snflwr-db-backup \
        --dry-run=client -o json \
        | python3 -c '
import json, sys
job = json.load(sys.stdin)
job["spec"]["backoffLimit"] = 0
container = job["spec"]["template"]["spec"]["containers"][0]
container["command"] = ["python", "scripts/backup_database.py", *sys.argv[1:]]
json.dump(job, sys.stdout)' "$@" \
        | kubectl -n "$NS" create -f - >/dev/null

    local result=""
    until [ -n "$result" ]; do
        sleep 2
        result=$(kubectl -n "$NS" get job "$JOB" \
            -o jsonpath='{.status.conditions[?(@.status=="True")].type}')
    done
    kubectl -n "$NS" logs "job/$JOB"
    kubectl -n "$NS" delete job "$JOB" >/dev/null
    ! grep -q Failed <<<"$result"
}

case "${1:-}" in
    list)
        run_job list
        ;;
    restore)
        shift
        [ $# -ge 1 ] || { usage; exit 2; }
        for name in "$@"; do
            [ "$name" = "$(basename "$name")" ] || fail "Give the name only, without a folder: $name"
        done

        echo "Cluster: $(kubectl config current-context)"
        echo "This replaces the current data with: $*"
        read -r -p "Type RESTORE to continue: " answer
        [ "$answer" = RESTORE ] || fail "Nothing was changed."

        echo "==> Stopping everything that writes to the databases"
        # The autoscaler leaves a Deployment alone while it is scaled to zero.
        kubectl -n "$NS" scale deployment \
            snflwr-api celery-worker celery-beat open-webui --replicas=0
        # The finished config-seed Job shares the student chat's label, but stays.
        kubectl -n "$NS" wait --for=delete pod --timeout=400s \
            -l 'app in (snflwr-api,celery-worker,celery-beat,open-webui),component!=config-seed'

        for name in "$@"; do
            echo "==> Restoring $name"
            run_job restore --file "$BACKUPS/$name" || fail \
                "The restore failed, and the reason is above. The app is still stopped,
because the data may be incomplete. Restore again, or start it as it is with:
  kubectl -n $NS scale deployment snflwr-api --replicas=1
  scripts/k8s_deploy.sh --skip-models"
        done

        echo "==> Starting again"
        kubectl -n "$NS" scale deployment snflwr-api --replicas=1
        "$ROOT/scripts/k8s_deploy.sh" --skip-models
        ;;
    -h|--help)
        usage
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
