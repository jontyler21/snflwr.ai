# Disaster Recovery Runbook

This document is the operator-facing companion to `tests/test_dr_restore_end_to_end.py`. The test enforces that the engineering surface works; this runbook tells you how to use it under stress.

For incident triage and severity classification, see `docs/deployment/INCIDENT_RESPONSE_RUNBOOK.md` first. This runbook covers the narrower scope of *getting data back* once you have already decided you need to.

## RPO / RTO targets

These are operator commitments per deployment tier. The DR test (`tests/test_dr_restore_end_to_end.py`) keeps the engineering path honest; meeting these numbers in practice depends on you running backups on the cadence below.

| Tier | Database | RPO (max data loss) | RTO (max downtime) | Backup cadence |
|---|---|---|---|---|
| **Family / USB** | SQLite + SQLCipher, on the USB stick | 4 hours | 1 hour | Manual or one-shot — parent runs backup before unplugging |
| **Home Server** | SQLite + SQLCipher in docker volume | 1 hour | 30 minutes | Systemd timer or cron every hour |
| **Enterprise (default)** | PostgreSQL (single) | 15 minutes | 2 hours | `pg_dump` via cron. No WAL/PITR; RPO bounded by the dump cadence. |
| **Enterprise (HA, CloudNativePG)** | PostgreSQL (3-node) | seconds (RPO) | seconds (RTO) | Streaming replication + automatic failover (standby promoted, `-rw` repoints). Continuous WAL archiving to object storage → point-in-time recovery within the retention window. See `enterprise/k8s/postgres-cnpg.yaml`. |
| **Enterprise** | Redis | n/a (cache) | seconds | HA via Sentinel (`redis-sentinel.yaml`): 3 Sentinels auto-promote a replica if the master fails; clients reconnect automatically. Single-replica default has no failover. |

These numbers reflect "tutoring transcripts and learning analytics, not financial data" — they would be too loose for billing systems and are too tight for archive-grade compliance storage. Tighten the Enterprise tier in writing before you sign with a customer whose policy demands lower RPO.

## Backup

Wired by the `scripts/backup_database.py backup` CLI. The script:

- Routes to `backup_sqlite()` or `backup_postgresql()` based on `system_config.DB_TYPE`.
- Writes to `$BACKUP_PATH` (defaults to `$APP_DATA_DIR/backups`).
- Names files `snflwr_<engine>_<UTC-timestamp>.{db,sql}[.gz]` so they sort chronologically.
- Compresses by default (`COMPRESS_BACKUPS=true`); writes a `.json` sidecar with size, type, timestamp.
- Retains for `BACKUP_RETENTION_DAYS` (default 30) and prunes older files, but only after a new database backup succeeded.
- Reads each PostgreSQL dump back in full before it counts as a backup. A failed or unreadable dump leaves no `snflwr_*` file behind.
- Reports any failure the same way: exit code 1 (a failed Celery task in Compose), an email to `ADMIN_EMAIL` when SMTP is on, and a ping to `<BACKUP_HEARTBEAT_URL>/fail`.

**SQLite backups copy the encrypted file as-is.** The database key (`DB_ENCRYPTION_KEY`) is *not* in the backup. Restoring a SQLite backup on a host that does not have the same `DB_ENCRYPTION_KEY` (or operator passphrase + `encryption.meta.json`) will produce a file the app cannot open. See `ENCRYPTION_KEY_RECOVERY.md` before you find this out at 3am.

**The key that encrypts names, emails and chats is backed up locked.** Names, birthdates, emails, chats and incident text are encrypted inside both database types with the key in `$APP_DATA_DIR/.encryption_key`. Without it a restored database has every row, but nobody can read those columns. Every run therefore writes `snflwr_key_<UTC-timestamp>.locked` next to the dump: the same key, locked with `MASTER_KEY_PASSPHRASE`.

