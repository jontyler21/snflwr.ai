#!/bin/bash
# snflwr.ai - Enterprise Production Build Script
# Builds all Docker images with models baked in
#
# Enterprise builds ALWAYS include the LLM safety classifier (IBM Granite Guardian).
# This is mandatory for K-12 school deployments — cannot be opted out.
#
# The script accounts for combined RAM usage of chat + safety models plus
# services overhead (PostgreSQL, Redis, nginx, API, Celery, OS).
#
# The tutor is not chosen here. Only a model with a sealed tutoring run may tutor,
# and core/serving_plan.py holds that registry; the app refuses to serve anything
# else. This script asks it, through scripts/certified_tutor.py, then writes the
# answer to .env.production so that the image and the app agree.
#
# Usage:
#   enterprise/build.sh                        # asks about the safety classifier
#   enterprise/build.sh --auto                 # no questions
#   enterprise/build.sh --model gemma4:31b --safety granite4.1-guardian:8b-q4_K_M
#   enterprise/build.sh --rented-card          # the tutor runs somewhere else

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

ENV_FILE=.env.production
COMPOSE_FILE=docker/compose/docker-compose.yml

# The model the app asks by default (safety/disclosure_semantic.py).
DEFAULT_DISCLOSURE_MODEL=gemma4:e4b

# shellcheck source=scripts/lib/gpu_check.sh
source scripts/lib/gpu_check.sh

# ── Helpers ──────────────────────────────────────────────────────────────────

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

info()    { echo -e "${GREEN}[OK]${NC} $1"; }
warn()    { echo -e "${YELLOW}[WARN]${NC} $1"; }
error()   { echo -e "${RED}[FAIL]${NC} $1"; }
heading() { echo -e "\n${BOLD}$1${NC}"; }

# Set NAME=VALUE in the env file, keeping its other lines and its permissions.
set_env() {
    local name=$1 value=$2
    if grep -q "^${name}=" "$ENV_FILE"; then
        if ! grep -qxF "${name}=${value}" "$ENV_FILE"; then
            sed -i.bak "s|^${name}=.*|${name}=${value}|" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
            info "Updated ${name}=${value} in $ENV_FILE"
        fi
    else
        printf '%s=%s\n' "$name" "$value" >> "$ENV_FILE"
        info "Added ${name}=${value} to $ENV_FILE"
    fi
}

# ── Parse arguments ──────────────────────────────────────────────────────────

CHAT_MODEL=""
SAFETY_MODEL=""
DISCLOSURE_MODEL="$DEFAULT_DISCLOSURE_MODEL"
AUTO_SELECT=false
TUTOR_ELSEWHERE=""

while [[ $# -gt 0 ]]; do
    case $1 in
        --model)   CHAT_MODEL="$2"; shift 2 ;;
        --safety)  SAFETY_MODEL="$2"; shift 2 ;;
        --disclosure) DISCLOSURE_MODEL="$2"; shift 2 ;;
        --auto)    AUTO_SELECT=true; shift ;;
        --rented-card) TUTOR_ELSEWHERE=true; shift ;;
        -h|--help)
            echo "Usage: enterprise/build.sh [OPTIONS]"
            echo ""
            echo "Options:"
            echo "  --model MODEL     Base model to build the tutor on, overriding the certified one"
            echo "  --safety MODEL    Safety classifier (default: granite4.1-guardian:8b-q4_K_M)"
            echo "  --disclosure MODEL"
            echo "                    Model that looks for signs of abuse, grooming or self-harm in"
            echo "                    messages (default: ${DEFAULT_DISCLOSURE_MODEL})"
            echo "  --auto            Do not ask questions"
            echo "  --rented-card     Leave out the tutor, because a rented graphics card runs it"
            echo "                    (docs/deployment/RENTED_CARD.md)"
            echo "  -h, --help        Show this help"
            echo ""
            echo "The tutor comes from the certified registry (core/serving_plan.py)."
            echo "With --model and a base that has no sealed tutoring run, the stack still"
            echo "starts, but the app keeps tutoring switched off."
            echo ""
            echo "Safety classifier tiers (IBM Granite Guardian, Apache 2.0):"
            echo "  granite4.1-guardian:8b-q4_K_M  ~5 GB runtime   Default (24/24 K-12 benchmark)"
            echo "  granite3-guardian:2b           ~3 GB runtime   Compact lower-RAM tier"
            echo ""
            echo "Enterprise builds always enable the safety classifier."
            exit 0
            ;;
        *)  error "Unknown option: $1"; exit 1 ;;
    esac
