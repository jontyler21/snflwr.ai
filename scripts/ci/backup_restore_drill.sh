#!/usr/bin/env bash
# Prove that a backup made by the shipped API image can be restored.
#
#   scripts/ci/backup_restore_drill.sh <api-image>
#
# 1. Starts the PostgreSQL version and init scripts that docker-compose.yml uses,
#    with TLS on, and fills both databases: the app's own schema in snflwr_db, and
#    a schema owned by the unprivileged openwebui role in openwebui. Adds a Study
#    Vault note and a file uploaded to Open WebUI.
# 2. Backs everything up with `backup_database.py backup` inside the image, and checks
#    that no chat, note or upload can be read in the backups.
# 3. Destroys the server, its data and every folder, the encryption key included, and
#    starts empty ones. Only the backups and the passphrase are left.
# 4. Restores all of it with `backup_database.py restore --run` inside the image,
#    compares every row, sequence and object definition with what was there before,
#    reads the note and the upload, and decrypts a value.
# 5. Checks that failed backups, damaged dumps and a wrong passphrase are reported.
#
# Needs Docker and openssl. Every container, volume and network it makes is removed
# on exit.
set -euo pipefail

image=${1:?usage: $0 <api-image>}
root=$(cd "$(dirname "$0")/../.." && pwd)
pg_image=$(sed -nE 's/^ *image: (postgres:[^ ]+).*/\1/p' "$root/docker/compose/docker-compose.yml")
[ -n "$pg_image" ] || { echo "no postgres image in docker-compose.yml" >&2; exit 1; }

id="snflwr-drill-$$"
work=$(mktemp -d)
pg_password=$(openssl rand -hex 16)
owui_password=$(openssl rand -hex 16)
passphrase=''  # set below: the key is first created without one, as on older installs

cleanup() {
  docker rm -fv "$id-db" >/dev/null 2>&1 || true
  docker volume rm -f "$id-backups" "$id-data" "$id-vault" "$id-chat" >/dev/null 2>&1 || true
  docker network rm "$id" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'DRILL FAILED: %s\n' "$*" >&2; exit 1; }

