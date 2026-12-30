# Disaster Recovery Runbook

This document is the operator-facing companion to `tests/test_dr_restore_end_to_end.py`. The test enforces that the engineering surface works; this runbook tells you how to use it under stress.

For incident triage and severity classification, see `docs/deployment/INCIDENT_RESPONSE_RUNBOOK.md` first. This runbook covers the narrower scope of *getting data back* once you have already decided you need to.

## RPO / RTO targets

These are operator commitments per deployment tier. The DR test (`tests/test_dr_restore_end_to_end.py`) keeps the engineering path honest; meeting these numbers in practice depends on you running backups on the cadence below.

| Tier | Database | RPO (max data loss) | RTO (max downtime) | Backup cadence |
|---|---|---|---|---|
| **One computer, without Docker** | SQLite + SQLCipher, on the computer or on a [USB stick](../deployment/USB_DEPLOYMENT_GUIDE.md) | 1 day | 1 hour | Once a day by itself while snflwr.ai runs, onto the same disk. The parent copies it somewhere else |
| **Home Server** | SQLite + SQLCipher in docker volume | 1 day | 30 minutes, and on a new computer the time to download the models | Once a day at 03:00 by itself, onto the same disk. The parent copies it somewhere else |
| **Enterprise (default)** | PostgreSQL (single) | 15 minutes | 2 hours | `pg_dump` via cron. No WAL/PITR; RPO bounded by the dump cadence. |
| **Enterprise (HA, CloudNativePG)** | PostgreSQL (3-node) | seconds (RPO) | seconds (RTO) | Streaming replication + automatic failover (standby promoted, `-rw` repoints). Continuous WAL archiving to object storage → point-in-time recovery within the retention window. See `enterprise/k8s/postgres-cnpg.yaml`. |
| **Enterprise** | Redis | n/a (cache) | seconds | HA via Sentinel (`redis-sentinel.yaml`): 3 Sentinels auto-promote a replica if the master fails; clients reconnect automatically. Single-replica default has no failover. |

These numbers reflect "tutoring transcripts and learning analytics, not financial data" — they would be too loose for billing systems and are too tight for archive-grade compliance storage. Tighten the Enterprise tier in writing before you sign with a customer whose policy demands lower RPO.

## Backup

Wired by the `scripts/backup_database.py backup` CLI. The script:

- Routes to `backup_sqlite()` or `backup_postgresql()` based on `system_config.DB_TYPE`.
- Writes to `$BACKUP_PATH` (defaults to `$APP_DATA_DIR/backups`).
- Names files `snflwr_<kind>_<UTC-timestamp>.…`. All files of one run carry the same time, and `restore --run <time>` puts them back together.
- Compresses by default (`COMPRESS_BACKUPS=true`); writes a `.json` sidecar with size, type, timestamp.
- Retains for `BACKUP_RETENTION_DAYS` (default 30) and prunes older files. While one kind cannot be saved, its newest backup is kept, however old.
- Reads each PostgreSQL dump back in full before it counts as a backup. A failed or unreadable dump leaves no `snflwr_*` file behind.
- Reports any failure the same way: exit code 1 (a failed Celery task in Compose), an email to `ADMIN_EMAIL` when SMTP is on, and a ping to `<BACKUP_HEARTBEAT_URL>/fail`.

**What a run saves**

| Kind | What it holds | Home | School | Kubernetes |
|---|---|---|---|---|
| `sqlite` / `postgres` | snflwr.ai's own database | yes | yes | yes |
| `webui` / `owui_postgres` | Open WebUI's database: chat logins and saved chats | yes | yes | yes |
| `vault` | The Study Vault's notes | yes | yes | not used there |
| `uploads` | Files uploaded to Open WebUI. Students cannot upload, so these are an administrator's | yes | yes | **no**, see its [README](../../enterprise/k8s/README.md#back-up-and-restore) |
| `key` | The encryption key, locked | yes | yes | no, the installer keeps it |

