#!/usr/bin/env bash
# =============================================================================
# snflwr.ai - Home Server Deployment Script
# =============================================================================
#
# One-command Docker deployment for home servers, VPS, and self-hosters.
# Automatically detects GPU, generates secrets, and gets snflwr.ai running.
#
# Usage:
#   ./deploy.sh                  # auto-detect GPU, open browser when ready
#   ./deploy.sh --no-browser     # headless (servers without display)
#   ./deploy.sh --gpu            # force GPU mode (NVIDIA)
#   ./deploy.sh --no-gpu         # force CPU mode
#   ./deploy.sh --model <name>   # override the BASE model (e.g. gemma4:12b);
#                                # the user-facing chat model is always snflwr.ai
#   ./deploy.sh --port <port>    # override web UI port (default: 3000)
#   ./deploy.sh --setup-email    # set up (or change) safety alert emails
#   ./deploy.sh --setup-safety-contact
#                                # name (or change) an adult outside the home
#   ./deploy.sh --confirm-safety-contact
#                                # type the code that this adult got by email
#   ./deploy.sh --stop           # stop all services
#   ./deploy.sh --update         # pull latest images and restart
#   ./deploy.sh --upgrade <owui|ollama|model> [target]
#                                # guarded upgrade of one component with auto-
#                                # rollback: pulls the target, smoke-tests it,
#                                # then keeps it or rolls back if it breaks.
#                                # owui/ollama: no target = latest stable.
#                                # model: target is REQUIRED (a base model tag).
#   ./deploy.sh --logs           # tail service logs
#   ./deploy.sh --status         # show service health
#   ./deploy.sh --remove         # remove snflwr.ai with all data. Lists everything
#                                # first, and asks. With --show, it only lists.
#
# One computer, no Docker API:  ./start_snflwr.sh
# For school/enterprise use:   enterprise/build.sh
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

ENV_FILE=".env.home"
# The version of the chat page (Open WebUI) that this release was tested with.
OWU_RELEASE="v0.14.3"
# The same for Ollama, which runs the models.
OLLAMA_RELEASE="0.40.26"
COMPOSE_BASE="docker/compose/docker-compose.home.yml"
COMPOSE_GPU="docker/compose/docker-compose.gpu.yml"
API_HEALTH_URL="http://localhost:39150/health"

# --- Colour helpers ----------------------------------------------------------
_bold()    { printf '\033[1m%s\033[0m' "$*"; }
_green()   { printf '\033[32m%s\033[0m' "$*"; }
_yellow()  { printf '\033[33m%s\033[0m' "$*"; }
_red()     { printf '\033[31m%s\033[0m' "$*"; }
_cyan()    { printf '\033[36m%s\033[0m' "$*"; }

banner() {
    echo ""
    echo "  $(_bold "$(_cyan 'snflwr.ai')")  |  Home Server Deployment"
    echo "  K-12 Safe AI Learning Platform"
    echo ""
}

info()    { echo "  $(_green '[+]') $*"; }
warn()    { echo "  $(_yellow '[!]') $*"; }
error()   { echo "  $(_red '[x]') $*" >&2; }
section() { echo ""; echo "  $(_bold "$*")"; echo "  $(printf '%0.s-' $(seq 1 ${#1}))"; }

# shellcheck source=scripts/lib/gpu_check.sh
source scripts/lib/gpu_check.sh

# Said on every deploy and every --status, because nothing else will tell a
# parent that silence does not mean nothing happened.
email_warning() {
    echo "  $(_bold "$(_yellow 'SAFETY ALERT EMAILS ARE OFF')")"
    echo "  If a child writes something that needs your attention, nobody is told."
    echo "  Nor can an adult outside the home be told if a child says that somebody at home"
    echo "  is hurting them. The child then gets help lines only."
    echo "  Until email is set up, check the parent dashboard often."
    echo "  Children under 13 also cannot chat until you confirm by email."
    echo "  Turn alerts on, and name that adult:  $(_bold './deploy.sh --setup-email')"
}

# The parent account is told nothing about harm by a parent or another adult at home.
contact_warning() {
    echo "  $(_bold "$(_yellow 'NO ADULT OUTSIDE THE HOME IS NAMED')")"
    echo "  If a child says that a parent, grandparent or another adult at home is hurting"
    echo "  them, the child gets help lines, but no adult is told. The same happens to about"
    echo "  half of the reports about other people, such as a coach or an uncle, because it"
    echo "  is often unclear who did it."
    echo "  Name someone:  $(_bold './deploy.sh --setup-safety-contact')"
}

# A parent can sign up with the address that was named, or change theirs to it.
contact_check() {
    local rc=0
    docker exec snflwr-api python scripts/check_safety_contact.py >/dev/null 2>&1 || rc=$?
    case $rc in
        0) return 1 ;;  # nothing to say
        4) contact_account_warning ;;
        6) contact_unconfirmed_warning ;;
        8) contact_mailbox_warning ;;
        *) contact_unchecked_warning ;;
    esac
}
contact_unchecked_warning() {
    echo "  $(_bold "$(_yellow 'THE ADULT YOU NAMED COULD NOT BE CHECKED')")"
    echo "  It is not known whether they have an account here. If they do, no adult is"
    echo "  told about harm at home. Check again when snflwr.ai runs:"
    echo "    $(_bold './deploy.sh --status')"
}
contact_unconfirmed_warning() {
    echo "  $(_bold "$(_yellow 'THE ADULT YOU NAMED HAS NOT CONFIRMED YET')")"
    echo "  snflwr.ai emails them a code. Until you type it here, nobody knows whether"
    echo "  they would hear about harm at home. Ask them for the code, and then run:"
    echo "    $(_bold './deploy.sh --confirm-safety-contact')"
}
contact_mailbox_warning() {
    echo "  $(_bold "$(_yellow 'ALERTS ARE SENT FROM A MAILBOX THAT A PARENT READS')")"
    echo "  Emails to the adult outside the home are meant for them alone, and email"
    echo "  providers keep copies of what an account sends. Use an account that nobody"
    echo "  in the family reads, such as a new free Gmail address:"
    echo "    $(_bold './deploy.sh --setup-email')"
}
contact_account_warning() {
    echo "  $(_bold "$(_yellow 'THE ADULT YOU NAMED HAS AN ACCOUNT HERE')")"
    echo "  Nobody who can sign in here is told about harm at home, so no adult is told."
    echo "  Name someone else:  $(_bold './deploy.sh --setup-safety-contact')"
}

# Leaves out the program's own log lines, unless they are errors. They tell a parent
# nothing and hide what does. The result is that of the command before the pipe.
without_log_lines() {
    grep --line-buffered -vE '^\[[^]]*\] (DEBUG|INFO|WARNING):' || true
}

# --- Port availability check -------------------------------------------------
# check_port PORT LABEL
#   Exits with a clear error if PORT is already bound on the host AND the
#   process holding it is NOT one of our own Docker containers.
check_port() {
    local port="$1" label="$2"

    # 1. Check if one of our containers already owns the port (previous run)
    local container_ids
    container_ids=$(docker ps -q --filter "publish=${port}" 2>/dev/null || true)
    if [[ -n "$container_ids" ]]; then
        local all_ours=true
        local foreign_name=""
        while IFS= read -r cid; do
            local cname
            cname=$(docker inspect --format '{{.Name}}' "$cid" 2>/dev/null | sed 's|^/||')
            if [[ "$cname" != snflwr-* ]]; then
                all_ours=false
                foreign_name="$cname"
                break
            fi
        done <<< "$container_ids"
        if [[ "$all_ours" == "true" ]]; then
            # Our own container(s) — compose will handle restart/replace
            return 0
        fi
        error "Port ${port} (${label}) is already in use by Docker container '${foreign_name}'."
        echo "      Stop it first:  docker stop ${foreign_name}"
        exit 1
    fi

    # 2. Check for non-Docker processes occupying the port
    local pids=""
    if command -v lsof &>/dev/null; then
        # Only who waits there: a browser with the page open doesn't take the port
        pids=$(lsof -nP -t -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null || true)
    elif command -v ss &>/dev/null; then
        pids=$(ss -tlnp sport = :"${port}" 2>/dev/null | grep -oP 'pid=\K[0-9]+' || true)
    elif command -v fuser &>/dev/null; then
        pids=$(fuser "${port}/tcp" 2>/dev/null || true)
    fi

    if [[ -n "$pids" ]]; then
        # Filter out docker-proxy — it's Docker's own port forwarder and is
        # already covered by the container check above.
        local non_docker_pids=""
        local proc_info=""
        while IFS= read -r pid; do
            [[ -z "$pid" ]] && continue
            local comm
            comm=$(ps -p "$pid" -o comm= 2>/dev/null || true)
            if [[ "$comm" != "docker-proxy" ]]; then
                non_docker_pids="${non_docker_pids:+${non_docker_pids} }${pid}"
                proc_info="$comm"
            fi
        done <<< "$pids"

        if [[ -n "$non_docker_pids" ]]; then
            error "Port ${port} (${label}) is already in use${proc_info:+ by '${proc_info}'}."
            echo "      PID(s): $non_docker_pids"
            echo "      Free the port and re-run. To use different ones: --port for the web UI, or"
            echo "      API_HOST_PORT, GATEWAY_CHAT_PORT, GATEWAY_DASHBOARD_PORT and"
            echo "      GATEWAY_SETUP_PORT in $ENV_FILE."
            exit 1
        fi
    fi
}

# --- Argument parsing --------------------------------------------------------
GPU_MODE=""        # auto | force | none
OPEN_BROWSER=auto  # auto | yes | no
OLLAMA_MODEL_ARG=""
WEBUI_PORT_ARG=""
ACTION="start"        # start | stop | update | logs | status | upgrade | confirm-contact
SETUP_EMAIL=false     # --setup-email: ask even if email is already on
SETUP_CONTACT=false   # --setup-safety-contact: ask even if somebody is named
UPGRADE_COMPONENT=""  # owui | ollama | model  (for --upgrade)
UPGRADE_ARGS=()       # remaining args forwarded to the guarded upgrader