start_server() {
  docker run -d --name "$id-db" --network "$id" --network-alias postgres \
    -e POSTGRES_USER=snflwr -e POSTGRES_PASSWORD="$pg_password" -e POSTGRES_DB=snflwr_db \
    -e OWUI_DB_PASSWORD="$owui_password" \
    -v "$root/enterprise/init-db.sql:/docker-entrypoint-initdb.d/init.sql:ro" \
    -v "$root/enterprise/init-openwebui.sh:/docker-entrypoint-initdb.d/02-init-openwebui.sh:ro" \
    -v "$work/tls:/tls-src:ro" \
    --entrypoint sh "$pg_image" -c '
      mkdir /tls && cp /tls-src/* /tls/ && chown postgres /tls/* && chmod 600 /tls/server.key
      exec docker-entrypoint.sh postgres \
        -c ssl=on -c ssl_cert_file=/tls/server.crt -c ssl_key_file=/tls/server.key' >/dev/null
  # Over TCP: while the init scripts run, the server listens on its socket only.
  for _ in $(seq 60); do
    docker exec "$id-db" pg_isready -q -h 127.0.0.1 -U snflwr -d snflwr_db && return
    sleep 1
  done
  docker logs "$id-db" >&2
  fail "PostgreSQL did not start"
}

# Run a command in the API image as the school worker does: production mode, TLS
# required, backups on their own volume, through the image's own entrypoint. Open WebUI's
# folder is read-only there. `restorer` is Compose's restore service: root, no
# entrypoint, and that folder writable.
in_image() { run_image -v "$id-chat:/open-webui-data:ro" "$image" "$@"; }
restorer() {
  run_image -v "$id-chat:/open-webui-data" --entrypoint python "$image" \
    scripts/backup_database.py "$@"
}
run_image() {
  docker run --rm -i --network "$id" \
    -v "$id-data:/app/data" -v "$id-backups:/app/data/backups" \
    -v "$id-vault:/app/data/vault" -e VAULT_PATH=/app/data/vault \
    -e OWUI_BACKUP_ENABLED=true \
    -e ENVIRONMENT=production -e LOG_LEVEL=WARNING \
    -e DB_TYPE=postgresql -e POSTGRES_HOST=postgres -e POSTGRES_PORT=5432 \
    -e POSTGRES_USER=snflwr -e POSTGRES_PASSWORD="${db_password:-$pg_password}" \
    -e POSTGRES_DB=snflwr_db -e POSTGRES_SSLMODE=require \
    -e JWT_SECRET_KEY="$pg_password$owui_password" \
    -e INTERNAL_API_KEY="$owui_password$pg_password" \
    -e BACKUP_PATH=/app/data/backups -e MASTER_KEY_PASSPHRASE="$passphrase" \
    -e OWUI_PG_BACKUP_ENABLED=true -e OWUI_DB_PASSWORD="$owui_password" \
    "$@"
}

sql() {  # sql <database> [psql options]; reads SQL on stdin
  local database=$1; shift
  docker exec -i "$id-db" psql -X -q -v ON_ERROR_STOP=1 -U snflwr -d "$database" "$@"
}

# Everything that must survive: a row count and a digest of the sorted rows of every
# table, every sequence position, and every object definition with its owner.
fingerprint() {
  sql "$1" -At <<'SQL'
SELECT format(
  'SELECT %L, count(*), md5(coalesce(string_agg(t::text, E''\n'' ORDER BY t::text COLLATE "C"), '''')) FROM %I.%I t',
  schemaname || '.' || tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
ORDER BY schemaname, tablename \gexec
SELECT 'sequence', schemaname, sequencename, last_value FROM pg_sequences ORDER BY 2, 3;
SQL
  # Newer minor releases wrap dumps in \restrict lines with a random token.
  docker exec "$id-db" pg_dump --schema-only -U snflwr -d "$1" | grep -vE '^\\(un)?restrict '
}

mkdir -m 755 "$work/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=postgres \
  -keyout "$work/tls/server.key" -out "$work/tls/server.crt" 2>/dev/null
chmod 644 "$work"/tls/*
docker network create "$id" >/dev/null

step "Server: $pg_image. Tools in $image:"
docker run --rm --entrypoint sh "$image" -c 'pg_dump --version; pg_restore --version'

step "Creating the app schema and data"
start_server
in_image python -m database.init_db >/dev/null
in_image python - <<'PY'
# Through the app's own encryption, so the restored rows can be decrypted below.
from storage.encryption import encryption_manager
from storage.database import db_manager

db_manager.execute_write(
    "INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at,"
    " encrypted_email) VALUES (?, ?, ?, ?, ?, ?)",
    ("drill", "drill", "x", "drill", "2026-01-01T00:00:00+00:00",
     encryption_manager.encrypt_string("zoë@example.org")),
)
PY
sql snflwr_db <<'SQL'
CREATE TABLE drill_types (
  id bigserial PRIMARY KEY, label text NOT NULL, doc jsonb, raw bytea,
  amount numeric(12,4), at timestamptz, tags text[]);
INSERT INTO drill_types (label, doc, raw, amount, at, tags)
SELECT 'row ' || i || E' \t\\ ''quoted'' 日本語 🌻',
       jsonb_build_object('i', i, 'nested', jsonb_build_array(i, null, 'x')),
       decode(md5(i::text), 'hex'), i / 7.0,
       timestamptz '2026-01-01 00:00Z' + i * interval '1 minute',
       CASE WHEN i % 3 = 0 THEN NULL ELSE ARRAY['a', i::text] END
FROM generate_series(1, 20000) i;
CREATE INDEX drill_types_doc ON drill_types USING gin (doc);
SQL
sql openwebui <<'SQL'
SET ROLE openwebui;
CREATE TABLE "user" (id text PRIMARY KEY, email text UNIQUE, created_at bigint);
CREATE TABLE chat (
  id text PRIMARY KEY, user_id text REFERENCES "user" (id) ON DELETE CASCADE, chat json);
INSERT INTO "user" SELECT 'u' || i, 'student' || i || '@example.org', i FROM generate_series(1, 200) i;
INSERT INTO chat SELECT 'c' || i, 'u' || (i % 200 + 1),
  json_build_object('messages', json_build_array('What is ' || i || ' × 2?'))
FROM generate_series(1, 5000) i;
SQL
in_image sh -c 'mkdir /app/data/vault/drill && echo "# A half is 1/2" > /app/data/vault/drill/note.md'
# Open WebUI runs as root and is the only one that writes here.
docker run --rm -v "$id-chat:/d" --entrypoint sh "$image" -c \
  'mkdir /d/uploads && echo "worksheet 7" > /d/uploads/worksheet.txt'
for database in snflwr_db openwebui; do fingerprint "$database" > "$work/$database.before"; done
tables=$(grep -cE '^public\.' "$work/snflwr_db.before")
[ "$tables" -gt 10 ] || fail "only $tables tables in snflwr_db: the app schema was not created"

step "Backing up"
if in_image python scripts/backup_database.py backup >"$work/out" 2>&1; then
  fail "a backup without the encryption key exited 0"
fi
grep -q 'MASTER_KEY_PASSPHRASE is not set' "$work/out" || fail "the missing passphrase was not named"
echo "no passphrase: reported"
in_image sh -c 'rm /app/data/backups/*'
passphrase=$(openssl rand -hex 16)
key_before=$(in_image sha256sum /app/data/.encryption_key)
in_image python scripts/backup_database.py backup
in_image sh -c 'ls -l /app/data/backups'
in_image python scripts/backup_database.py verify
main_dump=$(in_image sh -c 'ls /app/data/backups/snflwr_postgres_*.sql.gz')
owui_dump=$(in_image sh -c 'ls /app/data/backups/snflwr_owui_postgres_*.sql.sealed')
in_image python scripts/backup_database.py verify --file "$owui_dump"
locked_key=$(in_image sh -c 'ls /app/data/backups/snflwr_key_*.locked')
[ "$key_before" = "$(in_image sha256sum /app/data/.encryption_key)" ] || fail "the backup changed the key in use"
if in_image grep -raqF "$passphrase" /app/data/backups; then fail "the passphrase is in the backups"; fi
# "PGDMP" starts every PostgreSQL dump, and 1f 8b every gzip file.
in_image python - <<'PY' || fail "chats, notes or uploads can be read in the backups"
from pathlib import Path

found = {p.name.rsplit("_", 2)[0]: p.read_bytes()
         for p in Path("/app/data/backups").glob("snflwr_*.sealed")}
assert set(found) == {"snflwr_owui_postgres", "snflwr_uploads", "snflwr_vault"}, set(found)
for name, content in found.items():
    assert not content.startswith((b"PGDMP", b"\x1f\x8b")), name
    assert b"student1@" not in content and b"openwebui" not in content, name
print("chats, notes and uploads: not readable in the backups")
PY
run=$(basename "$locked_key" .locked)
run=${run#snflwr_key_}

step "Losing the server and the key, and starting empty ones"
docker rm -fv "$id-db" >/dev/null
docker volume rm "$id-data" "$id-vault" "$id-chat" >/dev/null
start_server
[ "$(echo 'SELECT count(*) FROM pg_tables WHERE schemaname = $$public$$' | sql snflwr_db -At)" = 0 ] \
  || fail "the new server is not empty"

step "Restoring and comparing"
right_passphrase=$passphrase
passphrase=not-the-right-passphrase
if restorer restore --run "$run" >"$work/out" 2>&1; then
  fail "the key was restored with a wrong passphrase"
fi
[ "$(echo 'SELECT count(*) FROM pg_tables WHERE schemaname = $$public$$' | sql snflwr_db -At)" = 0 ] \
  || fail "the restore went on without the key"
echo "wrong passphrase: rejected, and nothing restored"
passphrase=$right_passphrase
restorer restore --run "$run"
for database in snflwr_db openwebui; do
  fingerprint "$database" > "$work/$database.after"
  diff "$work/$database.before" "$work/$database.after" || fail "$database differs after the restore"
  echo "$database: $(grep -cE '^public\.' "$work/$database.after") tables," \
    "$(awk -F'|' '/^public\./ {n += $2} END {print n}' "$work/$database.after") rows," \
    "sequences and definitions identical"
done

# The entrypoint first says that it hands the restored files to the app's user.
[ "$(in_image cat /app/data/vault/drill/note.md | tail -1)" = "# A half is 1/2" ] || fail "the note is not back"
[ "$(in_image cat /open-webui-data/uploads/worksheet.txt | tail -1)" = "worksheet 7" ] || fail "the upload is not back"
echo "note and upload: back"
in_image python - <<'PY'
from storage.encryption import encryption_manager
from storage.database import db_manager

row = db_manager.execute_query("SELECT encrypted_email FROM accounts", ())[0]
assert encryption_manager.decrypt_string(row["encrypted_email"]) == "zoë@example.org"
print("encrypted column: readable with only the backup and the passphrase")
PY

step "Failures must be reported"
listing() { in_image sh -c 'ls -A /app/data/backups'; }
before=$(listing)
if db_password=wrong in_image python scripts/backup_database.py backup >"$work/out" 2>&1; then
  fail "a backup with a wrong password exited 0"
fi
# The rest is still saved; snflwr_db must leave nothing.
new=$(comm -13 <(sort <<<"$before") <(listing | sort) \
  | grep -vE '^snflwr_(owui_postgres|uploads|vault)_' || true)
[ -z "$new" ] || fail "a failed backup left files behind: $new"
echo "wrong password: reported, and no file left that looks like a backup"

in_image sh -c 'gunzip -c "$1" | head -c 60000 | gzip > /app/data/backups/snflwr_postgres_99990101_000000.sql.gz' _ "$main_dump"
if in_image python scripts/backup_database.py verify >"$work/out" 2>&1; then
  fail "a truncated dump passed verification"
fi
echo "truncated dump: rejected"

printf '\nDRILL PASSED: backups made by %s restore into %s with identical data\n' "$image" "$pg_image"