Open WebUI's search index is not saved. After a restore, rebuild it under Admin Settings > Documents if you use uploaded documents.

**Chats, notes and uploads are encrypted in the backup.** They are readable where they live, so their files end in `.sealed` and are encrypted with the key in `$APP_DATA_DIR/.encryption_key`. An encrypted `webui.db` keeps its own encryption (`CHAT_DB_ENCRYPTION_KEY` in `.env.home`) and is saved as `.db`.

**A deleted child's data stays in the backups until they expire**, after `BACKUP_RETENTION_DAYS` here and `OFFHOST_RETENTION_DAYS` off-host. Restoring an older backup brings that data back: delete the child again afterwards. What was past its [period](DATA_RETENTION.md) goes with the next daily cleanup.

**SQLite backups copy the encrypted file as-is.** The database key (`DB_ENCRYPTION_KEY`) is *not* in the backup. Restoring a SQLite backup on a host that does not have the same `DB_ENCRYPTION_KEY` (or operator passphrase + `encryption.meta.json`) will produce a file the app cannot open. See `ENCRYPTION_KEY_RECOVERY.md` before you find this out at 3am.

**The key that encrypts names, emails and chats is backed up locked.** Names, birthdates, emails, chats and incident text are encrypted inside both database types with the key in `$APP_DATA_DIR/.encryption_key`. Without it a restored database has every row, but nobody can read those columns. Every run therefore writes `snflwr_key_<UTC-timestamp>.locked` next to the dump: the same key, locked with `MASTER_KEY_PASSPHRASE`.

- Set `MASTER_KEY_PASSPHRASE` to 16 characters or more in the environment of the process that runs the backup and of the API. `scripts/setup_production.py` generates one. For an existing install: `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Adding it does not change the key in use.
- **Save the passphrase somewhere other than this server**, in a password manager for example. It is never written to a backup. Without it the locked key cannot be opened, and the backup cannot be read.
- Do not change or remove it afterwards. Backups made earlier open only with the passphrase they were made with, and a key file that is itself locked needs it for the API to start.
- A run that cannot make a usable locked key saves the databases and then reports failure. That happens when the passphrase is missing, too short or still the example value, and when the key does not open the data in the database (the backup process and the API must use the same data directory or `MASTER_KEY_FILE`).
- `KEY_BACKUP_ENABLED=false` turns this off. Do that only if you keep a copy of the key file yourself.

### Installs that start with `start_snflwr`

`start_snflwr.sh`, `start_snflwr.ps1` and `START_SNFLWR.bat` run snflwr.ai without Docker and only the chat page in it. There the API makes the backup itself: five minutes after the start, and once a day while it runs. It saves the same files as at home, and copies the chat page's data out of its Docker volume for that. If something can't be saved, the operator (`ADMIN_EMAIL`) gets an email.

- The backups are in `backups` in the data folder, on the same disk. **A broken disk takes both.** Set `BACKUP_PATH` in `.env` to a folder on another disk, or copy them somewhere else now and then.
- The first start of a version that does this adds `MASTER_KEY_PASSPHRASE` and `WEBUI_SECRET_KEY` to `.env`, if they are missing. Everybody signs in to the chat page again once. **Keep a copy of `.env` in a safe place, not together with the backups.** On another computer the backup opens only with it.
- To make one now, for example before an upgrade, open a second terminal (on Windows, PowerShell) in the snflwr.ai folder while snflwr.ai is running:

  ```bash
  venv/bin/python scripts/backup_database.py backup --chat-container open-webui       # Linux
  venv\Scripts\python scripts\backup_database.py backup --chat-container open-webui   # Windows
  ```

- `BACKUP_ENABLED=false` in `.env` turns them off.

**Use PostgreSQL client tools of the server's major version (16).** The API image has them. On bare metal, install `postgresql-client-16`: older clients refuse to dump, and dumps from 17 or later make a restore into 16 report `unrecognized configuration parameter "transaction_timeout"`.

### Schedule it

The script is a one-shot — wire it to a scheduler.

**Home — Docker (nothing to add)**

`backup-cron` in `docker/compose/docker-compose.home.yml` runs the backup every day at 03:00 (`BACKUP_HOUR`). The backups are on the same disk as everything else, so copy them to another place: set up the off-host copy below, or copy them to a USB stick now and then:

```bash
docker cp snflwr-backup-cron:/app/data/backups ./snflwr-backups
```

Keep a copy of `.env.home` too, but not together with the backups. Without it they cannot be read.

**Home without Docker (systemd timer)**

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

`celery-worker` in `docker/compose/docker-compose.yml` runs the backup every day at 03:00 UTC, on `celery-beat`'s schedule. It saves everything in the table above into the `snflwr-backups` volume. That volume is on the same machine as the database, so set up the off-host copy below too.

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
rsync -avz --include='snflwr_*' --exclude='*' \
    $BACKUP_PATH/ snflwr-backup@backup.host:/backups/snflwr/
```

