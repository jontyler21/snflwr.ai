#!/usr/bin/env bash
#
# Guarded upgrade framework for snflwr.ai application packages.
#
# One tool, many components. Each upgrade follows the same safe protocol:
#   resolve target -> pull -> SNAPSHOT rollback point -> apply -> SMOKE TEST
#   -> keep if green, else ROLL BACK to the previous state and re-verify.
# So a component upgrade can never leave the kids' app in a broken state.
#
# Usage:
#   scripts/guarded_upgrade.sh <component> [target] [--dry-run]
#
# Components:
#   owui     Open WebUI image            (target: image tag, default = latest stable)
#   ollama   Ollama inference engine     (target: image tag, default = latest stable)
#   model    Tutor model backbone        (target: REQUIRED base model tag, e.g. gemma4:e4b)
#
# Examples:
#   scripts/guarded_upgrade.sh owui                 # OWU -> latest stable, guarded
#   scripts/guarded_upgrade.sh owui v0.11.3         # OWU -> back to an older version
#   scripts/guarded_upgrade.sh ollama 0.40.26       # Ollama -> a specific tag
#   scripts/guarded_upgrade.sh model gemma4:e4b     # rebuild tutor model on a new base
#   scripts/guarded_upgrade.sh owui --dry-run       # show target, change nothing
#
# Each component's smoke test verifies the integration most likely to break on
# that upgrade. None of them is a full safety evaluation: the proxy safety
# split is fail-closed (a lost user-role header degrades everyone to student =
# more filtering, never less), so the residual risk is functional, not safety.
# For a MODEL backbone change, still run `python -m evals.tutoring.run_eval`
# before trusting it in front of children.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$REPO_DIR/.env.home"
COMPOSE_BASE="$REPO_DIR/docker/compose/docker-compose.home.yml"
COMPOSE_GPU="$REPO_DIR/docker/compose/docker-compose.gpu.yml"
# Set once before anything changes, because an upgrade replaces the container it is read from.
USES_GPU=no
SMOKE_TIMEOUT=180
DB_IN_CONTAINER="/app/backend/data/webui.db"
# The rollback point holds the children's chats, so it stays in the volume beside the
# database and never reaches this computer's own folders. It is deleted when the
# upgrade, or going back, has worked. Its name is new in every run, so that none overwrites
# the rollback point of another.
DB_BACKUP="${DB_IN_CONTAINER}.pre-upgrade.$(date +%Y%m%d-%H%M%S)-$$"
SNAPSHOT_TAKEN=no
# The wrapper model this deployment actually SERVES, and the tag we snapshot it
# to. Both are resolved at runtime by served_model(), never hardcoded.
#
# This file used to say "snflwr.ai" in seven places -- the build, the snapshot,
# the rollback and the post-upgrade smoke. Production serves `snflwr.ai-31b`
# (OLLAMA_DEFAULT_MODEL in snflwr-api). So `--upgrade model` rebuilt, smoke-
# tested and rolled back a model NOBODY SERVES, and then reported success: the
# guarded path was guarding a decoy while the real tutor sat untouched. Found
# 2026-09-21 while deploying a tutor prompt change, which is why that deploy was
# done by hand instead.
#
# Same class as the GPU watchdog that restart-looped for five weeks behind a
# green repo: a check that names the wrong artifact passes for the wrong reason.
SERVED_MODEL=""
MODEL_BACKUP_TAG=""

# --- pretty output -----------------------------------------------------------
if [[ -t 1 ]]; then
    _g() { printf '\033[32m%s\033[0m' "$1"; }
    _r() { printf '\033[31m%s\033[0m' "$1"; }
    _y() { printf '\033[33m%s\033[0m' "$1"; }
else
    _g() { printf '%s' "$1"; }; _r() { printf '%s' "$1"; }; _y() { printf '%s' "$1"; }
fi
info() { echo "  $(_g '[+]') $*"; }
warn() { echo "  $(_y '[!]') $*"; }
err()  { echo "  $(_r '[x]') $*" >&2; }
step() { echo ""; echo "  $1"; echo "  ${1//?/-}"; }