done

# ── Banner ───────────────────────────────────────────────────────────────────

echo "======================================"
echo "  snflwr.ai - Enterprise Build"
echo "======================================"
echo ""
echo "  Safety classifier: ENABLED (mandatory for enterprise)"
echo ""

# ── Prerequisites ────────────────────────────────────────────────────────────

heading "Checking prerequisites..."

command -v docker >/dev/null 2>&1 || { error "Docker not found. Please install Docker."; exit 1; }
info "Docker found: $(docker --version 2>&1 | head -1)"

# Accept either `docker compose` (v2 plugin) or `docker-compose` (standalone)
if docker compose version >/dev/null 2>&1; then
    COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="docker-compose"
else
    error "Docker Compose not found. Please install Docker Compose."
    exit 1
fi
info "Docker Compose found: $($COMPOSE version 2>&1 | head -1)"

# Detect NVIDIA GPU
USE_GPU=false
VRAM_GB=0
if command -v nvidia-smi &>/dev/null && nvidia-smi &>/dev/null; then
    GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1 || echo "NVIDIA GPU")
    GPU_RC=0
    gpu_check || GPU_RC=$?
    if [ "$GPU_RC" -eq 0 ]; then
        USE_GPU=true
        # Capture VRAM, not just the name. Until 2026-09-10 this block detected a
        # GPU purely to print it and to set --gpus, then sized the models on RAM
        # anyway — so a GPU server was judged as if it were CPU-only and could be
        # told it was unsupported while a perfectly capable card sat idle.
        VRAM_GB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null \
                  | head -1 | awk '{printf "%d", $1/1024}')
        VRAM_GB=${VRAM_GB:-0}
        info "GPU detected: ${GPU_NAME} (${VRAM_GB} GB VRAM, nvidia-container-toolkit confirmed)"
    elif [ "$GPU_RC" -eq 2 ]; then
        # The card may be fine. Going on would size the build for a server without one.
        error "Found ${GPU_NAME}, but could not download the image that tests it (${GPU_CHECK_IMAGE})."
        echo "   Docker said: ${GPU_CHECK_ERROR}"
        echo "   Check the internet connection and run this again. Nothing has been built."
        exit 1
    else
        warn "GPU detected (${GPU_NAME}) but nvidia-container-toolkit not configured — using CPU."
        warn "Docker said: ${GPU_CHECK_ERROR}"
        warn "To enable: sudo apt install nvidia-container-toolkit && sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker"
    fi
else
    warn "No NVIDIA GPU detected — Ollama will run CPU inference."
fi

# Check for .env file
if [ ! -f "$ENV_FILE" ]; then
    error "$ENV_FILE not found!"
    echo "   Run: python3 scripts/setup_production.py"
    exit 1
fi
info "Environment configuration found (.env.production)"

# ── Build API image ──────────────────────────────────────────────────────────
# First, because it holds the certified registry that chooses the tutor.

heading "Step 1/3: Building Snflwr API..."

docker build -f docker/Dockerfile -t snflwr-api:latest .

info "Snflwr API image built"

# ── Choose the tutor ─────────────────────────────────────────────────────────

# certified_tutor.py VRAM_GB -> "model<TAB>base<TAB>num_ctx", or exit 3 and the
# requirement when no certified tutor fits a card of that size.
certified_tutor() {
    docker run --rm --network none --entrypoint python snflwr-api:latest \
        scripts/certified_tutor.py --vram-gb "$1" --format tsv 2>/dev/null
}

# The registry's tutor on unlimited hardware: the name and base that belong
# together, whatever this server can hold.
if ! CERTIFIED=$(certified_tutor 100000); then
    error "Could not read the certified tutor registry from the API image."
    exit 1
fi
CERT_MODEL=$(printf '%s' "$CERTIFIED" | cut -f1)
CERT_BASE=$(printf '%s' "$CERTIFIED" | cut -f2)

if [ -n "$TUTOR_ELSEWHERE" ] && [ -z "$CHAT_MODEL" ]; then
    CHAT_MODEL="$CERT_BASE"
fi
if [ -z "$CHAT_MODEL" ]; then
    FIT_RC=0
    FIT=$(certified_tutor "$VRAM_GB") || FIT_RC=$?
    if [ "$FIT_RC" -eq 3 ]; then
        error "$FIT"
        echo "   To build the certified tutor anyway, for example because this machine only"
        echo "   builds the images, run: enterprise/build.sh --model ${CERT_BASE}"
        exit 1
    elif [ "$FIT_RC" -ne 0 ]; then
        error "Could not ask the certified tutor registry (exit code $FIT_RC)."
        exit 1
    fi
    CERT_MODEL=$(printf '%s' "$FIT" | cut -f1)
    CERT_BASE=$(printf '%s' "$FIT" | cut -f2)
    CHAT_MODEL="$CERT_BASE"
