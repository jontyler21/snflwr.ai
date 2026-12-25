#!/usr/bin/env bash
# Starts the school stack from its documented steps (enterprise/README.md) and
# checks that it works. Run from a clean checkout; it writes .env.production and
# a self-signed certificate there, and it needs ports 80 and 443 of 127.0.0.1.
#
# Asserts:
#   1. START: the setup wizard, the build script and the start command in the
#      guide are enough. Nothing is edited by hand in between.
#   2. HEALTH: every service reports healthy, and one-shot services exited 0.
#   3. MODELS: Ollama has the tutor and both safety models that the API uses, and
#      the safety model answers the API.
#   4. DATABASE TLS: each application's connection to Postgres is encrypted.
#   5. HTTPS: the API and the web app answer through nginx, and the CSRF cookie
#      is marked Secure.
#   6. SETUP STEPS: one step makes an adult the administrator of the chat page and
#      of the admin page. An imported student is an administrator of neither.
#   7. CHAT PAGE: it lists the tutor, with nothing run by hand.
#      It starts a second time on the settings that the first start saved.
#   8. REPLACED API: nginx finds the new container. The configuration checker
#      passes.
#   9. SIGN-IN: the API believes nginx about visitors' addresses, and one address
#      can sign in to more accounts than the per-account limit of 5 a minute.
#  10. SETTINGS: a password with shell characters reaches the API unchanged.
#  11. PRIVATE CHATS: Open WebUI refuses its administrator a child's chats, and a
#      new password signs the child out.
#  12. ACCESS: deleting a child, the retention period and closing a login work on the
#      real Open WebUI.
#
# The real tutor is a 19 GB download that needs a 22 GB GPU, so this builds the
# image on a tiny model. build.sh gives that an uncertified name and the app
# keeps tutoring off, so answers are NOT covered here.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

TINY_MODEL="${TINY_MODEL:-smollm:135m}"
HEALTH_TIMEOUT_S="${HEALTH_TIMEOUT_S:-420}"
# The one difference from the guide: nginx listens on 127.0.0.1 only. GitHub's
# machines can run a proxy of their own on 127.0.0.2:443, and then nothing can
# listen on port 443 of every address (seen 2026-12-24).
LOCAL_PORTS=$(mktemp --suffix=.yml)
cat > "$LOCAL_PORTS" <<'YAML'
services:
  nginx:
    ports: !override
      - "127.0.0.1:80:80"
      - "127.0.0.1:443:443"
YAML
COMPOSE=(docker compose --env-file .env.production -f docker/compose/docker-compose.yml
    -f "$LOCAL_PORTS")
SMTP_TEST_PASSWORD='p$HOME a #b"$x&'

fail() { echo "FAIL: $*" >&2; exit 1; }
step() { echo; echo "=== $*"; }

on_exit() {
    local rc=$?
    if [ "$rc" -ne 0 ] && [ -f .env.production ]; then
        echo; echo "=== Diagnostics"
        "${COMPOSE[@]}" ps -a || true
        # What holds nginx's ports, in case it could not start for that reason.
        sudo -n ss -ltnp '( sport = :80 or sport = :443 )' || true
        "${COMPOSE[@]}" logs --no-color --tail 60 || true
    fi
    rm -f "$LOCAL_PORTS"
    exit "$rc"
}
trap on_exit EXIT

[ ! -e .env.production ] || fail ".env.production already exists; run this from a clean checkout"

step "Setup wizard"
# One line per question: school, ready, domain, admin email, PostgreSQL, included
# PostgreSQL, email alerts, custom SMTP server, its host, port, user name,
# password and sender, the adult told about reports from home (twice), included Redis.
printf '%s\n' 2 y school.example.org admin@example.org 1 y \
    y 3 smtp.example.org 587 mailer "$SMTP_TEST_PASSWORD" alerts@example.org \
    counselor@example.org counselor@example.org y \
    | python3 scripts/setup_production.py >/dev/null
[ "$(stat -c %a .env.production)" = 600 ] || fail ".env.production is readable by others"

step "Build"
enterprise/build.sh --model "$TINY_MODEL" --safety "$TINY_MODEL" \
    --disclosure "$TINY_MODEL" </dev/null

step "Certificate"
enterprise/nginx/ssl/generate-self-signed.sh >/dev/null

step "Start"
"${COMPOSE[@]}" up -d