# --- shared helpers ----------------------------------------------------------
uses_gpu() {
    # As deploy.sh started it. Docker can't start Ollama when asked for a graphics card
    # that isn't there, and the chat page waits for Ollama, so both would stay off.
    [[ "$(docker inspect snflwr-ollama \
        --format '{{len .HostConfig.DeviceRequests}}' 2>/dev/null)" =~ ^[1-9] ]]
}

compose() {
    local files=(-f "$COMPOSE_BASE")
    [[ "$USES_GPU" == "yes" ]] && files+=(-f "$COMPOSE_GPU")
    docker compose "${files[@]}" --env-file "$ENV_FILE" "$@"
}

served_model() {
    # Which wrapper model is this deployment actually serving to children?
    #
    # Asked of the RUNNING API first, because that is the artifact that decides:
    # the proxy pins every student request to OLLAMA_DEFAULT_MODEL. The env file
    # is a fallback for a stopped stack, and the literal is a last resort.
    #
    # Then VERIFIED to exist in ollama. A name that resolves but does not exist
    # would make every ollama command below silently no-op, which is the exact
    # failure this function was written to remove -- so an unresolvable model is
    # a hard error, never a default.
    # PURE: the only thing this writes to stdout is the model name, because it
    # is called as `$(served_model)`. Progress goes to stderr -- an `info` line
    # on stdout here would be captured as part of the model name, and every
    # docker command downstream would take a mangled argument.
    #
    # It also sets no globals: inside `$(...)` the assignment happens in a
    # subshell and never reaches the caller, so MODEL_BACKUP_TAG would have
    # stayed empty and the snapshot would have been written to ":preupgrade-bak".
    # Both of those were bugs in the first version of this fix.
    local m
    m="$(docker exec snflwr-api printenv OLLAMA_DEFAULT_MODEL 2>/dev/null | tr -d '\r\n')"
    [[ -z "$m" ]] && m="$(get_env_var OLLAMA_DEFAULT_MODEL "")"
    [[ -z "$m" ]] && m="snflwr.ai"
    if ! docker exec snflwr-ollama ollama list 2>/dev/null \
        | awk '{print $1}' | grep -qx -e "$m" -e "${m}:latest"; then
        err "the served model '${m}' does not exist in snflwr-ollama."
        err "Refusing to run: every build/snapshot/rollback below would no-op"
        err "and this script would report success. Check OLLAMA_DEFAULT_MODEL."
        return 1
    fi
    echo "$m"
}

resolve_served_model() {
    # Called ONCE from the main flow, directly and not in a subshell, so the
    # globals actually persist. Everything else reads SERVED_MODEL.
    #
    # The chat page's upgrade doesn't touch a model, and a computer whose graphics card
    # is too small for the tutor has none. Its chat page needs updates all the same.
    [[ "$COMPONENT" == "owui" ]] && return 0
    SERVED_MODEL="$(served_model)" || return 1
    MODEL_BACKUP_TAG="${SERVED_MODEL}:preupgrade-bak"
    info "serving model: ${SERVED_MODEL} (rollback tag ${MODEL_BACKUP_TAG})"
}

get_env_var() {  # get_env_var VAR DEFAULT
    if [[ -f "$ENV_FILE" ]] && grep -q "^$1=" "$ENV_FILE"; then
        grep "^$1=" "$ENV_FILE" | head -1 | cut -d= -f2-
    else
        echo "$2"
    fi
}

set_env_var() {  # set_env_var VAR VALUE
    if grep -q "^$1=" "$ENV_FILE" 2>/dev/null; then
        # With a suffix, because sed on a Mac takes what follows a bare -i for one.
        sed -i.bak "s|^$1=.*|$1=$2|" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
    else
        echo "$1=$2" >> "$ENV_FILE"
    fi
}