fi

if [ "$CHAT_MODEL" = "$CERT_BASE" ]; then
    TUTOR_MODEL="$CERT_MODEL"
    info "Tutor: ${TUTOR_MODEL} (certified, built on ${CHAT_MODEL})"
else
    # Never give an unmeasured model the certified name: the app trusts the name.
    TUTOR_MODEL="snflwr.ai"
    warn "${CHAT_MODEL} has no sealed tutoring run. The stack will start, but the app"
    warn "will keep tutoring OFF. The certified base model is ${CERT_BASE}."
fi

# Some gemma4 images pin themselves to the CPU, and a model built on them
# inherits that, so the placement is always stated. 0 means CPU.
TUTOR_NUM_GPU=$(docker run --rm --network none --entrypoint python snflwr-api:latest -c \
    'import sys; from resource_detection import recommend_num_gpu; print(recommend_num_gpu(sys.argv[1], vram_gb=float(sys.argv[2])))' \
    "$CHAT_MODEL" "$VRAM_GB")

# ── RAM budget ───────────────────────────────────────────────────────────────

# Approximate runtime RAM per model (GB). These are estimates for the model
# loaded in memory — actual usage varies by context length and batch size.
SERVICES_OVERHEAD=4   # PostgreSQL, Redis, nginx, API server, Celery, OS

chat_model_ram() {
    # On the GPU the weights live in VRAM, which the registry already checked.
    if [ -n "$TUTOR_ELSEWHERE" ] || [ "$TUTOR_NUM_GPU" != "0" ]; then
        echo 0
        return
    fi
    case $1 in
        gemma4:31b)  echo 21 ;;
        gemma4:e4b)  echo 10 ;;
        gemma4:12b)  echo 8 ;;
        *)           echo 0 ;;   # unknown: leave it out of the estimate
    esac
}

safety_model_ram() {
    case $1 in
        granite3-guardian:2b|llama-guard3:1b) echo 3 ;;
        granite4.1-guardian:*|granite3-guardian:8b|llama-guard3:8b) echo 5 ;;
        *)               echo 3 ;;
    esac
}

# Runs on the CPU, whatever the GPU (api/routes/ollama_proxy/chat.py).
disclosure_model_ram() {
    case $1 in
        gemma4:e4b)  echo 10 ;;
        *)           echo 3 ;;
    esac
}

detect_ram_gb() {
    local ram_kb
    if [ -f /proc/meminfo ]; then
        ram_kb=$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo)
        # Round to nearest GB (add half a GB in kB before truncating)
        echo $(( (ram_kb + 524288) / 1024 / 1024 ))
    elif command -v sysctl >/dev/null 2>&1; then
        # macOS
        local ram_bytes
        ram_bytes=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
        echo $(( (ram_bytes + 536870912) / 1024 / 1024 / 1024 ))
    else
        echo 0
    fi
}

RAM_GB=$(detect_ram_gb)
CHAT_RAM=$(chat_model_ram "$CHAT_MODEL")
DISCLOSURE_RAM=$(disclosure_model_ram "$DISCLOSURE_MODEL")

if [ "$AUTO_SELECT" = true ] && [ -z "$SAFETY_MODEL" ]; then
    SAFETY_MODEL="granite4.1-guardian:8b-q4_K_M"
    if [ "$RAM_GB" -gt 0 ] && [ $(( RAM_GB - SERVICES_OVERHEAD - CHAT_RAM - DISCLOSURE_RAM )) -lt 5 ]; then
        SAFETY_MODEL="granite3-guardian:2b"
    fi
    info "Safety model: ${SAFETY_MODEL} (auto-selected for ${RAM_GB} GB RAM)"
fi

# ── Interactive safety model selection ───────────────────────────────────────