### Heartbeat (don't trust a backup nobody is watching)

A scheduled backup that silently stops running looks identical to one that's succeeding — until you need a restore and there's nothing there. Set `BACKUP_HEARTBEAT_URL` to a [healthchecks.io](https://healthchecks.io)-style check. Each successful run (after the off-host copy) pings the URL; each failure pings `<URL>/fail`. Configure the check's period to your backup schedule + grace, and it alarms if a ping is ever missed — catching a dead cron timer, a full disk, or a broken off-host destination.

## Restore — host lost? Pull from off-host first

If the machine itself is gone, the local `$BACKUP_PATH` is gone with it. Pull the backup back down from the remote before restoring:

```bash
# List what's off-host (newest first), then pull the one you want.
rclone lsf "$RCLONE_REMOTE" --include "snflwr_*" | sort
python scripts/backup_database.py pull --run <TIMESTAMP>     # everything from one run
# -> lands in $BACKUP_PATH; now restore from it as below.
```

`tests/test_offhost_backup.py::TestPullOffhost::test_pull_then_restore_recovers_data` exercises this exact pull→restore path end-to-end, so it's a proven recovery route, not just documentation.

## Restore — home

On a Docker install, everything runs from the shipped image. `DC` keeps the commands short:

```bash
DC="docker compose --env-file .env.home -f docker/compose/docker-compose.home.yml"

# 1. Only on a new computer: put your saved .env.home in place BEFORE anything else.
#    It holds the keys, and the backups cannot be read without them. The first command
#    adds the chat database's key if your copy is from before there was one.
python3 scripts/home_setup.py chat-key --env-file .env.home
docker build -t snflwr-api:latest -f docker/Dockerfile .
#    Then bring the backups back, from off-host as described above:
$DC run --rm --no-deps restore pull --run <TIMESTAMP>
#    or from a folder on this computer:
$DC run --rm --no-deps -v "$PWD/snflwr-backups:/saved:ro" --entrypoint sh restore \
    -c 'mkdir -p /app/data/backups && cp /saved/snflwr_* /app/data/backups/'

# 2. Stop everything, and list the backups, newest first.
$DC stop
$DC run --rm --no-deps restore list

# 3. Restore everything from one run. TIMESTAMP is the time in the file names, for
#    example 20260131_030000.
$DC run --rm --no-deps restore restore --run <TIMESTAMP>

# 4. Start again and watch the logs. On a new computer run ./deploy.sh instead of the
#    first command: it also downloads the models.
$DC up -d
$DC logs -f snflwr-api
```

It stops at the first file that fails, and says why. To put back one thing only, use `restore --file /app/data/backups/<FILE>` instead of `--run`.

**To undo a restore**, for example of the wrong file: chats, notes and uploads that were replaced are in `snflwr_replaced_<kind>_<TIMESTAMP>.tar.gz.sealed`. Restore that file with `--file`. The replaced main database is `snflwr.db.pre-restore`, next to the live one. A replaced encryption key is kept as `.encryption_key.replaced-<TIMESTAMP>`. The first two expire like backups.

**Installs that start with `start_snflwr`:** stop snflwr.ai. On a new computer install the same version first, and put your copy of `.env` in its folder. Copy the backup files to `BACKUP_PATH`, or to `backups` in the data folder (`SnflwrAI` in your home folder) when that isn't set. Then run this in the snflwr.ai folder. On Windows, write `venv\Scripts\python` instead of `venv/bin/python`. The first command makes the chat page's container without starting it. `TIME` is the time in the file names, for example 20260131_030000.

```bash
docker compose --env-file .env -f frontend/open-webui/docker-compose.yaml create
venv/bin/python scripts/backup_database.py list
venv/bin/python scripts/backup_database.py restore --run TIME --chat-container open-webui
```

Then start snflwr.ai as before.

If the restore succeeds but the app cannot read the DB on startup, the most likely cause is encryption key mismatch — see `ENCRYPTION_KEY_RECOVERY.md`.

## Restore — PostgreSQL

With Docker Compose, everything runs from the shipped image. `DC` keeps the commands short:

```bash
DC="docker compose --env-file .env.production -f docker/compose/docker-compose.yml"

# 1. Stop everything that writes. Leave postgres running.
$DC stop snflwr-api open-webui snflwr-vault celery-worker celery-beat
$DC up -d --wait postgres

# 2. Only on a new server: set MASTER_KEY_PASSPHRASE in .env.production to the one you
#    saved, then bring the backups back from off-host.
$DC run --rm --no-deps restore pull --run <TIMESTAMP>

# 3. Restore everything from one run: the key first, then the databases, notes and
#    uploads. `restore list` shows what there is; TIMESTAMP is the time in the names.
$DC run --rm --no-deps restore restore --run <TIMESTAMP>

# 4. Start again. Not before: an API that starts without the key creates a new one,
#    which opens none of the data.
$DC up -d
$DC exec snflwr-api python -c "import urllib.request as u; print(u.urlopen('http://localhost:8000/health').status)"
```

If a different key was already there, it is kept next to the restored one as `.encryption_key.replaced-<TIMESTAMP>`. If `MASTER_KEY_FILE` is set (Kubernetes), the restore refuses: the locked file is itself a valid key file, so provide it there together with the passphrase.

A restore that exits with code 1 did not complete; the reason is in the last lines of its output. `restore --file /app/data/backups/<FILE>` puts back one file only, and the file name decides where it goes. On bare metal, run the same `restore` commands with the PostgreSQL 16 client tools installed.

`pg_restore --clean --if-exists` drops tables before recreating them. There is no `.pre-restore` safety copy on the Postgres side. If you are not 100% sure of the source backup, make a backup of the current state *before* you restore.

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
- Chats, notes and uploads come back (`tests/test_app_data_backup.py` and the drill below).
- An off-host backup destination is reachable (depends on your rclone / rsync config).
- Postgres restore works (see below).
- The full app can serve user traffic against the restored DB (the test imports the schema; it does not run the FastAPI lifespan).

`scripts/ci/backup_restore_drill.sh <api-image>` proves the PostgreSQL side, and runs every Monday in `.github/workflows/dr-drill.yml`. The shipped image backs up both databases and the locked key, the server, its data and the key are destroyed, the same image restores into an empty PostgreSQL 16, every row, sequence and definition is compared, and an encrypted value, a Study Vault note and an uploaded file are read back with only the backup and the passphrase. It also checks that no chat, note or upload can be read in the backup files. It also checks that a failed backup and a truncated dump are reported. Run it yourself after changing the image, the backup script or the PostgreSQL version.

Schedule a quarterly *live* drill where you restore last week's backup into a staging environment, point a TestClient at it, and run the smoke suite. The engineering test catches regressions; the live drill catches everything the test can't simulate (disk-full conditions, off-host copy lag, key-vault outages, the cron timer never having fired).
