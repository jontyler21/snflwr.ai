#!/usr/bin/env bash
#
# install_gpu_watchdog.sh — schedule scripts/gpu_watchdog.sh for the DOCKER deploy.
#
# gpu_watchdog.sh self-heals the ollama container losing its GPU, but only
# start_snflwr.sh (the native launcher) ever started it. A box deployed with
# ./deploy.sh had no watchdog at all. Measured 2026-09-16: apt-daily-upgrade ran
# `systemctl daemon-reload` at 06:57, snflwr-ollama lost NVML, and every model
# served from CPU for ~6 hours with a healthy container and no error. Unattended
# upgrades make that recurring, not a one-off, and deploy.sh's own GPU check only
# runs at deploy time.
#
# It is scheduled in one of two ways, for the invoking user and without sudo:
#
# * cron, where it runs: ONE tagged line in the crontab,
#     */2 * * * * <repo>/scripts/gpu_watchdog.sh >> <repo>/logs/gpu_watchdog.log 2>&1
#   The tagged line is replaced, never duplicated, and every other entry stays.
# * a systemd timer, where there is no cron. Arch and Fedora come without one, and a
#   line in the crontab does nothing while no cron is running.
#
# Safe to run again. It leaves one of the two and removes the other.
# SNFLWR_GPU_WATCHDOG=off removes both.
#
# Env: SNFLWR_GPU_WATCHDOG (on|off, default on), GPU_WATCHDOG_SCHEDULE (for cron,
# default */2 * * * *), GPU_WATCHDOG_INTERVAL (for systemd, seconds, default 120).
# Tests replace the programs: CRONTAB_CMD, SYSTEMCTL_CMD, LOGINCTL_CMD, PGREP_CMD.

set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WATCHDOG="$REPO_DIR/scripts/gpu_watchdog.sh"
LOG="$REPO_DIR/logs/gpu_watchdog.log"
STATE="$REPO_DIR/logs/.gpu_watchdog.last"
CRONTAB_CMD="${CRONTAB_CMD:-crontab}"
SYSTEMCTL_CMD="${SYSTEMCTL_CMD:-systemctl}"
LOGINCTL_CMD="${LOGINCTL_CMD:-loginctl}"
PGREP_CMD="${PGREP_CMD:-pgrep}"
SCHEDULE="${GPU_WATCHDOG_SCHEDULE:-*/2 * * * *}"
INTERVAL="${GPU_WATCHDOG_INTERVAL:-120}"
MODE="${SNFLWR_GPU_WATCHDOG:-on}"
TAG="# snflwr-gpu-watchdog (managed by scripts/install_gpu_watchdog.sh)"
UNIT="snflwr-gpu-watchdog"
# cron and systemd have a minimal PATH; docker and nvidia-smi live in the system dirs.
RUN_PATH="/usr/local/bin:/usr/bin:/bin"

say() { echo "install_gpu_watchdog: $*"; }
have() { command -v "$1" >/dev/null 2>&1; }

# --- cron ---------------------------------------------------------------------

have_cron() { have "$CRONTAB_CMD"; }

cron_is_running() {
    local name
    for name in cron crond fcron; do
        "$PGREP_CMD" -x "$name" >/dev/null 2>&1 && return 0
    done
    return 1
}

# The crontab without our entry: the tag line and the command line after it.
# `crontab -l` exits non-zero when the user has no crontab yet; that is an empty
# table, not an error.
other_cron_entries() {
    { "$CRONTAB_CMD" -l 2>/dev/null || true; } | awk -v tag="$TAG" '
        $0 == tag { skip = 1; next }
        skip == 1 { skip = 0; next }
        { print }
    ' | sed -e '/^$/N;/^\n$/D'
}

remove_from_cron() {
    have_cron || return 0
    "$CRONTAB_CMD" -l 2>/dev/null | grep -Fxq "$TAG" || return 0
    local kept
    kept="$(other_cron_entries)"
    printf '%s\n' "$kept" | sed '/^$/d' | "$CRONTAB_CMD" -
}

schedule_with_cron() {
    local kept line
    kept="$(other_cron_entries)"
    line="$SCHEDULE PATH=$RUN_PATH GPU_WATCHDOG_STATE=$STATE $WATCHDOG >> $LOG 2>&1"
    {
        [ -n "$(printf '%s' "$kept" | tr -d '[:space:]')" ] && printf '%s\n' "$kept"
        printf '%s\n%s\n' "$TAG" "$line"
    } | "$CRONTAB_CMD" - || return 1
    say "scheduled ($SCHEDULE) -> $LOG"
}

# --- systemd ------------------------------------------------------------------

if [ "$(id -u)" -eq 0 ]; then
    SCOPE=(--system)
    UNIT_DIR="${SNFLWR_SYSTEMD_DIR:-/etc/systemd/system}"