- Set `MASTER_KEY_PASSPHRASE` to 16 characters or more in the environment of the process that runs the backup and of the API. `scripts/setup_production.py` generates one. For an existing install: `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Adding it does not change the key in use.
- **Save the passphrase somewhere other than this server**, in a password manager for example. It is never written to a backup. Without it the locked key cannot be opened, and the backup cannot be read.
- Do not change or remove it afterwards. Backups made earlier open only with the passphrase they were made with, and a key file that is itself locked needs it for the API to start.
- A run that cannot make a usable locked key saves the databases and then reports failure. That happens when the passphrase is missing, too short or still the example value, and when the key does not open the data in the database (the backup process and the API must use the same data directory or `MASTER_KEY_FILE`).
- `KEY_BACKUP_ENABLED=false` turns this off. Do that only if you keep a copy of the key file yourself.

**Use PostgreSQL client tools of the server's major version (16).** The API image has them. On bare metal, install `postgresql-client-16`: older clients refuse to dump, and dumps from 17 or later make a restore into 16 report `unrecognized configuration parameter "transaction_timeout"`.

### Schedule it

The script is a one-shot — wire it to a scheduler.

**Home Server (systemd timer)**

```ini
# /etc/systemd/system/snflwr-backup.service
[Unit]
Description=snflwr.ai database backup
After=docker.service

[Service]
Type=oneshot
User=snflwr
WorkingDirectory=/opt/snflwr
ExecStart=/opt/snflwr/.venv/bin/python scripts/backup_database.py backup
```

```ini
# /etc/systemd/system/snflwr-backup.timer
[Unit]
Description=hourly snflwr.ai backup

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
```

`systemctl enable --now snflwr-backup.timer`

**School — Docker Compose (nothing to add)**

`celery-worker` in `docker/compose/docker-compose.yml` runs the backup every day at 03:00 UTC, on `celery-beat`'s schedule. It dumps both databases, `snflwr_db` and `openwebui` (student accounts and chat history), into the `snflwr-backups` volume. That volume is on the same machine as the database, so set up the off-host copy below too. Open WebUI's uploaded files and search index (the `open-webui-data` volume) are not included.

```bash
# Run one now, check the newest one, and list them
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec -u snflwr celery-worker python scripts/backup_database.py backup
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec -u snflwr celery-worker python scripts/backup_database.py verify
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec -u snflwr celery-worker python scripts/backup_database.py list
```

The default gives an RPO of one day, not the 15 minutes in the table above. For less, run the first command from cron as often as you need.

**Enterprise — bare-metal (cron)**

```
*/15 * * * * /opt/snflwr/.venv/bin/python /opt/snflwr/scripts/backup_database.py backup >> /var/log/snflwr-backup.log 2>&1
```

**Enterprise — Kubernetes (CronJob)**

The k8s stack ships a daily backup CronJob (`enterprise/k8s/backup-cronjob.yaml`)
that runs `backup_database.py backup` in the API image against the shared
ConfigMap/Secret, writing to a `snflwr-backups` PVC (off-host-capable via the
rclone env). `scripts/k8s_deploy.sh` applies it. Tighten the schedule to your RPO,
and restore with `scripts/k8s_restore.sh`:

```
kubectl -n snflwr-ai get cronjob snflwr-db-backup
kubectl -n snflwr-ai create job --from=cronjob/snflwr-db-backup backup-manual   # ad-hoc run
```

> The home stack schedules backups with a compose sidecar (`backup-cron`); the
> heartbeat + operator-alert-on-failure described below apply to all three.

### Off-host destination

Local backups protect against `rm -rf` and SQLite corruption. They do **not** protect against host failure. A backup nobody has copied off-box is a backup that didn't happen.

**This is now built into the backup script** via rclone. When enabled, every successful local backup (with its `.json` metadata and the locked encryption key) is pushed to the configured remote, and the backup run **fails closed** — a non-zero exit — if the off-host copy cannot be made, so your scheduler/monitoring alarms instead of silently keeping a local-only copy.

rclone ships inside the Docker image; on bare metal `install.py` offers to install it (or `curl https://rclone.org/install.sh | sudo bash`).