if [ -z "$SAFETY_MODEL" ]; then
    heading "Safety Classifier Selection"
    echo ""
    echo "   The LLM safety classifier runs on every message to detect unsafe"
    echo "   content that pattern matching alone might miss. This is mandatory"
    echo "   for enterprise K-12 deployments."
    echo ""

    if [ "$RAM_GB" -gt 0 ]; then
        REMAINING=$(( RAM_GB - SERVICES_OVERHEAD - CHAT_RAM - DISCLOSURE_RAM ))
        echo "   Server RAM:          ${RAM_GB} GB"
        echo "   Services overhead:   ~${SERVICES_OVERHEAD} GB"
        echo "   Chat model (${CHAT_MODEL}): ~${CHAT_RAM} GB"
        echo "   Disclosure model (${DISCLOSURE_MODEL}): ~${DISCLOSURE_RAM} GB"
        echo "   Remaining for safety: ~${REMAINING} GB"
        echo ""

        if [ "$REMAINING" -ge 5 ]; then
            REC_SAFETY="granite4.1-guardian:8b-q4_K_M"
        else
            REC_SAFETY="granite3-guardian:2b"
        fi

        if [ "$REMAINING" -lt 3 ]; then
            warn "Very tight RAM budget. Consider a smaller chat model or more RAM."
            REC_SAFETY="granite3-guardian:2b"
        fi
    else
        REC_SAFETY="granite4.1-guardian:8b-q4_K_M"
        echo "   Could not detect RAM. Default: ${REC_SAFETY}"
        echo ""
    fi

    echo "   Available safety models (IBM Granite Guardian, Apache 2.0):"
    echo "   ─────────────────────────────────────────────────────────"
    echo "    1) granite4.1-guardian:8b-q4_K_M  ~5 GB runtime   Default (24/24 K-12 benchmark)"
    echo "    2) granite3-guardian:2b           ~3 GB runtime   Compact lower-RAM tier"
    echo "   ─────────────────────────────────────────────────────────"
    echo ""

    read -rp "   Select safety model [1-2] or Enter for ${REC_SAFETY}: " safety_choice

    case "${safety_choice}" in
        1) SAFETY_MODEL="granite4.1-guardian:8b-q4_K_M" ;;
        2) SAFETY_MODEL="granite3-guardian:2b" ;;
        "") SAFETY_MODEL="$REC_SAFETY" ;;
        *)
            warn "Invalid choice '${safety_choice}'. Using ${REC_SAFETY}"
            SAFETY_MODEL="$REC_SAFETY"
            ;;
    esac

    info "Safety model: ${SAFETY_MODEL}"
elif [ "$AUTO_SELECT" = false ]; then
    info "Safety model: ${SAFETY_MODEL} (from --safety flag)"
fi

# ── Validate combined RAM budget ─────────────────────────────────────────────

SAFETY_RAM=$(safety_model_ram "$SAFETY_MODEL")
TOTAL_MODEL_RAM=$(( CHAT_RAM + SAFETY_RAM + DISCLOSURE_RAM ))
TOTAL_REQUIRED=$(( TOTAL_MODEL_RAM + SERVICES_OVERHEAD ))

echo ""
heading "RAM Budget"
if [ -n "$TUTOR_ELSEWHERE" ]; then
    echo "   Tutor (${CHAT_MODEL}):         on the rented card"
elif [ "$TUTOR_NUM_GPU" != "0" ]; then
    echo "   Tutor (${CHAT_MODEL}):         on the GPU"
else
    echo "   Tutor (${CHAT_MODEL}):         ~${CHAT_RAM} GB"
fi
echo "   Safety model (${SAFETY_MODEL}): ~${SAFETY_RAM} GB"
echo "   Disclosure model (${DISCLOSURE_MODEL}): ~${DISCLOSURE_RAM} GB"
echo "   Services overhead:           ~${SERVICES_OVERHEAD} GB"
echo "   ─────────────────────────────────────────"
echo "   Total estimated:             ~${TOTAL_REQUIRED} GB"

if [ "$RAM_GB" -gt 0 ]; then
    echo "   Server RAM:                   ${RAM_GB} GB"

    if [ "$TOTAL_REQUIRED" -gt "$RAM_GB" ]; then
        echo ""
        warn "Selected models require ~${TOTAL_REQUIRED} GB but server has ${RAM_GB} GB RAM."
        warn "The system may swap heavily or OOM. Consider:"
        warn "  - granite3-guardian:2b instead of 8b for the safety model"
        warn "  - Adding more RAM to the server"
        echo ""
        if [ "$AUTO_SELECT" = true ] || [ ! -t 0 ]; then
            error "Not building, because nobody is here to confirm. Run this from a terminal to override."
            exit 1
        fi
        read -rp "   Continue anyway? [y/N]: " confirm
        if [[ ! "$confirm" =~ ^[Yy] ]]; then
            echo "   Aborted. Re-run with different model selections."
            exit 1
        fi
    elif [ $(( TOTAL_REQUIRED + 2 )) -gt "$RAM_GB" ]; then
        warn "Tight fit (~${TOTAL_REQUIRED} GB needed, ${RAM_GB} GB available). Monitor memory usage after deployment."
    else
        info "RAM budget OK (~${TOTAL_REQUIRED} GB needed, ${RAM_GB} GB available)"
    fi
