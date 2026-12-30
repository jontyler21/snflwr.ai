---
---

# Monitoring Guide

What shows whether snflwr.ai works, and where to look when it doesn't. This is about the
server. Alerts about a child go to parents, staff and the safety contact by email and need
none of this.

| You run | Use |
|---------|-----|
| snflwr.ai at home | The admin page. It says when the tutor, the safety check, email or the backup doesn't work. |
| The school version on one server | The admin page, and the [monitoring stack](#monitoring-stack-for-schools) below for emails about the server. |
| Kubernetes, or your own Prometheus | The [`/metrics` address](#your-own-prometheus) with the rules in `enterprise/monitoring/`. |

---

## Health Addresses

| Address | Who can open it | What it says |
|---------|-----------------|--------------|
| `/health/live` | Anyone who reaches the API | The process runs |
| `/health/ready` | Anyone who reaches the API | The database answers. `503` if not |
| `/health` | Anyone who reaches the API | The API runs, and the state of the two safety checks: `safety_classifier` (`available` when it works) and `disclosure_check` (the check for signs of harm) |
| `/health/detailed` | An administrator who is signed in | Database, Redis, background jobs, Ollama, which tutor runs and why tutoring is off, the check for signs of harm, error reports |

`/health` says `"status": "healthy"` as long as the API runs. Read the two safety states as
well.

```bash
docker exec snflwr-api python -c "import os, urllib.request as u; print(u.urlopen('http://localhost:' + os.environ['API_PORT'] + '/health').read().decode())"
```

---

## Monitoring Stack for Schools

Prometheus reads the numbers of the API every 30 seconds, Alertmanager emails
`ADMIN_EMAIL` when something stops working, and Grafana draws the numbers. All three run
beside the school version on the same server.

1. `.env.production` needs two values. The setup wizard writes them. If your file is from an
   earlier version, add them:

   ```bash
   echo "PROMETHEUS_METRICS_TOKEN=$(openssl rand -hex 32)" >> .env.production
   echo "GRAFANA_PASSWORD=$(openssl rand -hex 16)" >> .env.production
   ```

2. Start everything with the monitoring file added:

   ```bash
   docker compose --env-file .env.production \
     -f docker/compose/docker-compose.yml \
     -f docker/compose/docker-compose.monitoring.yml \
     up -d
   ```

3. On the server, open `http://localhost:3005`. The name is `admin`, the password is
   `GRAFANA_PASSWORD`. The page "snflwr.ai" shows what works. From another computer, use an
   SSH tunnel: `ssh -L 3005:localhost:3005 you@server`.

Check once that an alert reaches you. Stop the tutor for 15 minutes when nobody uses it, wait
for the email, and start it again:

```bash
docker stop snflwr-ollama
docker start snflwr-ollama
```

**What it emails about** (`enterprise/monitoring/alerts.yml`)

| Alert | When |
|-------|------|
| ServerDown | The API can't be read for 3 minutes |
| SafetyModelDown, HarmCheckDown | One of the two safety checks doesn't answer for 10 minutes |
| TutorDown | The tutor doesn't answer for 10 minutes |
| GraphicsCardDown | With [several graphics cards](SCALING_GUIDE.md#more-graphics-cards): one of them does not answer for 15 minutes |
| EmailDown | snflwr.ai can't send emails for 30 minutes |
| ServerRestartsOften | More than two restarts in 30 minutes |
| DiskAlmostFull, DiskFull | Over 85% and over 95% |
| MemoryAlmostFull, ProcessorBusy | Over 92% for 15 minutes, over 95% for 30 minutes |

Two things it can't tell you:

- **The whole server is off.** The monitoring runs on the same computer. Have another
  computer open `/health/live` regularly if you need to know at once.
- **The mail server is broken.** The alerts use the same mail server as snflwr.ai. The admin
  page shows a broken mail server too.

If `ServerDown` stays although the API runs, the token in the two containers differs. Run the
command of step 2 again.

---

## Your Own Prometheus

The API answers on `/metrics` in Prometheus' text format when the request carries the token:

```yaml
scrape_configs:
  - job_name: snflwr-api
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/snflwr-metrics-token
    static_configs:
      - targets: ["snflwr-api:8000"]
```

Set the same value as `PROMETHEUS_METRICS_TOKEN` for the API. Without the variable, `/metrics`
answers nobody. An administrator who is signed in can read the same numbers at `/api/metrics`.

| Name | Meaning |
|------|---------|
| `snflwr_service_up{service="..."}` | 1 if the part works, 0 if not: `tutor`, `safety_model`, `harm_check`, and `email` if email is switched on |
| `snflwr_card_up{card="...",part="..."}` | With several graphics cards: 1 if the `tutor` or the `safety models` of this card work, 0 if not |
| `snflwr_uptime_seconds` | How long the API has been running |
| `snflwr_cpu_usage_percent`, `snflwr_cpu_count` | Processor |
| `snflwr_memory_usage_percent`, `snflwr_memory_used_bytes`, `snflwr_memory_total_bytes` | Memory |
| `snflwr_disk_usage_percent`, `snflwr_disk_used_bytes`, `snflwr_disk_total_bytes` | The disk with the data |
| `snflwr_users_total`, `snflwr_users_active` | Accounts of adults |
| `snflwr_profiles_total`, `snflwr_profiles_active` | Children |
| `snflwr_sessions_active`, `snflwr_messages_24h` | Use |
| `snflwr_safety_incidents_24h`, `snflwr_safety_incidents_by_severity{severity="..."}`, `snflwr_alerts_unacknowledged` | Incidents that a parent or teacher was told about, and alerts nobody has marked as read |

There are only counts, never a name or a message. The graphics card isn't included; use
`nvidia-smi`, or NVIDIA's own exporter for Prometheus.

---

## Background Jobs

Cleanup, backups and emails run in `snflwr-celery-worker` and `snflwr-celery-beat` (school) or
`snflwr-backup-cron` and the API (home). When a scheduled job fails, `ADMIN_EMAIL` gets an
email.

```bash
docker logs --since 24h snflwr-celery-worker | grep -iE "error|failed"
```

---

## Finding Production Errors

Every process writes its errors to `errors.log`, whether or not Sentry is set up. This
includes errors logged by libraries, such as a crashed background job. The file has one
JSON object per line and rotates at 10 MB, keeping five older files.

| Install | Location | Read it with |
|---------|----------|--------------|
| Docker Compose (home or school) | `/app/logs/errors.log` on the log volume, shared by all snflwr containers | `docker exec snflwr-api tail -n 50 /app/logs/errors.log` |
| Kubernetes | `/app/logs/errors.log` in each pod, lost when the pod is replaced | `kubectl logs` for the API, worker and beat pods |
| Without Docker | `$LOG_PATH/errors.log`, or `data/logs/errors.log` if `LOG_PATH` is not set | `tail -n 50 data/logs/errors.log` |

Compose installs updated from an earlier version keep their older log files in
`/app/data/logs`.

In each entry, `service.name` says which process failed (`snflwr-api`, `snflwr-worker`,
`snflwr-beat` or `snflwr-backup`) and `error.stack_trace` shows where.

**When a user reports an error:** a failed request returns a `request_id`, also sent as the
`X-Request-ID` header. Search for it:

```bash
docker exec snflwr-api grep '<request_id>' /app/logs/errors.log
```

**To check from the admin account:** `GET /health/detailed` lists `error_reporting` with the
log's location and whether remote reports are on.

Treat these files as private. Email addresses, tokens and IP addresses are redacted, but an
error's text can still quote other data, such as a name.

### Optional: Error Reports to Sentry

Remote reports are off by default, and nothing is sent while they are off. To turn them on,
set these for every snflwr process and restart:

```bash
SENTRY_ENABLED=true
SENTRY_DSN=<your project's address>
```

The address can be sentry.io or a Sentry-compatible server you host yourself. With your own
server, reports stay on your network. With sentry.io they leave it, so check that your
privacy notice and agreements allow that.

| A report contains | A report never contains |
|-------------------|-------------------------|
| Error type, and the file, function and line it passed through | The error's text, or any logged message |
| Which process failed, and the background job's name | Names, email addresses, chat text, or job arguments |
| A random request or job id, which finds the full entry in `errors.log` | URLs, headers, cookies, request bodies, or IP addresses |
| snflwr and Python versions, environment name, time | User, profile or session ids, the computer's name, or install paths |

Only errors are sent. There are no performance traces, sessions or usage data.

`/health/detailed` shows one of these under `error_reporting.remote`:

| Value | Meaning |
|-------|---------|
| `disabled` | Not switched on |
| `active` | Errors are being reported |
| `misconfigured` | `SENTRY_DSN` is empty or still the example value |
| `not_production` | `ENVIRONMENT` is not `production`, `prod` or `staging`. Set `SENTRY_SEND_IN_DEV=true` to send anyway. The home Compose file already does |
| `dependency_missing` | The `sentry-sdk` package is not installed |
| `init_failed` | Sentry rejected the settings. Check `SENTRY_DSN` |