wait_healthy() {  # wait_healthy CONTAINER
    local elapsed=0
    printf "  waiting for %s health" "$1"
    while [[ "$(docker inspect "$1" --format '{{.State.Health.Status}}' 2>/dev/null)" != "healthy" ]]; do
        sleep 3; elapsed=$((elapsed + 3)); printf "."
        if [[ $elapsed -ge $SMOKE_TIMEOUT ]]; then
            echo ""; err "$1 did not become healthy within ${SMOKE_TIMEOUT}s"; return 1
        fi
    done
    echo ""; info "$1 is healthy"; return 0
}

# Run a python snippet inside snflwr-frontend with INTERNAL_API_KEY on stdin.
# $1 = python source (passed via -c so stdin stays free for the key).
run_with_key() {
    docker exec snflwr-api printenv INTERNAL_API_KEY 2>/dev/null \
        | docker exec -i snflwr-frontend python -c "$1"
}

# Authenticated proxy check shared by owui + ollama smoke tests: the proxy
# returns models for an authenticated caller AND rejects anonymous ones. No models are
# right only where snflwr.ai doesn't tutor, because no graphics card is large enough.
proxy_auth_ok() {
    local rc=0
    proxy_answers || rc=$?
    [[ $rc -eq 4 ]] || return $rc
    if docker exec snflwr-api python -c '
import sys
from core.serving_plan import get_plan
sys.exit(1 if get_plan(refresh=True).tutoring_enabled else 0)' >/dev/null 2>&1; then
        info "no tutor on this computer, so the proxy offers no model"
        return 0
    fi
    err "authenticated /api/tags returned no models"
    return 1
}
proxy_answers() {  # 4: it knows the key and has no model to offer
    run_with_key '
import sys, urllib.request, urllib.error, json
key = sys.stdin.read().strip()
base = "http://snflwr-api:39150/api/tags"
req = urllib.request.Request(base, headers={"Authorization": "Bearer " + key})
try:
    models = json.load(urllib.request.urlopen(req, timeout=15)).get("models", [])
except Exception as e:
    print("FAIL: authenticated /api/tags errored: %s" % e, file=sys.stderr); sys.exit(1)
try:
    urllib.request.urlopen(base, timeout=15)
    print("FAIL: proxy accepted an UNAUTHENTICATED /api/tags", file=sys.stderr); sys.exit(1)
except urllib.error.HTTPError as e:
    if e.code != 401:
        print("FAIL: anonymous /api/tags returned %s, expected 401" % e.code, file=sys.stderr); sys.exit(1)
except Exception as e:
    print("FAIL: anonymous /api/tags errored: %s" % e, file=sys.stderr); sys.exit(1)
if not models:
    sys.exit(4)
print("OK: %d model(s) via authenticated proxy; anonymous rejected" % len(models))
'
}

reseed_owui() {
    [[ -f "$SCRIPT_DIR/owui_connect.py" ]] || return 0
    docker cp "$SCRIPT_DIR/owui_connect.py" snflwr-frontend:/tmp/owui_connect.py >/dev/null 2>&1 || true
    local rc=0 out
    out="$(docker exec snflwr-api printenv INTERNAL_API_KEY 2>/dev/null \
        | docker exec -i snflwr-frontend python /tmp/owui_connect.py 2>&1)" || rc=$?
    case $rc in
        0) docker restart snflwr-frontend >/dev/null 2>&1 || true ;;
        2) ;;  # already seeded
        # Loud on purpose: this used to be swallowed, and on OWUI 0.10+ the reseed
        # failed every time (schema change) while the smoke test still passed.
        *) warn "Open WebUI reseed failed (rc=$rc): ${out##*$'\n'}" ;;
    esac
}