while [[ $# -gt 0 ]]; do
    case "$1" in
        --gpu)        GPU_MODE=force ;;
        --no-gpu)     GPU_MODE=none ;;
        --no-browser) OPEN_BROWSER=no ;;
        --model)      shift; OLLAMA_MODEL_ARG="$1" ;;
        --port)       shift; WEBUI_PORT_ARG="$1" ;;
        --setup-email) SETUP_EMAIL=true ;;
        --setup-safety-contact) SETUP_CONTACT=true ;;
        --confirm-safety-contact) ACTION=confirm-contact ;;
        --stop)       ACTION=stop ;;
        --update)     ACTION=update ;;
        --upgrade)
            # --upgrade <component> [target] [--dry-run]   (owui | ollama | model)
            ACTION=upgrade; shift
            if [[ "${1:-}" != "" && "${1:-}" != --* ]]; then UPGRADE_COMPONENT="$1"; shift; fi
            UPGRADE_ARGS=("$@")   # forward target + any flags (e.g. --dry-run)
            break
            ;;
        --upgrade-owui)
            # Back-compat alias for: --upgrade owui [target]
            ACTION=upgrade; UPGRADE_COMPONENT=owui; shift
            UPGRADE_ARGS=("$@")
            break
            ;;
        --logs)       ACTION=logs ;;
        --status)     ACTION=status ;;
        --remove)
            shift
            exec python3 "$SCRIPT_DIR/scripts/remove_snflwr.py" "$@"
            ;;
        -h|--help)
            # The header comment, up to its closing rule.
            awk 'NR > 1 { if (!/^#/) exit; sub(/^# ?/, ""); print }' "$0"
            exit 0
            ;;
        *) error "Unknown option: $1"; exit 1 ;;
    esac
    shift
done

# --- Helper: build compose command ------------------------------------------
compose_cmd() {
    # Returns the docker compose command with correct -f flags
    local use_gpu="${1:-false}"
    local cmd="docker compose -f $COMPOSE_BASE"
    if [[ "$use_gpu" == "true" ]]; then
        cmd="$cmd -f $COMPOSE_GPU"
    fi
    if [[ -f "$ENV_FILE" ]]; then
        cmd="$cmd --env-file $ENV_FILE"
    fi
    echo "$cmd"
}

# --- Stop action -------------------------------------------------------------
if [[ "$ACTION" == "stop" ]]; then
    banner
    section "Stopping snflwr.ai"
    # Try both GPU and non-GPU compose so we catch whichever was used
    docker compose -f "$COMPOSE_BASE" -f "$COMPOSE_GPU" \
        ${ENV_FILE:+--env-file "$ENV_FILE"} down 2>/dev/null \
        || docker compose -f "$COMPOSE_BASE" \
           ${ENV_FILE:+--env-file "$ENV_FILE"} down 2>/dev/null \
        || true
    info "Services stopped."
    exit 0
fi

# --- Logs action -------------------------------------------------------------
if [[ "$ACTION" == "logs" ]]; then
    docker compose -f "$COMPOSE_BASE" ${ENV_FILE:+--env-file "$ENV_FILE"} logs -f
    exit 0
fi

# --- Status action -----------------------------------------------------------
if [[ "$ACTION" == "status" ]]; then
    docker compose -f "$COMPOSE_BASE" ${ENV_FILE:+--env-file "$ENV_FILE"} ps
    # It starts last, so a start that was interrupted leaves it out.
    if [[ -z "$(docker ps -q --filter name=^snflwr-gateway$ 2>/dev/null)" ]]; then
        echo ""
        echo "  $(_bold "$(_yellow 'PHONES AND OTHER DEVICES CANNOT CONNECT')")"
        echo "  The part that lets them in is not running. Start it:  $(_bold './deploy.sh')"
    fi
    if ! grep -Eiq '^SMTP_ENABLED=["'"'"']?true' "$ENV_FILE" 2>/dev/null; then
        echo ""
        email_warning
    elif ! grep -Eq '^SAFETY_CONTACT_EMAIL=["'"'"']?[^"'"'"'[:space:]]' "$ENV_FILE" 2>/dev/null; then
        echo ""
        contact_warning
    else
        echo ""
        contact_check || true
    fi
    exit 0
fi

# --- Confirm the adult outside the home --------------------------------------
if [[ "$ACTION" == "confirm-contact" ]]; then
    exec python3 "$SCRIPT_DIR/scripts/home_setup.py" confirm-contact
fi

# --- Guarded component upgrade -----------------------------------------------
if [[ "$ACTION" == "upgrade" ]]; then
    if [[ -z "$UPGRADE_COMPONENT" ]]; then
        error "Usage: ./deploy.sh --upgrade <owui|ollama|model> [target] [--dry-run]"; exit 1
    fi
    exec "${SCRIPT_DIR}/scripts/guarded_upgrade.sh" "$UPGRADE_COMPONENT" \
        ${UPGRADE_ARGS[@]+"${UPGRADE_ARGS[@]}"}
fi

# =============================================================================
# START / UPDATE
# =============================================================================

banner

# --- Check Docker ------------------------------------------------------------
section "Checking prerequisites"

if ! command -v docker &>/dev/null; then
    error "Docker is not installed."
    echo "      Install Docker Desktop: https://www.docker.com/get-started"
    echo "      Or on Linux:  curl -fsSL https://get.docker.com | sh"
    exit 1
fi

if ! docker info &>/dev/null; then
    error "Docker daemon is not running."
    echo "      Start Docker Desktop, or run:  sudo systemctl start docker"
    exit 1
fi

info "Docker $(docker --version | grep -oP '\d+\.\d+\.\d+' | head -1) is running."

# --- Detect GPU --------------------------------------------------------------
USE_GPU=false
if [[ "$GPU_MODE" == "force" ]]; then
    USE_GPU=true
    info "GPU mode: forced ON."
elif [[ "$GPU_MODE" == "none" ]]; then
    USE_GPU=false
    info "GPU mode: forced OFF (CPU only)."
else
    # Auto-detect NVIDIA GPU
    if command -v nvidia-smi &>/dev/null && nvidia-smi &>/dev/null; then
        GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1 || echo "NVIDIA GPU")
        USE_GPU=true
        info "GPU detected: $GPU_NAME -- enabling GPU acceleration."
    else
        warn "No NVIDIA GPU detected -- using CPU inference."
        warn "For GPU support: install nvidia-container-toolkit, then run with --gpu"
    fi
fi

# Verify NVIDIA Container Toolkit if GPU mode enabled
if [[ "$USE_GPU" == "true" ]]; then
    GPU_RC=0
    gpu_check || GPU_RC=$?
    if [[ "$GPU_RC" -eq 2 ]]; then
        # The card may be fine. Going on would install as if there were none.
        error "Could not download the image that tests the graphics card ($GPU_CHECK_IMAGE)."
        error "Docker said: $GPU_CHECK_ERROR"
        error "Check the internet connection and run this again, or use --no-gpu. Nothing has been installed."
        exit 1
    elif [[ "$GPU_RC" -ne 0 ]]; then
        warn "GPU mode requested but NVIDIA Container Toolkit may not be configured."
        warn "Docker said: $GPU_CHECK_ERROR"
        warn "Install: sudo apt install nvidia-container-toolkit"
        warn "Configure: sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker"
        warn "Falling back to CPU mode."
        USE_GPU=false
    fi
fi

# --- Detect RAM and recommend a base model -----------------------------------
# The user-facing chat model is always 'snflwr.ai'. It is built locally by
# this script as a wrapper around a base model (gemma4:e4b by default; the
# size/family is chosen from system RAM below, or pinned via BASE_MODEL).
section "Checking hardware"

TOTAL_RAM_GB=8
if [[ "$(uname)" == "Linux" ]]; then
    TOTAL_RAM_KB=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    TOTAL_RAM_GB=$(( TOTAL_RAM_KB / 1024 / 1024 ))
elif [[ "$(uname)" == "Darwin" ]]; then
    TOTAL_RAM_GB=$(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 ))
fi

# gemma4:e4b (~10 GB) is the default backbone as of 2026-06-17: it won the
# tutoring-quality backbone bake-off outright (best overall, K-2, math, and
# homework-integrity) at a fraction of the VRAM of the larger dense tiers,
# which couldn't even hold the production context on a 23 GB card.
#
# 2026-09-09: gemma4 is now the backbone on EVERY deployment, and only the SIZE
# VARIANT adapts to the hardware. The old ladder dropped to another family below 16GB,
# which quietly gave a smaller machine a different tutor — different persona
# adherence, different pedagogy, and none of the S9051B compliance work was
# measured against it. One family everywhere means the behaviour transfers.
#
# The old comment here said "no tiny gemma exists". It does: gemma4:e2b (7.2GB).
# gemma4 publishes no quant-suffixed tags (gemma4:e4b-q4_K_M etc. all 404), so
# it ships pre-quantized at Q4_K_M and adapting means choosing a variant.
#
# The ladder itself lives in resource_detection.recommend_base_model() so there
# is ONE source of truth and it is unit-tested (tests/test_resource_detection.py)
# rather than duplicated in shell. It sizes on VRAM when a GPU is present —
# that is where the model actually lives — and reserves room for llama-guard,
# because a classifier that cannot stay resident makes the safety pipeline fail
# closed and block children on harmless questions.
DETECTED_VRAM_GB=0
if [[ "${USE_GPU:-0}" == "1" ]] || command -v nvidia-smi >/dev/null 2>&1; then
    DETECTED_VRAM_GB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null \
                       | head -1 | awk '{printf "%.0f", $1/1024}')
    DETECTED_VRAM_GB=${DETECTED_VRAM_GB:-0}
