#!/usr/bin/env bash
# Starts Open WebUI already connected to the safety API. Runs in the open-webui
# container of docker/compose/docker-compose.yml and of the simple start
# (frontend/open-webui/docker-compose.yaml), in place of its start.sh.
#
# Open WebUI takes its connection from its database, and copies the environment
# there only the first time. Without the API's key the API answers 401 and a
# student sees no tutor. Writing it on every start also covers an existing
# database and a changed key, and turns off any model provider that would skip
# the safety checks.
set -euo pipefail
cd /app/backend

# Importing the settings creates or updates Open WebUI's tables, as its own start
# does. On the first start there is nothing to write to before that.
python -c 'import open_webui.config'

# 0: settings written. 2: they were right already.
rc=0
python /snflwr/owui_connect.py || rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 2 ]; then
    echo "Open WebUI could not be connected to the safety API; not starting it." >&2
    exit "$rc"
fi

exec bash start.sh