# The key Open WebUI has STORED is what it sends on every chat; proxy_auth_ok
# only proves the API's own key works. A rotation that the reseed never reached
# passed proxy_auth_ok while every real chat got 401 (2026-09-19). Compares
# inside the containers and prints no key material.
owui_key_matches() {
    run_with_key '
import sys, json, sqlite3
want = sys.stdin.read().strip()
con = sqlite3.connect("file:/app/backend/data/webui.db?mode=ro", uri=True)
cols = {r[1] for r in con.execute("PRAGMA table_info(config)")}
if {"key", "value"} <= cols:
    row = con.execute("SELECT value FROM config WHERE \"key\" = ?", ("ollama.api_configs",)).fetchone()
    configs = json.loads(row[0]) if row else {}
else:
    row = con.execute("SELECT data FROM config ORDER BY id DESC LIMIT 1").fetchone()
    configs = (json.loads(row[0]).get("ollama") or {}).get("api_configs") or {} if row else {}
have = (configs.get("0") or {}).get("key") or ""
if have != want:
    print("FAIL: Open WebUI stores a different proxy key than snflwr-api expects", file=sys.stderr)
    sys.exit(1)
print("OK: Open WebUI sends the key snflwr-api expects")
'
}

# =============================================================================
# Component: owui  (Open WebUI image)
# =============================================================================
owui_label() { echo "Open WebUI"; }
owui_current() { get_env_var OWU_IMAGE_TAG "v0.14.3"; }
owui_resolve_target() {
    if [[ -n "${1:-}" ]]; then echo "$1"; else
        python3 "$SCRIPT_DIR/gh_latest_release.py" open-webui/open-webui
    fi
}
# The image is built from the released one plus the encrypted database driver
# (docker/open-webui), so a version the driver does not work with stops here.
owui_pull() {
    # Without its key the new container would refuse to start.
    python3 "$SCRIPT_DIR/home_setup.py" chat-key --env-file "$ENV_FILE" || return 1
    OWU_IMAGE_TAG="$1" compose build open-webui
}
# webui.db is SQLite in WAL mode. A bare `docker cp` of the main file misses
# writes still in webui.db-wal, and copying it back over a volume that holds a
# newer image's -wal/-shm corrupts it (that is how the home stack's webui.db
# became malformed). scripts/owui_db_snapshot.py does both safely, inside the
# Open WebUI image, and refuses to start an upgrade on a database that is
# already damaged: the new image would crash in its migrations.
owui_db_tool() {  # owui_db_tool CMD ARGS... (runs in the live container)
    docker cp "$SCRIPT_DIR/owui_db_snapshot.py" snflwr-frontend:/tmp/owui_db_snapshot.py >/dev/null 2>&1 \
        && docker exec snflwr-frontend python /tmp/owui_db_snapshot.py "$@"
}
owui_snapshot() {
    PREV_OWU="$(owui_current)"
    if ! owui_db_tool check "$DB_IN_CONTAINER"; then
        err "webui.db fails its integrity check. Upgrading would crash Open WebUI's"
        err "migrations. Repair the database first; no changes were made."
        exit 1
    fi
    local earlier
    earlier="$(docker exec snflwr-frontend sh -c "ls -d ${DB_IN_CONTAINER}.pre-upgrade.*" 2>/dev/null)"
    if [[ -n "$earlier" ]]; then
        warn "An earlier upgrade left copies of the chats in the chat page's data:"
        sed 's/^/        /' <<< "$earlier"
        warn "Delete each one that you no longer need: docker exec snflwr-frontend rm FILE"
    fi
    if owui_db_tool snapshot "$DB_IN_CONTAINER" "$DB_BACKUP"; then
        SNAPSHOT_TAKEN=yes
        trap owui_name_snapshot EXIT
        info "Took a snapshot of webui.db to go back to."
    else
        # A full disk can leave part of it.
        docker exec snflwr-frontend rm -f "$DB_BACKUP" "$DB_BACKUP.partial" \
            "$DB_BACKUP.partial-journal"
        err "Could not take a verified webui.db snapshot; not upgrading without a rollback point."
        exit 1
    fi
}
owui_name_snapshot() {  # on every way out while the snapshot may still be needed
    [[ "$SNAPSHOT_TAKEN" == "yes" ]] || return 0
    warn "The chats from before the upgrade are kept in the chat page's data, as"
    warn "    $DB_BACKUP"
    warn "Delete that copy once the chats are fine:"
    warn "    docker exec snflwr-frontend rm $DB_BACKUP"
}
owui_done() {  # the database in use is good, so the copy of the chats can go
    if docker exec snflwr-frontend rm -f "$DB_BACKUP"; then
        SNAPSHOT_TAKEN=no
    fi
}
owui_switch() {  # owui_switch TAG -- run that version on the database as it is
    set_env_var OWU_IMAGE_TAG "$1"
    compose up -d open-webui >/dev/null 2>&1 || return 1
    reseed_owui
}
# Each version keeps its chats in tables of its own shape. A newer one changes the
# database by itself when it starts. An older one can't read the newer shape, so the newer
# version has to change it back first, with Open WebUI's own steps for that. All chats
# stay, also those written since the upgrade.
owui_shapes() {  # owui_shapes TAG heads|history -- what that version knows about shapes
    docker run --rm -e WEBUI_SECRET_KEY=unused -e ENABLE_DB_MIGRATIONS=false \
        --entrypoint sh "snflwr-open-webui:$1" -c \
        "cd /app/backend/open_webui && python -m alembic -c alembic.ini $2" 2>/dev/null
}
owui_change_back() {  # owui_change_back TAG -- does nothing if that version is not older
    local shape history
    shape="$(owui_shapes "$1" heads | awk '$2 == "(head)" { print $1 }')"
    history="$(owui_shapes "$PREV_OWU" history)"
    if [[ ! "$shape" =~ ^[0-9a-z_]+$ || -z "$history" ]]; then
        err "Could not tell whether $1 can read the chats of $PREV_OWU."; return 1
    fi
    # "older shape -> newer shape, what changed"
    grep -Eq "^[^>]*\b$shape\b[^>]* -> " <<< "$history" || return 0
    info "Changing the chat database back for the older version..."
    compose stop open-webui >/dev/null 2>&1 || return 1
    compose run --rm --no-deps -T -e ENABLE_DB_MIGRATIONS=false open-webui bash -c \
        "cd /app/backend/open_webui && python -m alembic -c alembic.ini downgrade $shape" \
        || { err "The chat database could not be changed back."; return 1; }
}
owui_apply() {
    if [[ "$1" != "$PREV_OWU" ]]; then
        owui_change_back "$1" || return 1
    fi
    owui_switch "$1"
}
owui_smoke() {
    wait_healthy snflwr-frontend || return 1
    local port; port="$(get_env_var WEBUI_PORT 3000)"
    curl -sf -o /dev/null "http://localhost:${port}/" || { err "web UI not answering on ${port}"; return 1; }
    info "web UI answers HTTP 200"
    proxy_auth_ok || { err "OWU↔proxy auth check failed"; return 1; }
    info "OWU↔proxy auth verified; anonymous calls rejected"
    owui_key_matches || { err "Open WebUI's stored proxy key is stale -- every chat would 401"; return 1; }
    info "Open WebUI's stored proxy key matches snflwr-api"
    # Without this nothing deletes a child's chats or closes a login.
    local access=0 said
    said="$(docker exec -u snflwr snflwr-api \
        python scripts/check_chat_page_access.py 2>&1)" || access=$?
    case $access in
        0) info "snflwr.ai can sign in to the chat page" ;;
        3) info "no administrator of snflwr.ai has the chat page's sign-in yet" ;;
        *) printf '%s\n' "$said" >&2; err "snflwr.ai cannot sign in to the chat page"; return 1 ;;
    esac
    if [[ "$(get_env_var CHAT_DB_ENCRYPTION_ENABLED true)" != "false" ]]; then
        # Not a reason to roll back: chats work, and the older version would not
        # be encrypted either.
        if [[ "$(docker exec snflwr-frontend python -m snflwr_chat_db status 2>/dev/null)" == "encrypted" ]]; then
            info "the chat database is encrypted"
        else
            warn "the chat database is NOT encrypted: docker logs snflwr-frontend 2>&1 | grep chat-db"
        fi
    fi
}
owui_restore() {
    set_env_var OWU_IMAGE_TAG "$PREV_OWU"
    # A newer OWU runs Alembic migrations an older image can't read; put the
    # pre-upgrade DB back before the old image starts. `up --no-start` replaces
    # the newer container, so nothing is writing while the file is swapped, and
    # the restore drops the newer image's -wal/-shm with it.
    DB_RESTORED=no
    if [[ "$SNAPSHOT_TAKEN" == "yes" ]]; then
        compose up -d --no-start open-webui >/dev/null 2>&1 || true
        if CHAT_DB_ENCRYPTION_KEY="$(get_env_var CHAT_DB_ENCRYPTION_KEY "")" \
            docker run --rm --volumes-from snflwr-frontend \
                -e CHAT_DB_ENCRYPTION_KEY \
                -v "$SCRIPT_DIR/owui_db_snapshot.py:/restore/owui_db_snapshot.py:ro" \
                --entrypoint python "snflwr-open-webui:$PREV_OWU" \
                /restore/owui_db_snapshot.py restore "$DB_BACKUP" "$DB_IN_CONTAINER"; then
            DB_RESTORED=yes
            info "Restored pre-upgrade webui.db."
        else
            warn "Could not restore webui.db."
        fi
    fi
    owui_switch "$PREV_OWU"
}