fi
# recommend_base_model returns None when NOTHING supported fits. That is a hard
# stop, checked BEFORE any multi-GB pull: there is no safe smaller model to fall
# back to any more (gemma4:e2b was removed 2026-09-10 for measuring 9 points
# below e4b overall and 7 below on homework integrity). Silently installing a
# tutor we measured as worse at withholding homework answers is not an
# acceptable substitute for telling the operator their box is too small.
_UNSUPPORTED_MSG=""
RECOMMENDED_MODEL=$(cd "$SCRIPT_DIR" 2>/dev/null && python3 - "$TOTAL_RAM_GB" "$DETECTED_VRAM_GB" <<'PYEOF' 2>/dev/null
import sys
from resource_detection import recommend_base_model, unsupported_hardware_message
ram, vram = float(sys.argv[1]), float(sys.argv[2])
model = recommend_base_model(memory_gb=ram, vram_gb=vram)
if model is None:
    print("UNSUPPORTED " + unsupported_hardware_message(ram, vram))
else:
    print(model)
PYEOF
)

if [[ "$RECOMMENDED_MODEL" == UNSUPPORTED* ]]; then
    _UNSUPPORTED_MSG="${RECOMMENDED_MODEL#UNSUPPORTED }"
    RECOMMENDED_MODEL=""
elif [[ -z "$RECOMMENDED_MODEL" ]]; then
    # A python hiccup must not read as "unsupported" OR silently pick a model.
    error "could not compute a backbone recommendation (is python3 available and resource_detection.py importable?)"
    exit 1
fi

if [[ -n "$RECOMMENDED_MODEL" ]]; then
    info "RAM: ${TOTAL_RAM_GB}GB, VRAM: ${DETECTED_VRAM_GB}GB -- recommended base model: $RECOMMENDED_MODEL"
fi

# --- Resolve final base model ------------------------------------------------
# RESOLVED_MODEL holds the BASE model tag we'll pull. The user-facing
# wrapper is always called snflwr.ai (see "AI model" section below).
if [[ -n "$OLLAMA_MODEL_ARG" ]]; then
    RESOLVED_MODEL="$OLLAMA_MODEL_ARG"
    info "Base model override: $RESOLVED_MODEL"
    [[ -n "$_UNSUPPORTED_MSG" ]] && warn "$_UNSUPPORTED_MSG -- proceeding anyway because you named a model explicitly."
elif [[ -f "$ENV_FILE" ]] && grep -q "^BASE_MODEL=" "$ENV_FILE"; then
    RESOLVED_MODEL=$(grep "^BASE_MODEL=" "$ENV_FILE" | cut -d= -f2)
    info "Base model from $ENV_FILE: $RESOLVED_MODEL"
    [[ -n "$_UNSUPPORTED_MSG" ]] && warn "$_UNSUPPORTED_MSG -- proceeding anyway because $ENV_FILE pins BASE_MODEL."
elif [[ -n "$_UNSUPPORTED_MSG" ]]; then
    # Stop here, before pulling several GB of model onto a box that cannot serve it.
    error "$_UNSUPPORTED_MSG"
    exit 1
else
    RESOLVED_MODEL="$RECOMMENDED_MODEL"
fi

# --- Resolve the CERTIFIED tutor --------------------------------------------
# The ladder above picks a BASE variant by hardware. It is NOT the authority on
# what may be served: only a backbone with a sealed tutoring run may tutor, and
# core/serving_plan.py holds that registry. The two used to disagree in the worst
# direction -- on this very box the ladder picks gemma4:e4b (it reserves card
# space for a classifier that is CPU-pinned), so every deploy rebuilt an
# UNCERTIFIED `snflwr.ai` while the serving plan served a certified
# `snflwr.ai-31b` that had been built by hand. Ask the registry (2026-09-20).
#
# It also has to fit in the card memory that is FREE. Measured 2026-12-23 on a
# 24 GB card that drives a desktop: the tutor left 42 MiB, ran out of memory on
# its first load, and worked only because Ollama tried again.
CERT_ARGS=(--vram-gb "$DETECTED_VRAM_GB" --format tsv)
_OLLAMA_PAUSED=false
_resume_ollama() {
    [[ "$_OLLAMA_PAUSED" == "true" ]] || return 0
    _OLLAMA_PAUSED=false
    trap - EXIT
    docker start snflwr-ollama >/dev/null 2>&1 \
        || warn "Could not start the tutor again. Run:  docker start snflwr-ollama"
}
_cur_num_ctx=""
if [[ -f "$ENV_FILE" ]]; then
    _cur_num_ctx=$(sed -n 's/^INFERENCE_NUM_CTX=\([0-9][0-9]*\)$/\1/p' "$ENV_FILE" | head -1)
fi
if [[ -f "$ENV_FILE" ]] && grep -q "^SNFLWR_GPU_ARBITER_URL=." "$ENV_FILE"; then
    # The arbiter empties the card when the tutor asks for it, so what is free
    # now says nothing about what the tutor will get.
    info "A GPU arbiter shares this card; not checking free graphics memory."
else
    CERT_ARGS+=(--check-free --current-num-ctx "${_cur_num_ctx:-0}")
    # What an earlier install holds on the card is ours to replace, so stop its
    # Ollama while measuring. Unloading the models is not enough: after a start of
    # the computer the API loads them again, and a tutor that is still loading was
    # counted as another program using the card (measured 2026-12-24).
    if [[ "$(docker inspect -f '{{.State.Running}}' snflwr-ollama 2>/dev/null)" == "true" ]]; then
        info "Pausing the running tutor to measure the free graphics memory..."
        _OLLAMA_PAUSED=true
        trap _resume_ollama EXIT
        docker stop snflwr-ollama >/dev/null 2>&1 || warn "Could not pause the running tutor."
        sleep 2  # the driver frees the memory a moment later
    fi
fi
CERT_OUT=""
CERT_RC=0
CERT_OUT=$(cd "$SCRIPT_DIR" && python3 scripts/certified_tutor.py "${CERT_ARGS[@]}" 2>/dev/null) || CERT_RC=$?
_resume_ollama
CERT_MODEL=""
CERT_BASE=""
CERT_CTX=""
if [[ "$CERT_RC" -eq 0 && -n "$CERT_OUT" ]]; then
    CERT_MODEL=$(printf '%s' "$CERT_OUT" | cut -f1)
    CERT_BASE=$(printf '%s' "$CERT_OUT" | cut -f2)
    CERT_CTX=$(printf '%s' "$CERT_OUT" | cut -f3)
    info "Certified tutor for this hardware: ${CERT_MODEL} (built from ${CERT_BASE}, ${CERT_CTX}-token window)"
    # The certified base wins over the ladder for the TUTOR build. An explicit
    # --model override still wins over both, because an operator naming a model
    # is making a deliberate choice and is warned about it above.
    if [[ -z "$OLLAMA_MODEL_ARG" ]]; then
        RESOLVED_MODEL="$CERT_BASE"
    fi
elif [[ "$CERT_RC" -eq 3 ]]; then
    warn "$CERT_OUT"
    warn "Installing anyway: the dashboard, parent accounts and safety pipeline all work."
    warn "Tutoring stays OFF until this box has a card that fits a certified backbone."
elif [[ "$CERT_RC" -eq 4 ]]; then
    # Unlike a card that is too small, this is fixed by closing something. Going
    # on would switch tutoring off for good or freeze the desktop on first use.
    error "$CERT_OUT"
    error "Nothing has been changed."
    exit 1
else
    # Without an answer there is no tutor name to build or to write into
    # $ENV_FILE, so carrying on would finish an install that can never tutor and
    # blame the hardware for it. Nothing has been built or changed yet: stop.
    error "Could not determine which tutor this machine can run (rc=$CERT_RC)."
    error "See the cause with: python3 scripts/certified_tutor.py --vram-gb $DETECTED_VRAM_GB"
    exit 1
fi

# --- Resolve final port ------------------------------------------------------
RESOLVED_PORT="${WEBUI_PORT_ARG:-3000}"
if [[ -z "$WEBUI_PORT_ARG" ]] && [[ -f "$ENV_FILE" ]] && grep -q "^WEBUI_PORT=" "$ENV_FILE"; then
    RESOLVED_PORT=$(grep "^WEBUI_PORT=" "$ENV_FILE" | cut -d= -f2)
fi

# --- Generate .env.home if missing -------------------------------------------
section "Configuration"

_gen_secret() { python3 -c 'import secrets; print(secrets.token_hex(32))' 2>/dev/null \
               || openssl rand -hex 32; }

KEYS_ADDED=false
if [[ ! -f "$ENV_FILE" ]]; then
    KEYS_ADDED=true
    info "Generating $ENV_FILE with secure random secrets..."
    # It holds the database and signing keys: readable by this user only.
    install -m 600 /dev/null "$ENV_FILE"
    cat > "$ENV_FILE" <<EOF
# snflwr.ai Home Server Configuration
# Generated by deploy.sh on $(date)
# Keep this file private — it contains your security keys.

# The tutor the serving plan will serve. It must be a backbone with a sealed
# tutoring run (core/serving_plan.py CERTIFIED_BACKBONES); anything else and the
# quality floor disables tutoring rather than serve an unmeasured model. Written
# from the registry by deploy.sh -- do not hand-edit to a base model tag.
OLLAMA_DEFAULT_MODEL=${CERT_MODEL}

# Base model — the weights the tutor wrapper is built on top of, from the same
# registry. Override the whole choice with: ./deploy.sh --model <tag>
BASE_MODEL=${RESOLVED_MODEL}

