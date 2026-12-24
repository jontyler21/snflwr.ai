#!/usr/bin/env bash
# Prove that a backup made by the shipped API image can be restored.
#
#   scripts/ci/backup_restore_drill.sh <api-image>
#
# 1. Starts the PostgreSQL version and init scripts that docker-compose.yml uses,
#    with TLS on, and fills both databases: the app's own schema in snflwr_db, and
#    a schema owned by the unprivileged openwebui role in openwebui.
# 2. Backs both up with `backup_database.py backup` inside the image.
# 3. Destroys the server and its data, and starts an empty one.
# 4. Restores both with `backup_database.py restore` inside the image, and compares
#    every row, sequence and object definition with what was there before.
# 5. Checks that failed backups and damaged dumps are reported as failures.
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

cleanup() {
  docker rm -fv "$id-db" >/dev/null 2>&1 || true
  docker volume rm -f "$id-backups" "$id-data" >/dev/null 2>&1 || true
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
# required, backups on their own volume, through the image's own entrypoint.
in_image() {
  docker run --rm -i --network "$id" \
    -v "$id-data:/app/data" -v "$id-backups:/app/data/backups" \
    -e ENVIRONMENT=production -e LOG_LEVEL=WARNING \
    -e DB_TYPE=postgresql -e POSTGRES_HOST=postgres -e POSTGRES_PORT=5432 \
    -e POSTGRES_USER=snflwr -e POSTGRES_PASSWORD="${db_password:-$pg_password}" \
    -e POSTGRES_DB=snflwr_db -e POSTGRES_SSLMODE=require \
    -e JWT_SECRET_KEY="$pg_password$owui_password" \
    -e INTERNAL_API_KEY="$owui_password$pg_password" \
    -e BACKUP_PATH=/app/data/backups \
    -e OWUI_PG_BACKUP_ENABLED=true -e OWUI_DB_PASSWORD="$owui_password" \
    "$image" "$@"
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

db_manager.execute_write("CREATE TABLE drill_secret (id INTEGER PRIMARY KEY, value TEXT)")
db_manager.execute_write(
    "INSERT INTO drill_secret (id, value) VALUES (?, ?)",
    (1, encryption_manager.encrypt_string("Zoë, grade 4")),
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
for database in snflwr_db openwebui; do fingerprint "$database" > "$work/$database.before"; done
tables=$(grep -cE '^public\.' "$work/snflwr_db.before")
[ "$tables" -gt 10 ] || fail "only $tables tables in snflwr_db: the app schema was not created"

step "Backing up"
in_image python scripts/backup_database.py backup
in_image sh -c 'ls -l /app/data/backups'
in_image python scripts/backup_database.py verify
main_dump=$(in_image sh -c 'ls /app/data/backups/snflwr_postgres_*.sql.gz')
owui_dump=$(in_image sh -c 'ls /app/data/backups/snflwr_owui_postgres_*.sql.gz')

step "Losing the server, and starting an empty one"
docker rm -fv "$id-db" >/dev/null
start_server
[ "$(echo 'SELECT count(*) FROM pg_tables WHERE schemaname = $$public$$' | sql snflwr_db -At)" = 0 ] \
  || fail "the new server is not empty"

step "Restoring and comparing"
in_image python scripts/backup_database.py restore --file "$main_dump"
in_image python scripts/backup_database.py restore --file "$owui_dump"
for database in snflwr_db openwebui; do
  fingerprint "$database" > "$work/$database.after"
  diff "$work/$database.before" "$work/$database.after" || fail "$database differs after the restore"
  echo "$database: $(grep -cE '^public\.' "$work/$database.after") tables," \
    "$(awk -F'|' '/^public\./ {n += $2} END {print n}' "$work/$database.after") rows," \
    "sequences and definitions identical"
done
in_image python - <<'PY'
from storage.encryption import encryption_manager
from storage.database import db_manager

row = db_manager.execute_query("SELECT value FROM drill_secret WHERE id = ?", (1,))[0]
assert encryption_manager.decrypt_string(row["value"]) == "Zoë, grade 4"
print("encrypted column: decrypts with the same key file")
PY

step "Failures must be reported"
listing() { in_image sh -c 'ls -A /app/data/backups'; }
before=$(listing)
if db_password=wrong in_image python scripts/backup_database.py backup >"$work/out" 2>&1; then
  fail "a backup with a wrong password exited 0"
fi
# The openwebui dump still succeeds with its own password; snflwr_db must leave nothing.
new=$(comm -13 <(sort <<<"$before") <(listing | sort) | grep -v '^snflwr_owui_postgres_' || true)
[ -z "$new" ] || fail "a failed backup left files behind: $new"
echo "wrong password: reported, and no file left that looks like a backup"

in_image sh -c 'gunzip -c "$1" | head -c 60000 | gzip > /app/data/backups/snflwr_postgres_99990101_000000.sql.gz' _ "$main_dump"
if in_image python scripts/backup_database.py verify >"$work/out" 2>&1; then
  fail "a truncated dump passed verification"
fi
echo "truncated dump: rejected"

printf '\nDRILL PASSED: backups made by %s restore into %s with identical data\n' "$image" "$pg_image"
