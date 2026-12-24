#!/bin/sh
# One-shot: create the certificate Postgres serves TLS with.
#
# The API refuses to start in production unless POSTGRES_SSLMODE is `require` or
# stricter, and the stock Postgres image ships with TLS off, so without this
# step every connection fails with "server does not support SSL".
#
# Runs in the `postgres-tls` service before Postgres on every `up`. It keeps an
# existing certificate and replaces one that is close to expiry. The key never
# leaves the `postgres-tls` volume, which only the postgres service mounts.
#
# The certificate is self-signed. `sslmode=require` encrypts the connection and
# does not check who issued the certificate, which fits a database that is
# reachable only on the private compose network.
set -eu

TLS_DIR="${TLS_DIR:-/tls}"
CERT="$TLS_DIR/server.crt"
KEY="$TLS_DIR/server.key"
# uid/gid of the `postgres` user in the postgres:*-alpine images. Postgres
# refuses a key file that is owned by anyone else or readable by others.
PG_OWNER="${PG_OWNER:-70:70}"
VALID_DAYS=3650
RENEW_WITHIN_SECONDS=$((30 * 24 * 3600))

if [ -s "$CERT" ] && [ -s "$KEY" ] \
    && openssl x509 -in "$CERT" -noout -checkend "$RENEW_WITHIN_SECONDS" >/dev/null 2>&1; then
    echo "init-postgres-tls: keeping the existing certificate."
else
    umask 077
    openssl req -x509 -nodes -newkey ec -pkeyopt ec_paramgen_curve:P-256 \
        -days "$VALID_DAYS" -subj "/CN=postgres" \
        -addext "subjectAltName=DNS:postgres,DNS:snflwr-db" \
        -keyout "$KEY.new" -out "$CERT.new" 2>/dev/null
    mv "$KEY.new" "$KEY"
    mv "$CERT.new" "$CERT"
    echo "init-postgres-tls: created a new certificate."
fi

chown "$PG_OWNER" "$KEY" "$CERT"
chmod 600 "$KEY"
chmod 644 "$CERT"