fi

echo ""

# ── Pick a free network range ────────────────────────────────────────────────

# Whether 'PREFIX.0.0/16' is free: Docker accepts a network on it, and the server
# has no route into it (a VPN or the school's own network, for example).
network_is_free() {
    local subnet="$1.0.0/16" routes="" probe
    if command -v ip >/dev/null 2>&1; then
        routes=$({ ip -4 route show root "$subnet"; ip -4 route show match "$subnet"; } |
            grep -v '^default' || true)
    fi
    [ -z "$routes" ] || return 1
    probe=$(docker network create --subnet "$subnet" "snflwr-probe-$$" 2>/dev/null) || return 1
    docker network rm "$probe" >/dev/null
}

NETWORK_PREFIX=$(sed -n 's/^SNFLWR_NETWORK_PREFIX=//p' "$ENV_FILE" | tail -1)
NETWORK_PREFIX=${NETWORK_PREFIX:-172.20}
# A stack that has started before keeps the range it runs on.
if ! docker network inspect "${COMPOSE_PROJECT_NAME:-compose}_snflwr-net" >/dev/null 2>&1; then
    FREE_PREFIX=""
    for candidate in "$NETWORK_PREFIX" 172.{20..31} 10.{200..209}; do
        if network_is_free "$candidate"; then
            FREE_PREFIX=$candidate
            break
        fi
    done
    if [ -z "$FREE_PREFIX" ]; then
        error "Found no free network range for the stack. Set SNFLWR_NETWORK_PREFIX in"
        error "$ENV_FILE to the first two numbers of a free /16 range, for example 10.90."
        exit 1
    fi
    if [ "$FREE_PREFIX" != "$NETWORK_PREFIX" ]; then
        warn "${NETWORK_PREFIX}.0.0/16 is already in use on this server; using ${FREE_PREFIX}.0.0/16."
    fi
    NETWORK_PREFIX=$FREE_PREFIX
fi

# ── Update .env.production ───────────────────────────────────────────────────

# Before the long build, so that a missing setting shows up now and not at start.
set_env ENABLE_SAFETY_MODEL true
set_env OLLAMA_DEFAULT_MODEL "$TUTOR_MODEL"
set_env CHAT_MODEL "$CHAT_MODEL"
set_env SAFETY_MODEL "$SAFETY_MODEL"
set_env DISCLOSURE_MODEL "$DISCLOSURE_MODEL"
set_env SNFLWR_NETWORK_PREFIX "$NETWORK_PREFIX"

# A container keeps the nginx.conf or script that it started with, and Compose doesn't look
# into such files. This number changes with them, so that "up -d" makes those containers new.
MOUNTED_FILES=$(sed -nE 's|^ *- \.\./\.\./([^:]+):.*:ro.*|\1|p' docker/compose/docker-compose*.yml | sort -u |
    while read -r file; do [ ! -f "$file" ] || sha256sum "$file"; done | sha256sum)
set_env SNFLWR_MOUNTED_FILES "${MOUNTED_FILES:0:16}"

if ! $COMPOSE --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --quiet; then
    error "$ENV_FILE is incomplete (see above). Add the setting to that file, then run this again."
    error "If this server already holds data, don't run the setup wizard again: it makes new"
    error "keys, and the data can't be opened with them."
    exit 1
fi