else
    SCOPE=(--user)
    UNIT_DIR="${SNFLWR_SYSTEMD_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user}"
    # Missing after `su`, and then systemctl can't find the user's own systemd.
    if [ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "/run/user/$(id -u)" ]; then
        XDG_RUNTIME_DIR="/run/user/$(id -u)"
        export XDG_RUNTIME_DIR
    fi
fi

units() { "$SYSTEMCTL_CMD" "${SCOPE[@]}" "$@"; }

# The program is also there where systemd doesn't run, as in some containers and WSL.
have_systemd() { have "$SYSTEMCTL_CMD" && units show-environment >/dev/null 2>&1; }

# In a unit file "%" and, in a command, "$" have a meaning of their own.
in_unit() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/%/%%/g'; }
in_command() { in_unit "$1" | sed -e 's/\$/$$/g'; }

remove_from_systemd() {
    [ -e "$UNIT_DIR/$UNIT.timer" ] || [ -e "$UNIT_DIR/$UNIT.service" ] || return 0
    have_systemd && units disable --now "$UNIT.timer" >/dev/null 2>&1
    rm -f "$UNIT_DIR/$UNIT.timer" "$UNIT_DIR/$UNIT.service"
    have_systemd && units daemon-reload >/dev/null 2>&1
    return 0
}

# The units of a user stop when they log out, unless this is switched on.
keep_running_after_logout() {
    [ "${SCOPE[0]}" = "--user" ] || return 0
    local me
    me="$(id -un)"
    have "$LOGINCTL_CMD" || return 0
    [ "$("$LOGINCTL_CMD" show-user "$me" --property=Linger --value 2>/dev/null)" = "yes" ] && return 0
    "$LOGINCTL_CMD" --no-ask-password enable-linger "$me" >/dev/null 2>&1 && return 0
    say "it only runs while $me is logged in. To change that:" >&2
    echo "  sudo loginctl enable-linger $me" >&2
}

schedule_with_systemd() {
    case "$INTERVAL" in
        '' | *[!0-9]* | 0) say "GPU_WATCHDOG_INTERVAL must be a number of seconds." >&2; return 1 ;;
    esac
    mkdir -p "$UNIT_DIR" || return 1
    {
        echo "$TAG"
        echo "[Unit]"
        echo "Description=snflwr.ai: check that the tutor still has the graphics card"
        echo
        echo "[Service]"
        echo "Type=oneshot"
        echo "Environment=\"PATH=$RUN_PATH\""
        echo "Environment=\"GPU_WATCHDOG_STATE=$(in_unit "$STATE")\""
        # Docker without root, for one, listens somewhere else.
        [ -z "${DOCKER_HOST:-}" ] || echo "Environment=\"DOCKER_HOST=$(in_unit "$DOCKER_HOST")\""
        echo "ExecStart=/usr/bin/env bash \"$(in_command "$WATCHDOG")\""
        echo "StandardOutput=append:$(printf '%s' "$LOG" | sed 's/%/%%/g')"
        echo "StandardError=inherit"
    } > "$UNIT_DIR/$UNIT.service" || return 1
    cat > "$UNIT_DIR/$UNIT.timer" <<EOF || return 1
$TAG
[Unit]
Description=snflwr.ai: check the tutor's graphics card every $INTERVAL seconds

[Timer]
OnActiveSec=$INTERVAL
OnUnitInactiveSec=$INTERVAL
AccuracySec=15

[Install]
WantedBy=timers.target
EOF
    # "restart" also applies a changed interval to a timer that is already running.
    if ! units daemon-reload || ! units enable "$UNIT.timer" >/dev/null 2>&1 \
        || ! units restart "$UNIT.timer"; then
        remove_from_systemd
        return 1
    fi
    keep_running_after_logout
    # Once now: a user who was added to the group "docker" today has a systemd that
    # doesn't know it yet, and no check would ever find anything.
    units start "$UNIT.service" >/dev/null 2>&1 \
        || say "the first check failed; the reason is in $LOG. Log out and in again if docker does not answer." >&2
    say "scheduled (systemd timer, every ${INTERVAL}s) -> $LOG"
}

# --- which of the two ---------------------------------------------------------

if [ "$MODE" = "off" ]; then
    remove_from_cron
    remove_from_systemd
    say "removed."
    exit 0
fi

mkdir -p "$REPO_DIR/logs"
if have_cron && { cron_is_running || ! have_systemd; }; then
    schedule_with_cron && remove_from_systemd && exit 0
elif have_systemd; then
    schedule_with_systemd && remove_from_cron && exit 0
fi

say "neither cron nor systemd could do it; schedule it manually:" >&2
echo "  $SCHEDULE $WATCHDOG >> $LOG 2>&1" >&2
exit 1