```bash
# 1. Configure a remote once (interactive). Backblaze B2 is cheap and not AWS.
rclone config            # creates ~/.config/rclone/rclone.conf

# 2. Enable off-host in .env:
#    OFFHOST_BACKUP_ENABLED=true
#    RCLONE_REMOTE=b2:snflwr-backups-prod
#    OFFHOST_RETENTION_DAYS=30        # optional; defaults to BACKUP_RETENTION_DAYS
#    RCLONE_CONFIG=/etc/snflwr/rclone.conf   # optional; non-default config path

# 3. The scheduled `backup_database.py backup` run now copies off-host
#    automatically and prunes remote backups older than the retention window.
```

With Docker Compose, put the finished `rclone.conf` in `enterprise/rclone/` (see the README there) and set the same variables in `.env.production`.

`RCLONE_REMOTE` must be of the form `remote:path` (validated before rclone is invoked). Remote retention is enforced with `rclone delete <remote> --min-age <N>d` after each successful upload; a prune failure is logged but does not fail the backup (mirroring local cleanup).

If you prefer rsync to a host on a separate network segment instead, disable the built-in path (`OFFHOST_BACKUP_ENABLED=false`) and wire your own post-backup step:

```bash
rsync -avz --include='*.gz' --include='*.json' --include='*.locked' --exclude='*' \
    $BACKUP_PATH/ snflwr-backup@backup.host:/backups/snflwr/
```

### Heartbeat (don't trust a backup nobody is watching)