# Compose can only see that a setting is missing. With email off or half set up the
# API stops right after its start, and says why only in its log.
EMAIL_PROBLEM=""
if command -v python3 >/dev/null 2>&1; then
    EMAIL_PROBLEM=$($COMPOSE --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --format json |
        python3 -c '
import json, sys
api = json.load(sys.stdin)["services"]["snflwr-api"]["environment"]
def value(name):
    return str(api.get(name) or "").strip()
if value("SMTP_ENABLED").lower() != "true":
    print("SMTP_ENABLED is not true")
else:
    needed = "SMTP_HOST SMTP_USERNAME SMTP_PASSWORD SMTP_FROM_EMAIL ADMIN_EMAIL".split()
    empty = [name for name in needed if not value(name)]
    if empty:
        print("nothing is set for " + ", ".join(empty))
') || { error "Could not read the email settings from $ENV_FILE."; exit 1; }
else
    warn "Could not check the email settings, because python3 is not installed here."
fi
if [ -n "$EMAIL_PROBLEM" ]; then
    error "The school version doesn't start without email: ${EMAIL_PROBLEM}."
    error "Without email nobody is told when a child is at risk. Set SMTP_ENABLED=true and"
    error "the other SMTP_ settings in $ENV_FILE, then run this again. See \"Name the Safety"
    error "Contact\" in enterprise/README.md."
    exit 1
fi
info "Configuration complete"

# ── Build Ollama image ───────────────────────────────────────────────────────

heading "Step 2/3: Building Ollama image with models..."
if [ -n "$TUTOR_ELSEWHERE" ]; then
    echo "   Student tutor: left out, the rented card has it"
else
    echo "   Student tutor: ${TUTOR_MODEL} (persona on ${CHAT_MODEL})"
fi
echo "   Safety model:  ${SAFETY_MODEL} (~${SAFETY_RAM} GB)"
echo "   Disclosure:    ${DISCLOSURE_MODEL} (~${DISCLOSURE_RAM} GB)"
echo "   This may take 10-20 minutes on the first build..."
echo ""

docker build \
    -f docker/Dockerfile.ollama \
    --build-arg CHAT_MODEL="${CHAT_MODEL}" \
    --build-arg TUTOR_MODEL="${TUTOR_MODEL}" \
    --build-arg SAFETY_MODEL="${SAFETY_MODEL}" \
    --build-arg DISCLOSURE_MODEL="${DISCLOSURE_MODEL}" \
    --build-arg TUTOR_ELSEWHERE="${TUTOR_ELSEWHERE}" \
    --build-arg TUTOR_NUM_GPU="${TUTOR_NUM_GPU}" \
    -t snflwr-ollama:latest \
    .

if [ -n "$TUTOR_ELSEWHERE" ]; then
    info "Ollama image built with ${SAFETY_MODEL} + ${DISCLOSURE_MODEL}"
else
    info "Ollama image built with ${TUTOR_MODEL} + ${SAFETY_MODEL} + ${DISCLOSURE_MODEL}"
fi

# ── Pull supporting images ───────────────────────────────────────────────────

heading "Step 3/3: Pulling supporting images..."

$COMPOSE --env-file "$ENV_FILE" -f "$COMPOSE_FILE" pull \
    nginx open-webui postgres redis snflwr-vault

info "Supporting images pulled"

# ── Summary ──────────────────────────────────────────────────────────────────

heading "Built Images:"
echo "   ─────────────────────────────────────────────────────────"
docker images --format "   {{.Repository}}:{{.Tag}}\t{{.Size}}" | grep -E "snflwr"
echo "   ─────────────────────────────────────────────────────────"
echo ""

echo "======================================"
echo -e "  ${GREEN}[OK] Build Complete!${NC}"
echo "======================================"
echo ""
echo "  Tutor:         ${TUTOR_MODEL} (on ${CHAT_MODEL})"
echo "  Safety model:  ${SAFETY_MODEL} (~${SAFETY_RAM} GB runtime)"
echo "  Disclosure:    ${DISCLOSURE_MODEL} (~${DISCLOSURE_RAM} GB runtime)"
echo "  Combined:      ~${TOTAL_REQUIRED} GB (models + services)"
echo "  Safety filter:  ENABLED (enterprise mandatory)"
echo ""
if [ "$USE_GPU" = true ]; then
    START_CMD="$COMPOSE --env-file $ENV_FILE -f $COMPOSE_FILE -f docker/compose/docker-compose.gpu.yml up -d"
else
    START_CMD="$COMPOSE --env-file $ENV_FILE -f $COMPOSE_FILE up -d"
fi

if [ -z "$TUTOR_ELSEWHERE" ]; then
    echo "  GPU acceleration: $([ "$USE_GPU" = true ] && echo "ENABLED" || echo "CPU only")"
    echo ""
fi
echo "  Next steps:"
echo "  1. Review $ENV_FILE"
echo "  2. Set up SSL: sudo enterprise/setup-letsencrypt.sh"
if [ -n "$TUTOR_ELSEWHERE" ]; then
    echo "  3. Rent the card and start: docs/deployment/RENTED_CARD.md"
else
    echo "  3. Start:  ${START_CMD}"
fi
echo ""
echo "  Full guide: enterprise/README.md"
echo ""