# The tutor's context window in tokens, chosen from the graphics memory that was
# free at install time. deploy.sh keeps this value while it is certified and fits.
INFERENCE_NUM_CTX=${CERT_CTX}

# Web UI port (open http://localhost:${RESOLVED_PORT} when ready)
WEBUI_PORT=${RESOLVED_PORT}

# Who may use the address above, which is not encrypted. 127.0.0.1 means only
# this computer; phones, tablets and laptops use the HTTPS addresses that
# ./deploy.sh prints. If a device cannot be set up for HTTPS, change this to
# 0.0.0.0 and re-run ./deploy.sh. Chats and passwords from devices using that
# address can then be read by anyone on your network.
WEBUI_BIND=127.0.0.1

# The address of this computer on your home network is found automatically. If
# ./deploy.sh gets it wrong, set the right IP address or name here.
# HOME_HOST=192.168.1.50

# Image tags for externally-maintained components. Pinned for reproducibility
# and safety review. The guarded upgrader (./deploy.sh --upgrade <component>)
# bumps these, smoke-tests the new version, and rolls back on failure.
OWU_IMAGE_TAG=${OWU_RELEASE}
OLLAMA_IMAGE_TAG=${OLLAMA_RELEASE}

# Security keys (auto-generated — do not share these)
JWT_SECRET_KEY=$(_gen_secret)
INTERNAL_API_KEY=$(_gen_secret)
INTERNAL_API_KEY_CREATED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
WEBUI_SECRET_KEY=$(_gen_secret)
# Database encryption key (AES-256 at rest via SQLCipher).
# ⚠️ BACK THIS UP. If you lose it, all encrypted data is unrecoverable.
DB_ENCRYPTION_ENABLED=true
DB_ENCRYPTION_KEY=$(_gen_secret)
# Locks the key to names, emails and chats, on disk and in backups.
# ⚠️ BACK THIS UP too. Restoring on another computer needs both.
MASTER_KEY_PASSPHRASE=$(_gen_secret)

# Let anyone who can open the chat page make their own account. Leave this off:
# the owner account does not need it, and the owner adds everyone else.
ENABLE_SIGNUP=false

# Log level (INFO, DEBUG, WARNING)
LOG_LEVEL=INFO

# Email alerts to parents when a child may be at risk, and the consent emails
# children under 13 need. Set up with: ./deploy.sh --setup-email
SMTP_ENABLED=false
# SMTP_HOST=smtp.gmail.com
# SMTP_PORT=587
# SMTP_USERNAME=you@gmail.com
# SMTP_PASSWORD=your-app-password
# SMTP_FROM_EMAIL=snflwr@yourdomain.com
# ADMIN_EMAIL=parent@yourdomain.com
# An adult outside the family and the home, such as a school counselor. If a child says
# that a parent, grandparent or another adult at home is hurting them, or it is unclear
# who it was, this person gets an email and the parent account is told nothing. That
# includes about half of the reports about a coach, an uncle or a stranger. Left empty,
# no adult is told about any of these. They must not have an account here: nobody who can sign in is told. Mail sent
# from a parent's own mailbox can show up in its Sent folder, so use a separate one.
# SAFETY_CONTACT_EMAIL=
EOF
    info "Created $ENV_FILE"
else
    # Update base/port if overridden via flags
    if [[ -n "$OLLAMA_MODEL_ARG" ]]; then
        if grep -q "^BASE_MODEL=" "$ENV_FILE"; then
            sed -i.bak "s|^BASE_MODEL=.*|BASE_MODEL=${RESOLVED_MODEL}|" "$ENV_FILE"
            rm -f "$ENV_FILE.bak"
        else
            echo "BASE_MODEL=${RESOLVED_MODEL}" >> "$ENV_FILE"
        fi
    fi
    # OLLAMA_MODEL is NO LONGER MAINTAINED HERE. Nothing reads it: the serving
    # plan reads OLLAMA_DEFAULT_MODEL (core/serving_plan.py
    # _configured_tutor_model), and a repo-wide search finds no other consumer.
    # This block used to pin OLLAMA_MODEL=snflwr.ai carefully while never writing
    # the variable that decides whether the box tutors at all. Existing lines are
    # left alone rather than deleted, in case an operator's own tooling reads it.
    #
    # ALWAYS reconcile the tutor, not only when --model was passed: an install
    # from before the quality floor carries a BASE_MODEL pin and no
    # OLLAMA_DEFAULT_MODEL, which is precisely the box that silently cannot tutor.
    if [[ -n "$CERT_MODEL" ]]; then
        if grep -q "^OLLAMA_DEFAULT_MODEL=" "$ENV_FILE"; then
            _cur_tutor=$(grep "^OLLAMA_DEFAULT_MODEL=" "$ENV_FILE" | head -1 | cut -d= -f2-)
            if [[ "$_cur_tutor" != "$CERT_MODEL" ]]; then
                info "Reconciling OLLAMA_DEFAULT_MODEL: ${_cur_tutor:-<empty>} -> ${CERT_MODEL} (certified)"
                sed -i.bak "s|^OLLAMA_DEFAULT_MODEL=.*|OLLAMA_DEFAULT_MODEL=${CERT_MODEL}|" "$ENV_FILE"
                rm -f "$ENV_FILE.bak"
            fi
        else
            info "Adding OLLAMA_DEFAULT_MODEL=${CERT_MODEL} to $ENV_FILE (the certified tutor)"
            echo "OLLAMA_DEFAULT_MODEL=${CERT_MODEL}" >> "$ENV_FILE"
        fi
        # The API sends this window and the wrapper is built with it, so both
        # have to come from the same measurement.
        if [[ "$_cur_num_ctx" != "$CERT_CTX" ]]; then
            info "Setting INFERENCE_NUM_CTX: ${_cur_num_ctx:-<unset>} -> ${CERT_CTX}"
            if grep -q "^INFERENCE_NUM_CTX=" "$ENV_FILE"; then
                sed -i.bak "s|^INFERENCE_NUM_CTX=.*|INFERENCE_NUM_CTX=${CERT_CTX}|" "$ENV_FILE"
                rm -f "$ENV_FILE.bak"
            else
                echo "INFERENCE_NUM_CTX=${CERT_CTX}" >> "$ENV_FILE"
            fi
        fi
        # The tutor wrapper is built from the certified base; a stale BASE_MODEL
        # pin from the ladder era is what made the two disagree.
        if [[ -z "$OLLAMA_MODEL_ARG" ]] && grep -q "^BASE_MODEL=" "$ENV_FILE"; then
            _cur_base=$(grep "^BASE_MODEL=" "$ENV_FILE" | head -1 | cut -d= -f2-)
            if [[ "$_cur_base" != "$CERT_BASE" ]]; then
                info "Reconciling BASE_MODEL: ${_cur_base:-<empty>} -> ${CERT_BASE} (what ${CERT_MODEL} is built from)"
                sed -i.bak "s|^BASE_MODEL=.*|BASE_MODEL=${CERT_BASE}|" "$ENV_FILE"
                rm -f "$ENV_FILE.bak"
            fi
        fi
    fi
    if [[ -n "$WEBUI_PORT_ARG" ]]; then
        if grep -q "^WEBUI_PORT=" "$ENV_FILE"; then
            sed -i.bak "s|^WEBUI_PORT=.*|WEBUI_PORT=${RESOLVED_PORT}|" "$ENV_FILE"
            rm -f "$ENV_FILE.bak"
        else
            echo "WEBUI_PORT=${RESOLVED_PORT}" >> "$ENV_FILE"
        fi
    fi
    # Added once and never replaced: a key file locked with it needs it to open.
    if ! grep -Eq '^MASTER_KEY_PASSPHRASE=.' "$ENV_FILE"; then
        printf '\n# Locks the key to names, emails and chats, on disk and in backups.\n# BACK THIS UP together with DB_ENCRYPTION_KEY.\nMASTER_KEY_PASSPHRASE=%s\n' "$(_gen_secret)" >> "$ENV_FILE"
        KEYS_ADDED=true
    fi
    info "Using existing $ENV_FILE"
fi

chmod 600 "$ENV_FILE"