A scheduled backup that silently stops running looks identical to one that's succeeding — until you need a restore and there's nothing there. Set `BACKUP_HEARTBEAT_URL` to a [healthchecks.io](https://healthchecks.io)-style check. Each successful run (after the off-host copy) pings the URL; each failure pings `<URL>/fail`. Configure the check's period to your backup schedule + grace, and it alarms if a ping is ever missed — catching a dead cron timer, a full disk, or a broken off-host destination.

## Restore — host lost? Pull from off-host first

If the machine itself is gone, the local `$BACKUP_PATH` is gone with it. Pull the backup back down from the remote before restoring:

```bash
# List what's off-host (newest first), then pull the one you want.
rclone lsf "$RCLONE_REMOTE" --include "snflwr_*" | sort
python scripts/backup_database.py pull --file snflwr_sqlite_<TIMESTAMP>.db.gz
python scripts/backup_database.py pull --file snflwr_key_<TIMESTAMP>.locked
# -> lands in $BACKUP_PATH; now restore from it as below.
```

`tests/test_offhost_backup.py::TestPullOffhost::test_pull_then_restore_recovers_data` exercises this exact pull→restore path end-to-end, so it's a proven recovery route, not just documentation.

## Restore — SQLite

On a Docker home install, everything runs from the shipped image, which has the backups in its data volume. `DC` keeps the commands short:

```bash
DC="docker compose --env-file .env.home -f docker/compose/docker-compose.home.yml"

# 1. Stop everything that uses the database.
$DC stop snflwr-api backup-cron

# 2. List backups, newest first. On a new computer, first put your saved .env.home
#    in place: it holds DB_ENCRYPTION_KEY and MASTER_KEY_PASSPHRASE, and the backups
#    cannot be read without them. Then pull the backup files as described above, with
#    `$DC run --rm --no-deps backup-cron` in front of each command.
$DC run --rm --no-deps backup-cron python scripts/backup_database.py list

# 3. Restore. The script saves the current DB as `.db.pre-restore` first.
$DC run --rm --no-deps backup-cron python scripts/backup_database.py restore --file /app/data/backups/snflwr_sqlite_<TIMESTAMP>.db.gz

# 4. Only on a new computer: put the encryption key back BEFORE the API starts.
$DC run --rm --no-deps backup-cron python scripts/backup_database.py restore --file /app/data/backups/snflwr_key_<TIMESTAMP>.locked

# 5. Start again and watch the logs.
$DC up -d
$DC logs -f snflwr-api
```

Without Docker, run the same `python scripts/backup_database.py` commands in the install folder, with the files in `$BACKUP_PATH`.

The `.db.pre-restore` safety copy is your one chance to back out if you restored the wrong file. **Do not delete it for at least 24 hours.**

If the restore succeeds but the app cannot read the DB on startup, the most likely cause is encryption key mismatch — see `ENCRYPTION_KEY_RECOVERY.md`.

## Restore — PostgreSQL

With Docker Compose, everything runs from the shipped image. `DC` keeps the commands short:

```bash
DC="docker compose --env-file .env.production -f docker/compose/docker-compose.yml"

# 1. Stop everything that writes to the databases. Leave postgres running.
$DC stop snflwr-api open-webui celery-worker celery-beat
$DC up -d --wait postgres

# 2. Only on a new server: set MASTER_KEY_PASSPHRASE in .env.production to
#    the one you saved, then bring the backups back from off-host. Pull all three.
$DC run --rm --no-deps celery-worker python scripts/backup_database.py pull --file snflwr_postgres_<TIMESTAMP>.sql.gz
$DC run --rm --no-deps celery-worker python scripts/backup_database.py pull --file snflwr_owui_postgres_<TIMESTAMP>.sql.gz
$DC run --rm --no-deps celery-worker python scripts/backup_database.py pull --file snflwr_key_<TIMESTAMP>.locked

# 3. Restore both databases. The file name decides which database is restored.
$DC run --rm --no-deps celery-worker python scripts/backup_database.py restore --file /app/data/backups/snflwr_postgres_<TIMESTAMP>.sql.gz
$DC run --rm --no-deps celery-worker python scripts/backup_database.py restore --file /app/data/backups/snflwr_owui_postgres_<TIMESTAMP>.sql.gz

# 4. Only on a new server: put the encryption key back BEFORE the API starts.
#    An API that starts without it creates a new key, which opens none of the data.
$DC run --rm --no-deps celery-worker python scripts/backup_database.py restore --file /app/data/backups/snflwr_key_<TIMESTAMP>.locked

# 5. Start again.
$DC up -d
$DC exec snflwr-api python -c "import urllib.request as u; print(u.urlopen('http://localhost:8000/health').status)"
```

If a different key was already there, it is kept next to the restored one as `.encryption_key.replaced-<TIMESTAMP>`. If `MASTER_KEY_FILE` is set (Kubernetes), the restore refuses: the locked file is itself a valid key file, so provide it there together with the passphrase.

A restore that exits with code 1 did not complete; the reason is in the last lines of its output. On bare metal, run the same `restore --file` commands with the PostgreSQL 16 client tools installed.

`pg_restore --clean --if-exists` drops tables before recreating them. There is no `.pre-restore` safety copy on the Postgres side — take a `pg_dump` of the current state *before* running restore if you are not 100% sure of the source backup.

## After restore

1. Spot-check at least one child profile: did encrypted columns (name, email) decrypt cleanly?
2. Tail `audit_log` for the last hour to confirm the app is writing.
3. Decide whether to publish a status update (per the incident runbook's communication ladder).
4. Schedule the next backup explicitly if the timer was disabled during recovery.

## What the engineering test guarantees vs. what it doesn't

`tests/test_dr_restore_end_to_end.py` runs on every PR and proves:

- The backup CLI writes a real gzip-compressed SQLite file.
- A corrupted live DB can be restored from that backup.
- The schema and seeded data survive the round-trip byte-identical.
- Post-restore writes succeed (no read-only file mode regressions).
- A `.pre-restore` safety copy of the live DB is saved before overwrite.

It does **not** prove:

- Encryption key recovery works (`tests/test_key_backup.py` and the drill below).
- An off-host backup destination is reachable (depends on your rclone / rsync config).
- Postgres restore works (see below).
- The full app can serve user traffic against the restored DB (the test imports the schema; it does not run the FastAPI lifespan).

`scripts/ci/backup_restore_drill.sh <api-image>` proves the PostgreSQL side, and runs every Monday in `.github/workflows/dr-drill.yml`. The shipped image backs up both databases and the locked key, the server, its data and the key are destroyed, the same image restores into an empty PostgreSQL 16, every row, sequence and definition is compared, and an encrypted value is read back with only the backup and the passphrase. It also checks that a failed backup and a truncated dump are reported. Run it yourself after changing the image, the backup script or the PostgreSQL version.

Schedule a quarterly *live* drill where you restore last week's backup into a staging environment, point a TestClient at it, and run the smoke suite. The engineering test catches regressions; the live drill catches everything the test can't simulate (disk-full conditions, off-host copy lag, key-vault outages, the cron timer never having fired).