# =============================================================================
# Component: ollama  (inference engine image)
# =============================================================================
ollama_label() { echo "Ollama"; }
ollama_current() { get_env_var OLLAMA_IMAGE_TAG "0.40.26"; }
ollama_resolve_target() {
    local t
    if [[ -n "${1:-}" ]]; then t="$1"; else
        t="$(python3 "$SCRIPT_DIR/gh_latest_release.py" ollama/ollama)" || return 1
    fi
    echo "${t#v}"   # Ollama Docker tags have no leading 'v'
}
ollama_pull() { docker pull "ollama/ollama:$1"; }
ollama_snapshot() { PREV_OLLAMA="$(ollama_current)"; }  # models live in the volume; no DB
ollama_apply() { set_env_var OLLAMA_IMAGE_TAG "$1"; compose up -d ollama >/dev/null 2>&1; }
ollama_smoke() {
    wait_healthy snflwr-ollama || return 1
    # version endpoint responds
    if ! docker exec snflwr-ollama ollama --version >/dev/null 2>&1; then
        err "ollama --version failed"; return 1
    fi
    info "ollama responds to --version"
    # the tutor model still loads and generates (and lands on the GPU)
    local served="$SERVED_MODEL"
    if ! docker exec snflwr-ollama ollama run "$served" "Say hi in 3 words." >/dev/null 2>&1; then
        err "${served} failed to generate after upgrade"; return 1
    fi
    local proc; proc="$(docker exec snflwr-ollama ollama ps 2>/dev/null | awk 'NR==2{print $5, $6}')"
    info "${served} generates (processor: ${proc:-unknown})"
    # the api proxy can still round-trip to ollama
    proxy_auth_ok || { err "proxy↔ollama round-trip failed"; return 1; }
    info "proxy↔ollama round-trip verified"
}
ollama_restore() { set_env_var OLLAMA_IMAGE_TAG "$PREV_OLLAMA"; ollama_apply "$PREV_OLLAMA"; }