# --- Time zone ---------------------------------------------------------------
# A child's daily limit starts again at midnight, and containers run on UTC, so
# tell them this computer's zone. A zone already in the file is left alone.
host_timezone() {
    local link
    link=$(readlink /etc/localtime 2>/dev/null || true)
    if [[ "$link" == *zoneinfo/* ]]; then
        echo "${link##*zoneinfo/}"
    elif [[ -s /etc/timezone ]]; then
        head -1 /etc/timezone
    fi
}
if ! grep -Eq '^SNFLWR_TIMEZONE=.' "$ENV_FILE"; then
    HOST_TZ=$(host_timezone)
    if [[ -n "$HOST_TZ" ]]; then
        sed -i.bak '/^SNFLWR_TIMEZONE=$/d' "$ENV_FILE" && rm -f "$ENV_FILE.bak"
        printf "\n# Your time zone. Children's daily limits start again at midnight here.\nSNFLWR_TIMEZONE=%s\n" "$HOST_TZ" >> "$ENV_FILE"
        info "Daily limits will start again at midnight, $HOST_TZ time."
    else
        warn "Could not tell this computer's time zone, so daily limits will start again at"
        warn "midnight UTC. Set SNFLWR_TIMEZONE in $ENV_FILE, e.g. America/New_York."
    fi
fi

# Installs from before the version was written down: keep the one that runs until the
# guarded upgrade below.
if ! grep -Eq '^OWU_IMAGE_TAG=.' "$ENV_FILE"; then
    RUNNING_OWU=$(docker inspect snflwr-frontend --format '{{.Config.Image}}' 2>/dev/null || true)
    [[ "$RUNNING_OWU" == *open-webui:v* ]] || RUNNING_OWU=":$OWU_RELEASE"
    printf '\nOWU_IMAGE_TAG=%s\n' "${RUNNING_OWU##*:}" >> "$ENV_FILE"
fi

# --- Newer Ollama ------------------------------------------------------------
# $ENV_FILE keeps the version of Ollama that is installed. An older one than this release
# was tested with is replaced. It keeps the models as they are, so there is nothing to go
# back to but the version, and a newer one that the family chose stays.
INSTALLED_OLLAMA=$(grep '^OLLAMA_IMAGE_TAG=' "$ENV_FILE" | head -1 | cut -d= -f2- || true)
if [[ -z "$INSTALLED_OLLAMA" ]]; then
    printf '\nOLLAMA_IMAGE_TAG=%s\n' "$OLLAMA_RELEASE" >> "$ENV_FILE"
elif [[ "$INSTALLED_OLLAMA" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$INSTALLED_OLLAMA" != "$OLLAMA_RELEASE" \
        && "$(printf '%s\n' "$INSTALLED_OLLAMA" "$OLLAMA_RELEASE" | sort -V | head -1)" == "$INSTALLED_OLLAMA" ]]; then
    section "Updating Ollama"
    info "Downloading Ollama $OLLAMA_RELEASE, about 4 GB..."
    # Fetched before anything changes: without it the tutor would not start again.
    if docker pull "ollama/ollama:$OLLAMA_RELEASE"; then
        sed -i.bak "s|^OLLAMA_IMAGE_TAG=.*|OLLAMA_IMAGE_TAG=$OLLAMA_RELEASE|" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
        info "Ollama will be $OLLAMA_RELEASE from the next start on, which follows now."
    else
        warn "Ollama $OLLAMA_RELEASE could not be downloaded, so $INSTALLED_OLLAMA stays for now."
        warn "Run ./deploy.sh again to try once more."
    fi
fi

# The chat page keeps its own copy of every chat, in a database with its own key.
python3 "$SCRIPT_DIR/scripts/home_setup.py" chat-key --env-file "$ENV_FILE"

# The Study Vault's notes editor shows every child's notes, so it needs a password.
python3 "$SCRIPT_DIR/scripts/home_setup.py" notes-key --env-file "$ENV_FILE"

# Installs from before the HTTPS gateway have no WEBUI_BIND, and their devices
# use plain HTTP. Leave that working and say how to finish the move.
LEGACY_HTTP=false
if ! grep -Eq '^WEBUI_BIND=.' "$ENV_FILE"; then
    LEGACY_HTTP=true
fi

# Point the HTTPS gateway and email links at this computer's current address.
python3 "$SCRIPT_DIR/scripts/home_setup.py" network --env-file "$ENV_FILE"

section "Safety alert emails"
if [[ "$SETUP_EMAIL" == "true" ]]; then
    python3 "$SCRIPT_DIR/scripts/home_setup.py" email --env-file "$ENV_FILE" --force || {
        error "Email alerts were not set up."
        exit 1
    }
else
    python3 "$SCRIPT_DIR/scripts/home_setup.py" email --env-file "$ENV_FILE"
fi
if [[ "$SETUP_CONTACT" == "true" ]]; then
    python3 "$SCRIPT_DIR/scripts/home_setup.py" contact --env-file "$ENV_FILE" --force || {
        error "No adult outside the home was named."
        exit 1
    }
else
    python3 "$SCRIPT_DIR/scripts/home_setup.py" contact --env-file "$ENV_FILE"
fi

# Export env vars for compose
set -a
# shellcheck source=/dev/null
source "$ENV_FILE"
set +a

# --- Pre-flight port check ---------------------------------------------------
section "Checking ports"

check_port "$RESOLVED_PORT" "Web UI"
check_port "${API_HOST_PORT:-39150}" "Safety API"
check_port "${GATEWAY_CHAT_PORT:-3443}" "HTTPS chat"
check_port "${GATEWAY_DASHBOARD_PORT:-3444}" "HTTPS parent dashboard"
check_port "${GATEWAY_SETUP_PORT:-3080}" "Device setup page"
info "Ports are available."

# --- Build snflwr-api image --------------------------------------------------
section "Building images"

# Tag the image that is serving RIGHT NOW, before the build overwrites :latest.
# Taken after the build this would tag the new image and be worthless.
if docker image inspect snflwr-api:latest >/dev/null 2>&1; then
    ROLLBACK_TAG="rollback-$(date +%Y%m%d-%H%M%S)"
    docker tag snflwr-api:latest "snflwr-api:$ROLLBACK_TAG" 2>/dev/null \
        && info "Rollback image tagged: snflwr-api:$ROLLBACK_TAG"
fi

info "Building snflwr-api image (first build takes ~2 min)..."
docker build \
    -f docker/Dockerfile \
    -t snflwr-api:latest \
    . \
    --quiet \
    && info "snflwr-api image ready." \
    || { error "Image build failed. Run with DOCKER_BUILDKIT=1 for verbose output."; exit 1; }

info "Building the chat page image (the first download is several GB)..."
BUILD_ARGS=()
[[ "$ACTION" == "update" ]] && BUILD_ARGS=(--pull)
$(compose_cmd "$USE_GPU") build ${BUILD_ARGS[@]+"${BUILD_ARGS[@]}"} --quiet open-webui \
    && info "Chat page image ready." \
    || { error "The chat page image could not be built. Nothing that is running was changed."; exit 1; }

# --- Preflight: can this config actually open the database? -------------------
# On 2026-09-12 a deploy that pointed the home stack at .env (the DEV config,
# which targets a plaintext dev database under a different key) replaced the
# healthy container and only then discovered it could not read production. The
# app's fail-closed checks were correct; they simply run too late to help.
# Verify the same thing first, in a throwaway container that writes nothing.
section "Preflight"

DATA_VOLUME="${DATA_VOLUME:-compose_snflwr-home-data}"
if docker volume inspect "$DATA_VOLUME" >/dev/null 2>&1; then
    info "Checking that $ENV_FILE opens the production database..."
    # Without the image's entrypoint, which gives up root: only root can read a
    # database that was just restored, until the first start changes its owner.
    if docker run --rm \
        --env-file "$ENV_FILE" \
        -e PREFLIGHT_ENV_LABEL="$ENV_FILE" \
        -v "$DATA_VOLUME":/realdata:ro \
        --entrypoint python \
        snflwr-api:latest \
        scripts/preflight_db_key.py --db /realdata/snflwr.db 2>&1 \
        | without_log_lines
    then
        info "Database credentials verified."
    else
        error "Preflight FAILED — refusing to touch the running container."
        error "The currently deployed service is untouched and still serving."
        exit 1
    fi
else
    info "No $DATA_VOLUME volume yet — first deploy, nothing to verify."
fi

# --- Start or update services ------------------------------------------------
section "Starting services"

CMD=$(compose_cmd "$USE_GPU")

if [[ "$ACTION" == "update" ]]; then
    info "Pulling latest images..."
    $CMD pull ollama 2>/dev/null || true
fi

info "Starting containers (daemon mode)..."
# Not the gateway yet. Open WebUI makes the first person to sign up the
# administrator, so other devices stay out until the owner account exists.
$CMD up -d --remove-orphans --scale snflwr-gateway=0

# --- Wait for snflwr-api health ----------------------------------------------
section "Waiting for startup"

API_PORT="${API_PORT:-39150}"
WEBUI_PORT="${RESOLVED_PORT}"
MAX_WAIT=120
ELAPSED=0

printf "  Waiting for API"
# Use the container's own healthcheck status — the snflwr-api image has no
# curl, so polling with `docker exec ... curl` here always failed and aborted
# the rest of deploy (model build + Open WebUI proxy wiring never ran).
while [[ "$(docker inspect snflwr-api --format '{{.State.Health.Status}}' 2>/dev/null)" != "healthy" ]]; do
    sleep 3
    ELAPSED=$(( ELAPSED + 3 ))
    printf "."
    if [[ $ELAPSED -ge $MAX_WAIT ]]; then
        echo ""
        error "API did not start within ${MAX_WAIT}s."
        error "Check logs: ./deploy.sh --logs"
        exit 1
    fi
done
echo ""
info "API is healthy."

wait_for_webui() {
    printf "  Waiting for Open WebUI"
    ELAPSED=0
    while ! curl -sf "http://localhost:${WEBUI_PORT}" &>/dev/null; do
        sleep 3
        ELAPSED=$(( ELAPSED + 3 ))
        printf "."
        if [[ $ELAPSED -ge $MAX_WAIT ]]; then
            echo ""
            warn "Open WebUI not yet reachable at port ${WEBUI_PORT} — may still be starting."
            break
        fi
    done
    echo ""
}
wait_for_webui

# --- Chat database encryption ------------------------------------------------
CHAT_DB_STATE=$(docker exec snflwr-frontend python -m snflwr_chat_db status 2>/dev/null || echo unknown)
if [[ "$CHAT_DB_STATE" == "encrypted" ]]; then
    info "The chat database is encrypted."
elif [[ "${CHAT_DB_ENCRYPTION_ENABLED:-true}" == "false" ]]; then
    warn "The chat database is not encrypted, because CHAT_DB_ENCRYPTION_ENABLED=false."
else
    warn "The chat database is NOT encrypted. No chats were lost. The reason:"
    docker logs --tail 400 snflwr-frontend 2>&1 | grep -F '[chat-db]' | tail -3 | sed 's/^/      /' || true
    warn "Once that is fixed, try again with:  docker restart snflwr-frontend"
fi

# Upgrades by earlier releases left copies of it here, the oldest ones unencrypted.
OLD_CHAT_COPIES=$(ls -d "${TMPDIR:-/tmp}"/snflwr-owui-webui.db.pre-upgrade.*.bak 2>/dev/null || true)
if [[ -n "$OLD_CHAT_COPIES" ]]; then
    warn "Copies of the chats from earlier upgrades are still here:"
    sed 's/^/      /' <<< "$OLD_CHAT_COPIES"
    warn "Delete them once you have seen that the chats are in the chat page."
fi

# --- Owner account -----------------------------------------------------------
# Asked for here, while someone is at the keyboard, not after the long download.
section "Owner account"

# An older install that nobody has claimed yet: whoever opens the plain-HTTP
# address first would own it. No account exists, so closing it cuts nobody off.
WEBUI_CONFIG=$(curl -sf "http://localhost:${WEBUI_PORT}/api/config" || true)
if [[ "$LEGACY_HTTP" == "true" && "$WEBUI_CONFIG" == *'"onboarding":true'* ]]; then
    info "Closing the unencrypted address until the owner account exists..."
    printf '\n# Added by deploy.sh: see docs/guides/HOME_NETWORK_ACCESS.md\nWEBUI_BIND=127.0.0.1\n' >> "$ENV_FILE"
    export WEBUI_BIND=127.0.0.1
    LEGACY_HTTP=false
    $CMD up -d open-webui
    wait_for_webui
fi

OWNER_RC=0
python3 "$SCRIPT_DIR/scripts/home_setup.py" owner \
    --webui-url "http://localhost:${WEBUI_PORT}" \
    --api-url "http://localhost:${API_HOST_PORT:-39150}" || OWNER_RC=$?
if [[ $OWNER_RC -eq 0 ]]; then
    info "Owner account exists."
elif [[ $OWNER_RC -eq 3 ]]; then
    warn "No owner account yet, so other devices cannot connect."
else
    warn "HTTPS for other devices stays off until this is fixed. Then re-run ./deploy.sh"
fi

# --- Pull base model + build snflwr.ai wrapper -------------------------------
section "AI model"

# ---- The ollama container can silently LOSE its GPU ---------------------------
# Measured 2026-09-14: `nvidia-smi` inside snflwr-ollama failed with
#   Failed to initialize NVML: Unknown Error
# while the container reported healthy and ollama answered requests normally. Every
# model then served from CPU. The tutor went from 0.4 s warm to ~250 s, with no
# error anywhere, and hours were spent blaming co-tenant contention and placement
# policy before anyone checked whether the GPU was reachable AT ALL.
#
# This is NOT the same as "the GPU is busy". A full card is handled by the CPU
# fallback in the transport and is correct behaviour. This checks the narrower,
# silent case: the HOST has a GPU but the CONTAINER cannot see one.
#
# A `docker restart snflwr-ollama` restores it, which is why the remedy is printed
# rather than the deploy just dying.
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    if docker exec snflwr-ollama nvidia-smi -L >/dev/null 2>&1; then
        info "GPU visible inside snflwr-ollama."
    else
        warn "HOST HAS A GPU BUT snflwr-ollama CANNOT SEE IT."
        warn "Every model will serve from CPU (~250s per tutor turn) with no error."
        warn "Attempting an automatic restart of snflwr-ollama..."
        docker restart snflwr-ollama >/dev/null 2>&1 || true
        sleep 15
        if docker exec snflwr-ollama nvidia-smi -L >/dev/null 2>&1; then
            info "GPU access restored by restarting snflwr-ollama."
        else
            error "snflwr-ollama still cannot see the GPU after a restart."
            error "The tutor will run on CPU. Check the NVIDIA container runtime:"
            error "  docker exec snflwr-ollama nvidia-smi -L"
            error "  docker inspect snflwr-ollama --format '{{.HostConfig.DeviceRequests}}'"
        fi
    fi

    # The check above runs ONCE, at deploy time. The loss it catches recurs: on
    # 2026-09-16 apt-daily-upgrade ran `systemctl daemon-reload` at 06:57 and the
    # tutor served from CPU for ~6 hours afterwards. scripts/gpu_watchdog.sh heals
    # it, but only start_snflwr.sh ever started it -- a docker deploy had none.
    # Schedule it here, with cron or a systemd timer. SNFLWR_GPU_WATCHDOG=off opts out
    # (and removes the entry).
    if bash "$SCRIPT_DIR/scripts/install_gpu_watchdog.sh"; then
        info "GPU watchdog scheduled (every 2 min) -- logs/gpu_watchdog.log"
    else
        warn "Could not schedule the GPU watchdog; a mid-life GPU loss will not self-heal."
    fi
fi

# BASE_MODEL is the actual base-model weight file. WRAPPED_MODEL is the
# user-facing chat model — built locally as a wrapper around the base.
BASE_MODEL="${BASE_MODEL:-${RESOLVED_MODEL}}"
# The wrapper name comes from the certified registry so that what gets BUILT is
# what the serving plan will actually serve. Hardcoding `snflwr.ai` here is what
# produced a box whose every deploy built a tutor the floor then refused.
WRAPPED_MODEL="${CERT_MODEL:-snflwr.ai}"

# A box with no certified fit is not going to tutor whatever we build, so do not
# spend several GB of somebody's bandwidth proving it. The floor has already
# decided; the operator was told why above. Everything else -- dashboard, parent
# accounts, the safety pipeline -- installs normally.
if [[ -z "$CERT_MODEL" ]]; then
    warn "Skipping the tutor model build: no certified backbone fits this hardware."
    warn "Nothing to pull. Re-run ./deploy.sh on a box with a larger card to enable tutoring."
else

# Pull the base model if not already present
if docker exec snflwr-ollama ollama list 2>/dev/null \
        | awk 'NR>1 {print $1}' | grep -Fxq "$BASE_MODEL"; then
    info "Base model '$BASE_MODEL' already downloaded."
else
    info "Downloading base model '$BASE_MODEL' (this may take several minutes on first run)..."
    if ! docker exec snflwr-ollama ollama pull "$BASE_MODEL"; then
        error "Base model pull failed."
        error "Check 'docker logs snflwr-ollama' and re-run ./deploy.sh"
        exit 1
    fi
    info "Base model '$BASE_MODEL' ready."
fi

# Pull the SAFETY model (the semantic safety classifier — IBM Granite Guardian).
# Without it, the pipeline's ML classifier self-disables and only deterministic
# pattern stages protect (or blocks when SAFETY_CLASSIFIER_REQUIRED=true).
# Override with SAFETY_MODEL in the environment.
SAFETY_MODEL="${SAFETY_MODEL:-granite4.1-guardian:8b-q4_K_M}"
if docker exec snflwr-ollama ollama list 2>/dev/null \
        | awk 'NR>1 {print $1}' | grep -Fxq "$SAFETY_MODEL"; then
    info "Safety model '$SAFETY_MODEL' already downloaded."
else
    # A "-cpu" variant is BUILT from its public base, not pulled -- `ollama pull
    # granite4.1-guardian-cpu` fails because no such public model exists. CPU-pinning
    # keeps the classifier off a card that holds only one big model, so it is never
    # evicted by the tutor.
    case "$SAFETY_MODEL" in
        *-cpu|*-cpu:*)
            _safety_prefix="$(printf '%s' "$SAFETY_MODEL" | sed 's/-cpu.*$//')"
            case "$_safety_prefix" in
                granite4.1-guardian) SAFETY_BASE="granite4.1-guardian:8b-q4_K_M" ;;
                *)                   SAFETY_BASE="${_safety_prefix}:8b" ;;
            esac
            info "Safety model '$SAFETY_MODEL' is a local CPU-pinned variant; building from '$SAFETY_BASE'."
            if ! docker exec snflwr-ollama ollama list 2>/dev/null \
                    | awk 'NR>1 {print $1}' | grep -Fxq "$SAFETY_BASE"; then
                docker exec snflwr-ollama ollama pull "$SAFETY_BASE" \
                    || warn "Base '$SAFETY_BASE' pull failed; CPU variant cannot be built."
            fi
            # `ollama create -f -` (Modelfile on stdin) is NOT supported -- it
            # fails with "no Modelfile or safetensors files found". Write a real
            # file into the container and pass its PATH, the same way the tutor
            # build below does. This was silently broken: the create failed, the
            # classifier fell back to the GPU base via _find_model(), and safety
            # kept working while quietly losing the eviction-immunity that is the
            # entire point of the CPU pin.
            _guard_mf="$(mktemp)"
            printf 'FROM %s\nPARAMETER num_gpu 0\nPARAMETER temperature 0\n' \
                "$SAFETY_BASE" > "$_guard_mf"
            docker cp "$_guard_mf" snflwr-ollama:/tmp/safety-cpu.modelfile >/dev/null 2>&1
            rm -f "$_guard_mf"
            docker exec snflwr-ollama ollama create "$SAFETY_MODEL" \
                -f /tmp/safety-cpu.modelfile >/dev/null 2>&1 || true
            # Verify by PRESENCE, not by exit code: the failing form above still
            # printed progress and the error only reached stderr, which was
            # discarded -- so the build looked like it had merely "warned".
            if docker exec snflwr-ollama ollama list 2>/dev/null \
                    | awk 'NR>1 {print $1}' | grep -Fxq "$SAFETY_MODEL"; then
                info "Safety model '$SAFETY_MODEL' built (CPU-pinned) — semantic classifier enabled."
            else
                warn "Could not build '$SAFETY_MODEL'."
                warn "The classifier will FALL BACK to '$SAFETY_BASE' on the GPU,"
                warn "which is evictable and cold-loads for ~2m27s after an eviction."
                warn "Set SAFETY_MODEL=$SAFETY_BASE to make that explicit."
            fi
            ;;
        *)
            info "Downloading safety model '$SAFETY_MODEL' (enables the semantic safety layer)..."
            if docker exec snflwr-ollama ollama pull "$SAFETY_MODEL"; then
                info "Safety model '$SAFETY_MODEL' ready — semantic classifier enabled."
            else
                # Without it every child's message is refused, so there is no
                # working install to finish.
                error "The safety model '$SAFETY_MODEL' could not be downloaded."
                error "Children cannot chat without it. Check your internet connection"
                error "and disk space, then re-run ./deploy.sh"
                exit 1
            fi
            ;;
    esac
fi

# Pull the DISCLOSURE model: it notices a child telling us about abuse, grooming
# or self-harm in words the pattern list misses (it caught 18 of the 19 it was
# shown, the patterns 9 of 23). Nothing fetched it until 2026-12-23. The API then
# gets a 404 on every turn, and a missed disclosure looks like an ordinary chat.
# It is not optional, so a failed download stops the install.
DISCLOSURE_MODEL="${DISCLOSURE_MODEL:-gemma4:e4b}"
if docker exec snflwr-ollama ollama list 2>/dev/null \
        | awk 'NR>1 {print $1}' | grep -Fxq "$DISCLOSURE_MODEL"; then
    info "Disclosure model '$DISCLOSURE_MODEL' already downloaded."
else
    info "Downloading '$DISCLOSURE_MODEL' (notices when a child is telling us about harm)..."
    if ! docker exec snflwr-ollama ollama pull "$DISCLOSURE_MODEL"; then
        error "The disclosure model '$DISCLOSURE_MODEL' could not be downloaded."
        error "Without it, a child telling the tutor about abuse or grooming can go"
        error "unnoticed. Check your internet connection and disk space, then re-run"
        error "./deploy.sh"
        exit 1
    fi
    info "Disclosure model '$DISCLOSURE_MODEL' ready."
fi

# Both safety models run on the processor, next to the tutor on the card.
# Measured 2026-12-23 with Ollama 0.30.9: 7.8 GB and 6.5 GB of memory.
if [[ "${TOTAL_RAM_GB:-0}" -gt 0 && "$TOTAL_RAM_GB" -lt 20 ]]; then
    warn "This computer has ${TOTAL_RAM_GB} GB of memory. The two safety models need"
    warn "about 14 GB of it, so replies may be slow or refused. 24 GB or more is better."
fi

# Pull the homework-gate model, if one is named. Without it, word patterns decide
# what is homework, and they miss more. "tutor" and "none" are not models.
GATE_TO_PULL="${GUIDANCE_GATE_MODEL:-}"
case "$GATE_TO_PULL" in [Tt]utor | [Nn]one) GATE_TO_PULL="" ;; esac
if [[ -n "$GATE_TO_PULL" ]]; then
    if docker exec snflwr-ollama ollama list 2>/dev/null \
            | awk 'NR>1 {print $1}' | grep -Fxq "$GATE_TO_PULL"; then
        info "Homework-gate model '$GATE_TO_PULL' already present."
    else
        info "Downloading homework-gate model '$GATE_TO_PULL'..."
        if docker exec snflwr-ollama ollama pull "$GATE_TO_PULL"; then
            info "Homework-gate model ready."
        else
            warn "Gate model pull failed — the homework gate will fall back to the regex,"
            warn "which measured 65-74% recall against the gate's 96.9%. Re-run to retry."
        fi
    fi
fi

# Build (or rebuild) the snflwr.ai wrapper. This is what kids see in the
# chat dropdown — it bundles the K-12 STEM tutor system prompt, sampling
# parameters (incl. repeat_penalty to prevent reasoning loops), and safety
# stop sequences from models/Snflwr_AI_Kids.modelfile on top of the base.
info "Building '${WRAPPED_MODEL}' on top of '${BASE_MODEL}'..."
MODELFILE_SRC="${SCRIPT_DIR}/models/Snflwr_AI_Kids.modelfile"
if [[ ! -f "$MODELFILE_SRC" ]]; then
    error "Modelfile not found at $MODELFILE_SRC"
    exit 1
fi

# Substitute FROM line so the modelfile points at whatever base we resolved
TMP_MODELFILE="$(mktemp)"
sed "s|^FROM .*|FROM ${BASE_MODEL}|" "$MODELFILE_SRC" > "$TMP_MODELFILE"

# Bake the context window this deployment actually serves.
#
# The committed PARAMETER num_ctx is what ANY caller gets that does not send
# the API's per-request override -- `ollama run`, a debug script, a new code
# path that forgets. It was 8192, which cannot hold a minimal turn: measured
# 2026-09-24, one character of student text evaluates 8,297 prompt tokens
# against this system prompt. Ollama does not refuse, it context-shifts
# (n_keep = 4), so the safety instructions are silently truncated off the
# front and the turn is served anyway.
#
# COMPUTED, never hardcoded -- same rule as num_gpu below. A certified backbone
# gets the window the API will send, which is INFERENCE_NUM_CTX from $ENV_FILE
# (exported above). Any other value makes Ollama reload the whole model when the
# two kinds of caller alternate, and can overfill the card.
TUTOR_NUM_CTX=$(cd "$SCRIPT_DIR" 2>/dev/null; python3 -c "
from core.serving_plan import baked_num_ctx_for
from resource_detection import recommend_num_ctx
ctx = baked_num_ctx_for('${WRAPPED_MODEL}')
print(ctx or recommend_num_ctx(${TOTAL_RAM_GB:-0}, vram_gb=${DETECTED_VRAM_GB:-0}, model_tag='${BASE_MODEL}'))
" 2>/dev/null)
if [[ -n "$TUTOR_NUM_CTX" && "$TUTOR_NUM_CTX" =~ ^[0-9]+$ ]]; then
    sed -i.bak "s|^PARAMETER num_ctx .*|PARAMETER num_ctx ${TUTOR_NUM_CTX}|" "$TMP_MODELFILE"
    rm -f "$TMP_MODELFILE.bak"
    info "tutor context window baked at ${TUTOR_NUM_CTX}"
else
    warn "could not compute num_ctx; leaving the committed value in the Modelfile"
fi

# gemma4:e4b ships `PARAMETER num_gpu 0` in its OWN manifest, and `FROM` inherits
# it, so without this line the tutor runs on CPU even on a machine with a large
# idle GPU — about 20x slower, and silent. Found 2026-09-09 on a 23GB card.
#
# The value is COMPUTED, never hardcoded: forcing all layers onto a card too
# small for them means the runner will not start, and a slow tutor beats no
# tutor. recommend_num_gpu() returns 0 whenever the fit is not comfortable.
NUM_GPU_LAYERS=$(cd "$SCRIPT_DIR" 2>/dev/null; python3 -c "
from resource_detection import recommend_num_gpu
print(recommend_num_gpu('${BASE_MODEL}', vram_gb=${DETECTED_VRAM_GB:-0}))
" 2>/dev/null)
if [[ -n "$NUM_GPU_LAYERS" ]]; then
    printf '\nPARAMETER num_gpu %s\n' "$NUM_GPU_LAYERS" >> "$TMP_MODELFILE"
    if [[ "$NUM_GPU_LAYERS" == "0" ]]; then
        info "tutor will run on CPU (no GPU detected, or too little VRAM for ${BASE_MODEL})"
    else
        info "tutor will run on the GPU (overriding the num_gpu 0 inherited from ${BASE_MODEL})"
    fi
fi

if ! docker cp "$TMP_MODELFILE" snflwr-ollama:/tmp/snflwr.ai.modelfile; then
    rm -f "$TMP_MODELFILE"
    error "Failed to copy modelfile into snflwr-ollama"
    exit 1
fi
rm -f "$TMP_MODELFILE"

if docker exec snflwr-ollama ollama create "$WRAPPED_MODEL" \
        -f /tmp/snflwr.ai.modelfile >/dev/null 2>&1; then
    info "'${WRAPPED_MODEL}' built successfully."
else
    error "Failed to build '${WRAPPED_MODEL}' from '${BASE_MODEL}'."
    error "Try 'docker exec snflwr-ollama ollama create ${WRAPPED_MODEL} -f /tmp/snflwr.ai.modelfile' to see the error"
    exit 1
fi

fi  # end: a certified backbone fits this hardware

# --- Post-deploy: does the RUNNING container have what we just built? ---------
# Healthy only means it answers /health. It does not mean the image carries the
# fix that motivated the deploy -- after PR #243 the live container served the
# OLD homework gate while every artefact in the repo said otherwise.
#
# It has to run after the model section: it asks the safety classifier and the
# reveal confirm to do their jobs, and on a first install neither model exists
# until that section has downloaded them.
info "Verifying shipped safety behaviour in the running container..."
SMOKE_ARGS=()
if [[ -z "$CERT_MODEL" ]]; then
    # No model was downloaded because this hardware cannot tutor. The check skips
    # the absent models only if the running API agrees and refuses to tutor.
    SMOKE_ARGS+=(--tutoring-off)
fi
# Notes for whoever develops snflwr.ai: how the tutor was graded, and how to time it.
[[ "${SNFLWR_DEVELOPER:-}" == "1" ]] || SMOKE_ARGS+=(--no-notes)
SMOKE_RC=0
docker exec snflwr-api python scripts/postdeploy_smoke.py \
    ${SMOKE_ARGS[@]+"${SMOKE_ARGS[@]}"} 2>&1 | without_log_lines || SMOKE_RC=$?
if [[ $SMOKE_RC -eq 0 ]]; then
    info "Shipped behaviour verified."
elif [[ $SMOKE_RC -eq 3 ]]; then
    # NEITHER verified NOR broken. A contended GPU stops the confirm self-test
    # from running at all; on 2026-09-24 that was reported as "serving the wrong
    # code" and told the operator to roll back a child-safety fix. It must also
    # not be reported as success -- the check did not run.
    warn "SAFETY BEHAVIOUR NOT VERIFIED: a check could not run, usually because another"
    warn "program was using the graphics card. This install is NOT confirmed safe and is"
    warn "NOT known broken. Close that program and run the check again before any child"
    warn "uses it:"
    warn "  docker exec snflwr-api python scripts/postdeploy_smoke.py"
elif [[ $SMOKE_RC -eq 4 ]]; then
    # Too early, or too little memory. The version before would not do better, so
    # no advice to go back to it. A family that installs for the first time has none.
    error "The AI models did not all load, so the safety checks could not finish."
    error "The installed version is not the cause."
    error "Wait a few minutes, then run ./deploy.sh again. It continues from here."
    error "If this happens again, close other programs that use the graphics card or"
    error "a lot of memory, and look for the reason with:  docker logs snflwr-ollama"
    exit 1
else
    error "The running container does NOT have the expected safety behaviour."
    if [[ -n "${ROLLBACK_TAG:-}" ]]; then
        error "It is healthy but serving the wrong code. Roll back with:"
        error "  docker tag snflwr-api:${ROLLBACK_TAG} snflwr-api:latest && ./deploy.sh"
    else
        error "Don't let children use it. The lines marked [FAIL] above say what is wrong."
    fi
    exit 1
fi

# --- Connect Open WebUI to the snflwr-api proxy ------------------------------
# Open WebUI v0.8.x ignores the OLLAMA_API_KEY env for Ollama connections (its
# OLLAMA_API_CONFIGS PersistentConfig is hardcoded to {} — see the note in
# docker/compose/docker-compose.home.yml). The proxy bearer key therefore has
# to be written into webui.db, or the model dropdown is empty and chats 401.
# We pipe INTERNAL_API_KEY straight from snflwr-api into the seeder's stdin so
# the secret is never placed on a command line or in an env var.
section "Connecting Open WebUI to proxy"

SEEDER_SRC="${SCRIPT_DIR}/scripts/owui_connect.py"
if [[ ! -f "$SEEDER_SRC" ]]; then
    warn "Seeder not found at $SEEDER_SRC — skipping proxy wiring."
    warn "Model list may be empty until Open WebUI's Ollama connection has the key."
elif ! docker cp "$SEEDER_SRC" snflwr-frontend:/tmp/owui_connect.py 2>/dev/null; then
    warn "Could not copy seeder into Open WebUI — skipping proxy wiring."
else
    SEED_RC=0
    docker exec snflwr-api printenv INTERNAL_API_KEY 2>/dev/null \
        | docker exec -i snflwr-frontend python /tmp/owui_connect.py || SEED_RC=$?

    if [[ $SEED_RC -eq 0 ]]; then
        info "Restarting Open WebUI to apply proxy credential..."
        docker restart snflwr-frontend >/dev/null 2>&1 || true
        printf "  Waiting for Open WebUI"
        ELAPSED=0
        while ! curl -sf "http://localhost:${WEBUI_PORT}" &>/dev/null; do
            sleep 3; ELAPSED=$(( ELAPSED + 3 )); printf "."
            if [[ $ELAPSED -ge $MAX_WAIT ]]; then
                echo ""; warn "Open WebUI slow to restart — check ./deploy.sh --logs"; break
            fi
        done
        echo ""
        info "Open WebUI connected to proxy."
    elif [[ $SEED_RC -eq 2 ]]; then
        info "Open WebUI already connected to proxy."
    else
        warn "Could not seed proxy credential into Open WebUI (rc=${SEED_RC})."
        warn "The model dropdown may be empty; see ./deploy.sh --logs."
    fi
fi

# --- Newer chat page ---------------------------------------------------------
# $ENV_FILE keeps the version of the chat page that is installed. A release that brings a
# newer one changes how the chats are stored, so that step goes through the guarded
# upgrade: it keeps a copy to go back to, tests the new version, and goes back by itself.
if python3 - "$OWU_IMAGE_TAG" "$OWU_RELEASE" <<'PYTHON'
import re, sys
installed, release = (re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag) for tag in sys.argv[1:])
# Another kind of tag was chosen by hand, so it stays.
older = installed and [int(n) for n in installed.groups()] < [int(n) for n in release.groups()]
sys.exit(0 if older else 1)
PYTHON
then
    section "Updating the chat page"
    # Without its value from here, which would win over the one the upgrade writes.
    if env -u OWU_IMAGE_TAG "$SCRIPT_DIR/scripts/guarded_upgrade.sh" owui "$OWU_RELEASE"; then
        info "The chat page is now $OWU_RELEASE."
    else
        warn "The chat page could not be updated to $OWU_RELEASE. The reason is above."
        warn "Run ./deploy.sh again to try once more."
    fi
    # The rest of this script must not start the version from before.
    OWU_IMAGE_TAG=$(grep '^OWU_IMAGE_TAG=' "$ENV_FILE" | head -1 | cut -d= -f2-)
    export OWU_IMAGE_TAG
fi

# --- Let other devices in ----------------------------------------------------
# Last on purpose: only once the owner exists, the safety check above has not
# failed, and Open WebUI has no way to a model except through the proxy.
LAN_READY=false
if [[ $OWNER_RC -eq 0 ]]; then
    section "Other devices"
    if $CMD up -d snflwr-gateway; then
        LAN_READY=true
        info "HTTPS is on for other devices."
    else
        warn "The HTTPS gateway did not start. Check: docker logs snflwr-gateway-ca"
    fi
fi

# --- Open browser ------------------------------------------------------------
APP_URL="http://localhost:${WEBUI_PORT}"

# Auto-detect headless: no DISPLAY and no WAYLAND_DISPLAY
if [[ "$OPEN_BROWSER" == "auto" ]]; then
    if [[ -z "${DISPLAY:-}" ]] && [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
        OPEN_BROWSER=no
    else
        OPEN_BROWSER=yes
    fi
fi

if [[ "$OPEN_BROWSER" == "yes" ]]; then
    if command -v xdg-open &>/dev/null; then
        xdg-open "$APP_URL" &>/dev/null &
    elif command -v open &>/dev/null; then
        open "$APP_URL" &>/dev/null &
    fi
fi

# --- Done --------------------------------------------------------------------
echo ""
echo "  ================================================================"
echo "  $(_bold "$(_green 'snflwr.ai is running!')")"
echo ""
DASHBOARD_URL="http://localhost:${API_HOST_PORT:-39150}"
echo "  On this computer"
echo "    Chat:              $(_bold "$(_cyan "$APP_URL")")"
echo "    Parent dashboard:  $(_bold "$(_cyan "$DASHBOARD_URL/dashboard")")"
echo "    Admin page:        $(_bold "$(_cyan "$DASHBOARD_URL/admin")")"
echo "    Notes editor:      $(_bold "$(_cyan "http://localhost:${VAULT_PORT:-3001}")")"
echo "                       Name and password: VAULT_AUTH_USER in $(basename "$ENV_FILE")"
echo ""
if [[ "$LAN_READY" == "true" && "${HOME_LAN_HOST:-localhost}" != "localhost" ]]; then
    echo "  On phones, tablets and laptops, open this once on each to set it up"
    echo "    $(_bold "$(_cyan "http://${HOME_LAN_HOST}:${GATEWAY_SETUP_PORT:-3080}")")"
    echo "  After that"
    echo "    Chat:              https://${HOME_LAN_HOST}:${GATEWAY_CHAT_PORT:-3443}"
    echo "    Parent dashboard:  https://${HOME_LAN_HOST}:${GATEWAY_DASHBOARD_PORT:-3444}"
    # `|| true`: a missing fingerprint must not end a finished deploy.
    CA_FINGERPRINT=$(docker exec snflwr-gateway \
        cat /data/snflwr-ca/public/fingerprint.txt 2>/dev/null || true)
    echo "  Certificate fingerprint"
    echo "    ${CA_FINGERPRINT}"
    echo ""
    if [[ "$LEGACY_HTTP" == "true" ]]; then
        warn "Devices can still use http://${HOME_LAN_HOST}:${WEBUI_PORT}, which is not encrypted."
        warn "Once each device is set up, add WEBUI_BIND=127.0.0.1 to $ENV_FILE and"
        warn "re-run ./deploy.sh to turn that address off."
        echo ""
    fi
elif [[ $OWNER_RC -eq 3 ]]; then
    echo "  $(_bold "$(_yellow 'ONE STEP LEFT')")"
    echo "  Run ./deploy.sh again from a terminal to create the owner account, or"
    echo "  create it at $APP_URL on this computer and then run ./deploy.sh again."
    echo "  Other devices can connect after that."
    echo ""
fi
if [[ "${SMTP_ENABLED:-false}" != "true" ]]; then
    email_warning
    echo ""
elif [[ -z "${SAFETY_CONTACT_EMAIL:-}" ]]; then
    contact_warning
    echo ""
elif contact_check; then
    echo ""
fi
# Remembered in the file, because the run that made the keys may have been interrupted.
if [[ "$KEYS_ADDED" == "true" ]] || ! grep -q '^KEYS_COPY_REMINDER_SHOWN=' "$ENV_FILE"; then
    echo "  $(_bold "$(_yellow 'KEEP A COPY OF YOUR KEYS')")"
    echo "  Copy $(basename "$ENV_FILE") to somewhere other than this computer, such as a"
    echo "  USB stick you keep safe. Without it, nobody can open your backups."
    echo ""
    grep -q '^KEYS_COPY_REMINDER_SHOWN=' "$ENV_FILE" \
        || printf '\n# ./deploy.sh has said once to keep a copy of this file.\nKEYS_COPY_REMINDER_SHOWN=true\n' >> "$ENV_FILE"
fi
echo "  Useful commands:"
echo "    ./deploy.sh --status    # service health"
echo "    ./deploy.sh --logs      # live logs"
echo "    ./deploy.sh --update    # pull latest updates"
echo "    ./deploy.sh --stop      # stop everything"
echo "    ./deploy.sh --remove    # remove it with all data (asks first)"
echo "  ================================================================"
echo ""