step "Every service is healthy"
# One line per container: name, state, health, exit code.
containers() {
    "${COMPOSE[@]}" ps -a --format '{{.Name}} {{.State}} {{if .Health}}{{.Health}}{{else}}none{{end}} {{.ExitCode}}'
}
expected=$("${COMPOSE[@]}" config --services | wc -l)
deadline=$((SECONDS + HEALTH_TIMEOUT_S))
while :; do
    state=$(containers)
    waiting=$(awk '!($2 == "running" && $3 == "healthy") && !($1 == "snflwr-db-tls" && $2 == "exited" && $4 == 0)' <<<"$state")
    if [ -z "$waiting" ] && [ "$(wc -l <<<"$state")" -eq "$expected" ]; then
        break
    fi
    [ "$SECONDS" -lt "$deadline" ] || fail "not healthy after ${HEALTH_TIMEOUT_S}s: ${waiting:-a container is missing}"
    sleep 5
done
echo "$state"

step "Every model the API asks for is installed"
# Ollama answers 404 for a missing one, which for the disclosure check is only a
# log line.
installed=$(docker exec snflwr-ollama ollama list | awk 'NR > 1 { print $1 }')
for setting in OLLAMA_DEFAULT_MODEL SAFETY_MODEL DISCLOSURE_MODEL; do
    model=$(docker exec snflwr-api printenv "$setting") || fail "the API has no $setting"
    [[ "$model" == *:* ]] || model="$model:latest"
    grep -qxF "$model" <<<"$installed" || fail "$setting is $model, which is not installed"
done

step "The safety model answers"
# Straight from Ollama: the image can be healthy while every model crashes.
docker exec snflwr-api python -c '
import json, os, urllib.request
body = json.dumps({"model": os.environ["SAFETY_MODEL"], "prompt": "Hello", "stream": False,
                   "options": {"num_predict": 8}}).encode()
request = urllib.request.Request(os.environ["OLLAMA_BASE_URL"] + "/api/generate", body)
answer = json.load(urllib.request.urlopen(request, timeout=120))
assert answer["done"] and answer["eval_count"] > 0, answer
' || fail "the safety model does not answer"