# =============================================================================
# Component: model  (tutor backbone — rebuilds the snflwr.ai wrapper)
# =============================================================================
model_label() { echo "Tutor model backbone"; }
model_current() { get_env_var BASE_MODEL "gemma4:e4b"; }
model_resolve_target() {
    if [[ -z "${1:-}" ]]; then
        err "model upgrade needs an explicit base tag, e.g.: guarded_upgrade.sh model gemma4:e4b"
        return 1
    fi
    echo "$1"
}
model_pull() { docker exec snflwr-ollama ollama pull "$1"; }
model_snapshot() {
    PREV_BASE="$(model_current)"
    local served="$SERVED_MODEL"
    # Duplicate the current wrapper so we can restore it byte-for-byte.
    docker exec snflwr-ollama ollama cp "$served" "$MODEL_BACKUP_TAG" >/dev/null 2>&1 \
        && info "Snapshotted current ${served} → ${MODEL_BACKUP_TAG}" \
        || warn "Could not snapshot current model; rollback will rebuild from PREV_BASE."
}
model_build() {  # model_build BASE_TAG — rebuild the SERVED wrapper on BASE_TAG
    local base="$1"
    local served="$SERVED_MODEL"
    local src="$REPO_DIR/models/Snflwr_AI_Kids.modelfile"
    [[ -f "$src" ]] || { err "Modelfile not found at $src"; return 1; }
    local tmp; tmp="$(mktemp)"
    sed "s|^FROM .*|FROM ${base}|" "$src" > "$tmp"
    # gemma4:e4b ships `PARAMETER num_gpu 0` in its own manifest and `FROM`
    # inherits it, so a rebuild without this line silently moves the tutor to
    # CPU -- about 20x slower, no error. deploy.sh computes the same value; a
    # rebuild path that skips it undoes the deploy it is meant to guard.
    local layers
    layers="$(cd "$REPO_DIR" 2>/dev/null && python3 -c "
from resource_detection import _detect_vram_gb_safe, recommend_num_gpu
print(recommend_num_gpu('${base}', vram_gb=_detect_vram_gb_safe()))
" 2>/dev/null)"
    [[ -n "$layers" ]] && printf '\nPARAMETER num_gpu %s\n' "$layers" >> "$tmp"
    # The window deploy.sh chose for this card, or the API and the rebuilt model
    # would each ask for their own and Ollama would reload between them.
    local num_ctx
    num_ctx="$(get_env_var INFERENCE_NUM_CTX "")"
    [[ "$num_ctx" =~ ^[0-9]+$ ]] \
        && sed -i "s|^PARAMETER num_ctx .*|PARAMETER num_ctx ${num_ctx}|" "$tmp"
    docker cp "$tmp" snflwr-ollama:/tmp/snflwr-wrapper.modelfile >/dev/null 2>&1
    rm -f "$tmp"
    docker exec snflwr-ollama ollama create "$served" -f /tmp/snflwr-wrapper.modelfile >/dev/null 2>&1
}
model_apply() { set_env_var BASE_MODEL "$1"; model_build "$1"; }
model_smoke() {
    [[ -f "$SCRIPT_DIR/model_canary.py" ]] || { err "model_canary.py missing"; return 1; }
    # A new backbone is read from disk first, which can take longer than the canary
    # waits. That would roll back a model that works.
    info "Loading ${SERVED_MODEL} and the safety models. This can take several minutes."
    local rc=0
    docker exec snflwr-api python scripts/postdeploy_smoke.py --load-models-only || rc=$?
    [[ $rc -ne 4 ]] || { err "the models did not load"; return 1; }
    docker cp "$SCRIPT_DIR/model_canary.py" snflwr-frontend:/tmp/model_canary.py >/dev/null 2>&1 || true
    docker exec snflwr-api printenv INTERNAL_API_KEY 2>/dev/null \
        | docker exec -i snflwr-frontend python /tmp/model_canary.py
}
model_restore() {
    set_env_var BASE_MODEL "$PREV_BASE"
    if docker exec snflwr-ollama ollama list 2>/dev/null | awk '{print $1}' | grep -Fxq "$MODEL_BACKUP_TAG"; then
        docker exec snflwr-ollama ollama cp "$MODEL_BACKUP_TAG" "$SERVED_MODEL" >/dev/null 2>&1 \
            && info "Restored previous ${SERVED_MODEL} from ${MODEL_BACKUP_TAG}" \
            || model_build "$PREV_BASE"
    else
        model_build "$PREV_BASE"
    fi
}

