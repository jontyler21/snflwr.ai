#!/usr/bin/env bash
# Install pg_dump/pg_restore of the major version production runs, on a CI runner.
#
# The distribution's own postgresql-client follows the runner image, not the
# product. When ubuntu-latest moved to client 18, the restore drill began to fail
# against the PostgreSQL 16 server with: unrecognized configuration parameter
# "transaction_timeout".
#
# The major version is read from docker/compose/docker-compose.yml so that it
# cannot drift from what is shipped.
set -euo pipefail

cd "$(dirname "$0")/../.."
major=$(sed -nE 's/^ *image: postgres:([0-9]+).*/\1/p' docker/compose/docker-compose.yml)
[[ "$major" =~ ^[0-9]+$ ]] || {
  echo "::error::no single postgres image found in docker-compose.yml (got: '$major')"
  exit 1
}

sudo apt-get update -qq
sudo apt-get install -y -qq postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
sudo apt-get install -y -qq "postgresql-client-${major}"

# The runner may already carry a newer client, and Debian's /usr/bin/pg_dump wrapper
# picks the newest one installed. Put the wanted version first for later steps.
bin="/usr/lib/postgresql/${major}/bin"
"$bin/pg_dump" --version
"$bin/pg_restore" --version
echo "$bin" >> "${GITHUB_PATH:?set by GitHub Actions}"