step "Database connections are encrypted"
connections=$(docker exec snflwr-db psql -U snflwr -d snflwr_db -Atc "
    SELECT DISTINCT a.datname, s.ssl
    FROM pg_stat_activity a JOIN pg_stat_ssl s USING (pid)
    WHERE a.client_addr IS NOT NULL AND a.client_addr <> '127.0.0.1'")
echo "$connections"
for database in snflwr_db openwebui; do
    grep -qx "$database|t" <<<"$connections" || fail "no encrypted connection to $database"
done
! grep -q '|f$' <<<"$connections" || fail "an application connects to Postgres without TLS"

step "HTTPS through nginx"
curl -fsSk -o /dev/null https://localhost/health || fail "the API does not answer through nginx"
curl -fsSk -o /dev/null https://localhost/ || fail "the web app does not answer through nginx"

step "A visitor cannot become the first administrator"
for path in /api/system/setup /api/v1/auths/signup; do
    status=$(curl -sk -o /dev/null -w '%{http_code}' -X POST "https://localhost$path" \
        -H 'Content-Type: application/json' \
        -d '{"name":"Visitor","email":"visitor@example.org","password":"Smoke-Test-1!","verify_password":"Smoke-Test-1!"}')
    [ "$status" = 403 ] || fail "$path answered $status, not 403"
done

step "The first administrator is the adult from the guide"
admin_count() {
    docker exec snflwr-db psql -U snflwr -d snflwr_db -Atc "SELECT count(*) FROM accounts WHERE role = 'admin'"
}
admins_before=$(admin_count)
docker exec -u snflwr snflwr-api python scripts/bootstrap_admin.py \
    --non-interactive --email admin@example.org --password "Smoke-Test-1!" \
    || fail "the admin account could not be created"
[ "$(admin_count)" -eq $((admins_before + 1)) ] \
    || fail "the admin account is not in the database"

step "Imported students are ordinary users with passwords of their own"
json_field() { python3 -c 'import json, sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
# sign_in PATH EMAIL PASSWORD [curl options]
sign_in() {
    curl -sk -X POST "https://localhost$1" -H 'Content-Type: application/json' \
        -d "{\"email\":\"$2\",\"password\":\"$3\"}" "${@:4}"
}
cookies=$(mktemp)
session=$(sign_in /api/admin/login admin@example.org "Smoke-Test-1!" -f -c "$cookies") \
    || fail "the administrator cannot sign in to the admin page"
# In curl's list of cookies, the fourth column says whether one is for HTTPS only.
[ "$(awk '$6 == "csrf_token" { print $4 }' "$cookies")" = TRUE ] \
    || fail "the CSRF cookie is not marked Secure"
# admin_post PATH JSON
admin_post() {
    curl -fsSk -b "$cookies" -X POST "https://localhost/api/admin/$1" \
        -H "Authorization: Bearer $(json_field token <<<"$session")" \
        -H "X-CSRF-Token: $(json_field csrf_token <<<"$session")" \
        -H 'Content-Type: application/json' -d "$2"
}
# login_field EMAIL FIELD, from a list of new passwords
login_field() {
    python3 -c 'import json, sys
print({login["sign_in_name"]: login for login in json.load(sys.stdin)["logins"]}[sys.argv[1]][sys.argv[2]])' "$@"
}
imported=$(admin_post students/import '{"accept_institutional_coppa":true,"school_name":"Smoke Test School",
         "consent_given_by":"Pat Doe, principal","students":[
         {"name":"First Student","email":"first@example.org","age":9,"grade_level":"4th"},
         {"name":"Second Student","email":"second@example.org","age":14,"grade_level":"9th"}]}') \
    || fail "the roster was not imported"
[ "$(json_field imported <<<"$imported")" = 2 ] || fail "the roster was not imported"
for student in first second; do
    password=$(login_field "$student@example.org" password <<<"$imported")
    role=$(sign_in /api/v1/auths/signin "$student@example.org" "$password" -f | json_field role) \
        || fail "the $student student cannot sign in to the chat page"
    [ "$role" = user ] || fail "the $student student has the role $role on the chat page"
    status=$(sign_in /api/admin/login "$student@example.org" "$password" -o /dev/null -w '%{http_code}')
    [ "$status" = 403 ] || fail "the $student student got $status from the admin page, not 403"
done
if sign_in /api/v1/auths/signin first@example.org "$password" -f >/dev/null; then
    fail "a student can sign in as a classmate"
fi

step "A new password ends the old one and signs the student out"
renewed=$(admin_post students/passwords \
    "{\"profile_ids\":[\"$(login_field second@example.org profile_id <<<"$imported")\"]}") \
    || fail "the student got no new password"
[ "$(login_field second@example.org signed_out <<<"$renewed")" = True ] \
    || fail "the student is still signed in on their devices"
sign_in /api/v1/auths/signin second@example.org \
    "$(login_field second@example.org password <<<"$renewed")" -f >/dev/null \
    || fail "the student cannot sign in with the new password"
if sign_in /api/v1/auths/signin second@example.org "$password" -f >/dev/null; then
    fail "the student's old password still works"
fi
rm -f "$cookies"

step "The chat page is connected to the safety API"
# Its model list comes from the API, which refuses a caller without the key.
chat_token=$(sign_in /api/v1/auths/signin admin@example.org "Smoke-Test-1!" -f | json_field token) \
    || fail "the administrator cannot sign in to the chat page"
chat_models() {
    curl -fsSk https://localhost/api/models -H "Authorization: Bearer $chat_token" \
        | python3 -c 'import json, sys; print(*(m["id"] for m in json.load(sys.stdin)["data"]))'
}
tutor=$(sed -n 's/^OLLAMA_DEFAULT_MODEL=//p' .env.production)
models=$(chat_models) || fail "the chat page has no model list"
[[ " $models " == *" $tutor:latest "* ]] || fail "the chat page does not offer $tutor, only: ${models:-nothing}"

step "The chat page starts again on a database that holds its settings"
# The first start writes them and later ones read them back, as after an upgrade.
"${COMPOSE[@]}" up -d --wait --force-recreate --no-deps open-webui >/dev/null 2>&1 \
    || fail "the chat page does not start a second time"
models=$(chat_models) || fail "the chat page has no model list after a restart"
[[ " $models " == *" $tutor:latest "* ]] || fail "the chat page lost the tutor after a restart, and offers only: ${models:-nothing}"

step "nginx follows a replaced API container"
network=$(docker inspect snflwr-nginx --format '{{range $name, $net := .NetworkSettings.Networks}}{{$name}}{{end}}')
api_address() {
    docker inspect snflwr-api --format "{{(index .NetworkSettings.Networks \"$network\").IPAddress}}"
}
address_before=$(api_address)
"${COMPOSE[@]}" rm -sf snflwr-api >/dev/null 2>&1
# Holds the old address, so that the new container has to get another one.
docker run -d --rm --name snflwr-smoke-placeholder --network "$network" --ip "$address_before" \
    redis:7.4-alpine >/dev/null || fail "the old address could not be held"
"${COMPOSE[@]}" up -d --wait snflwr-api >/dev/null 2>&1 || fail "the API did not come back"
[ "$(api_address)" != "$address_before" ] || fail "the API kept its address, so this proves nothing"
for _ in $(seq 10); do
    status=$(curl -sk -o /dev/null -w '%{http_code}' https://localhost/health)
    [ "$status" != 200 ] || break
    sleep 2
done
docker stop snflwr-smoke-placeholder >/dev/null
[ "$status" = 200 ] || fail "nginx answers $status after the API was replaced"

step "Configuration checker"
docker exec -u snflwr snflwr-api python scripts/validate_env.py --env production \
    || fail "the configuration checker reports a problem"

step "An address with an account here can't be the safety contact"
check=(python scripts/check_safety_contact.py)
rc=0
docker exec -u snflwr snflwr-api "${check[@]}" || rc=$?
[ "$rc" = 6 ] || fail "a safety contact who has not confirmed gave $rc, not 6"
rc=0
docker exec -i -u snflwr snflwr-api "${check[@]}" - <<<"Admin+x@example.org" || rc=$?
[ "$rc" = 4 ] || fail "the administrator's own address gave $rc, not 4"

step "The safety contact confirms the address with the code"
rc=0
docker exec -i -u snflwr snflwr-api "${check[@]}" --confirm <<<"0000-0000" || rc=$?
[ "$rc" = 7 ] || fail "a wrong code gave $rc, not 7"
# No mail server here, so the code is read from where the API keeps it.
code=$(docker exec -i -u snflwr snflwr-api python - 2>/dev/null <<'PY'
import json

from storage.database import db_manager
from storage.encryption import encryption_manager

row = db_manager.execute_query(
    "SELECT setting_value FROM system_settings WHERE setting_key = ?",
    ("safety_contact_confirmation",),
)[0]
print("code:" + encryption_manager.decrypt_string(json.loads(row["setting_value"])["code"]))
PY
) || fail "no code was made for the safety contact"
code=$(sed -n 's/^code://p' <<<"$code")
docker exec -i -u snflwr snflwr-api "${check[@]}" --confirm <<<"$code" \
    || fail "the right code was refused"
docker exec -u snflwr snflwr-api "${check[@]}" || fail "the confirmed safety contact is not usable"

step "A school behind one address can sign in"
nginx_address=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' snflwr-nginx)
[ "$(docker exec snflwr-api printenv FORWARDED_ALLOW_IPS)" = "$nginx_address" ] \
    || fail "the API does not trust nginx's address, $nginx_address, so all visitors share one limit"
for person in 1 2 3 4 5 6 7; do
    status=$(curl -sk -o /dev/null -w '%{http_code}' -X POST https://localhost/api/auth/login \
        -H 'Content-Type: application/json' \
        -d "{\"email\":\"person$person@example.org\",\"password\":\"Wrong-Password-1!\"}")
    [ "$status" = 401 ] || fail "sign-in $person from one address got $status, not 401 for a wrong password"
done

step "Settings arrive unchanged"
[ "$(docker exec snflwr-api printenv SMTP_PASSWORD)" = "$SMTP_TEST_PASSWORD" ] \
    || fail "the SMTP password was altered on its way to the API"

step "snflwr.ai can delete chats and close logins in the chat page"
docker exec -i -u snflwr snflwr-api python - < scripts/ci/owui_access_check.py \
    || fail "deleting a child, the retention period or closing a login would not work"

step "The chat page keeps a child's chats from its administrator"
docker exec -i -e OWUI_ADMIN_TOKEN="$chat_token" snflwr-frontend python - < scripts/ci/owui_privacy_check.py \
    || fail "a child's chat is not private, or old sign-ins stay valid"

echo; echo "PASS: the school stack starts from its documented steps and every service is healthy."