# =============================================================================
# Orchestrator
# =============================================================================
COMPONENT="${1:-}"
shift || true
TARGET_ARG=""
DRY_RUN=no
for a in "$@"; do
    case "$a" in
        --dry-run) DRY_RUN=yes ;;
        -h|--help) sed -n '3,40p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) TARGET_ARG="$a" ;;
    esac
done

case "$COMPONENT" in
    owui|ollama|model) ;;
    ""|-h|--help) sed -n '3,40p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) err "Unknown component: '$COMPONENT' (expected owui | ollama | model)"; exit 1 ;;
esac

echo ""
echo "  Guarded upgrade — $(${COMPONENT}_label)"
echo "  ==============================="

if [[ ! -f "$ENV_FILE" ]]; then err "$ENV_FILE not found — run ./deploy.sh first."; exit 1; fi
if ! docker inspect snflwr-frontend &>/dev/null; then
    err "snflwr stack is not running — run ./deploy.sh first."; exit 1
fi

# Resolve the served wrapper model BEFORE anything is pulled, snapshotted or
# built. Two components touch it: `model` rebuilds it, `ollama` smoke-tests
# that it still generates. Resolving here, once and outside any subshell, is
# what stops this script operating on a model nobody serves -- and it aborts
# rather than falling back, because a silent no-op reported as success is the
# defect being fixed.
if ! resolve_served_model; then
    err "could not resolve which model this deployment serves; refusing to continue"
    exit 1
fi

if uses_gpu; then USES_GPU=yes; fi

CURRENT="$(${COMPONENT}_current)"
info "Current: ${CURRENT}"

if ! TARGET="$(${COMPONENT}_resolve_target "$TARGET_ARG")"; then
    err "Could not resolve a target version."; exit 1
fi
info "Target:  ${TARGET}"

if [[ "$DRY_RUN" == "yes" ]]; then
    if [[ "$TARGET" == "$CURRENT" ]]; then
        info "Already on ${TARGET}. Dry run — no changes."
    else
        info "Would upgrade ${CURRENT} → ${TARGET}. Dry run — no changes."
    fi
    exit 0
fi

if [[ "$TARGET" == "$CURRENT" ]]; then
    warn "Already on ${TARGET}; re-applying to re-run the smoke test."
fi

# --- pull (if the component pre-pulls) ---------------------------------------
if declare -F "${COMPONENT}_pull" >/dev/null; then
    step "Pulling ${TARGET}"
    if ! "${COMPONENT}_pull" "$TARGET"; then
        err "Pull failed for ${TARGET}. No changes made."; exit 1
    fi
fi

# --- snapshot + apply --------------------------------------------------------
step "Switching to ${TARGET}"
"${COMPONENT}_snapshot"
APPLIED=yes
"${COMPONENT}_apply" "$TARGET" || APPLIED=no

# --- smoke test --------------------------------------------------------------
step "Smoke testing ${TARGET}"
if [[ "$APPLIED" == "yes" ]] && "${COMPONENT}_smoke"; then
    echo ""
    info "$(_g "Upgrade successful:") ${CURRENT} → ${TARGET}"
    [[ "$COMPONENT" == "owui" ]] && owui_done
    [[ "$COMPONENT" == "model" ]] && \
        warn "Run 'python -m evals.tutoring.run_eval' for a full quality/safety gate." || \
        warn "For a major version jump, run a manual safety canary before production use."
    exit 0
fi

# --- rollback ----------------------------------------------------------------
echo ""
err "${TARGET} did not start or failed its smoke test — rolling back to ${CURRENT}"
"${COMPONENT}_restore"
step "Re-checking after rollback"
if "${COMPONENT}_smoke"; then
    warn "Rolled back to ${CURRENT}; service restored."
    [[ "$COMPONENT" == "owui" && "$DB_RESTORED" == "yes" ]] && owui_done
else
    err "Rollback to ${CURRENT} also failed smoke — manual intervention needed (./deploy.sh --logs)."
fi
exit 1
