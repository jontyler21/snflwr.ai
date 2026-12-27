---
---

# Production Deployment Guide

Before anybody but you uses snflwr.ai, read [Current Status](../CURRENT_STATUS.md). It says what is still open, the legal work above all.

## Choose an install

| Install | For | Guide |
|---|---|---|
| One computer | A family that uses one computer | [Quick Start](../guides/QUICKSTART.md) |
| Home server | A family with phones, tablets and laptops | [Home server](../guides/HOME_NETWORK_ACCESS.md) |
| School, one server | A school or a group | [enterprise/README.md](../../enterprise/README.md) |
| School, Kubernetes | A school with its own cluster and people who run it | [enterprise/k8s/README.md](../../enterprise/k8s/README.md) |

All of them need an NVIDIA graphics card with 24 GB of memory for the tutor. **One card answers one child at a time**: read [How Many Children at Once](SCALING_GUIDE.md#how-many-children-at-once) before you buy hardware for a class.

The school version is what the rest of this page is about. A cloud server works like your own one, if it has such a card.

## What runs

| Container | What it does |
|---|---|
| `snflwr-nginx` | The only way in, with HTTPS |
| `snflwr-frontend` | The chat page (Open WebUI) |
| `snflwr-api` | Safety checks, accounts, dashboards. The chat page reaches the tutor only through it |
| `snflwr-ollama` | The tutor and the two safety models |
| `snflwr-db`, `snflwr-redis` | PostgreSQL and Redis |
| `snflwr-celery-worker`, `snflwr-celery-beat` | Emails and the scheduled jobs |
| `snflwr-vault` | Study notes |
| `snflwr-db-tls` | Makes the database's certificate and stops |

```bash
# Every service reads "healthy", except snflwr-db-tls, which reads "Exited (0)"
docker compose --env-file .env.production -f docker/compose/docker-compose.yml ps -a

# Logs of one service
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f snflwr-api
```

Then go through the [checklist](PRODUCTION_DEPLOYMENT_CHECKLIST.md).

## Scheduled jobs

Without the two Celery containers nothing is deleted on time, no backup is made and no digest goes out.

| Job | When |
|---|---|
| Finish deletions on the chat page | Every hour |
| Delete old messages | Every 6 hours |
| Delete expired sign-ins | Every 12 hours |
| Delete old incidents, ended sessions, study notes, errors, reports and audit records | Daily |
| Delete old chats from the chat page | Daily |
| Delete profiles of children under 13 without a parent's consent | Daily |
| Raise the age in a profile a year after it was entered | Daily |
| Warn parents 30 days before something is deleted | Daily |
| Email the daily digest | Daily |
| Back up | Daily, 03:00 UTC |
| Delete old usage counts, tidy the database | Weekly |

[How Long Data Is Kept](../guides/DATA_RETENTION.md) has the periods and their settings.

```bash
docker exec snflwr-celery-worker celery -A utils.celery_config inspect active
```

## Redis that survives a failure

`docker-compose.redis-sentinel.yml` adds two copies of Redis and three watchers, which put a copy in charge when the first one fails. The [school guide](../../enterprise/README.md#redis-high-availability-sentinel) has the start command. To see who is in charge:

```bash
docker exec snflwr-sentinel-1 redis-cli -p 26379 sentinel master mymaster
```

On a single server this helps only when Redis itself fails, not when the server does.

## Install without internet

The images hold the models, so a server without internet can use images that another computer built. On that computer, with the repository and a `.env.production`:

```bash
enterprise/build.sh --model gemma4:31b --safety granite4.1-guardian:8b-q4_K_M
docker save $(docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml config --images | sort -u) | gzip > snflwr-images.tar.gz
```

The file has about 40 GB. Copy it to the server together with the repository at the same version. Keep `.env.production` for this one school only, and move it by a separate, safe way: it holds every key. On the server:

```bash
docker load < snflwr-images.tar.gz
```

Then go on with the certificate in the school guide. Emails still need a mail server that the server can reach.

## Later

| Topic | Guide |
|---|---|
| New versions, and going back | [Upgrading](../guides/UPGRADING.md) |
| Backups, restoring, a copy elsewhere | [Backups and Restore](../guides/DR_RUNBOOK.md) |
| Metrics, alerts, Grafana | [Monitoring](MONITORING_GUIDE.md) |
| Certificates | [HTTPS](HTTPS_DEPLOYMENT_GUIDE.md) |
| Email | [Email](../guides/SMTP_SETUP_GUIDE.md) |
| Your own PostgreSQL server | [PostgreSQL](POSTGRESQL_DEPLOYMENT.md) |
| More servers and cards | [Scaling](SCALING_GUIDE.md) |
| Something is wrong | [Troubleshooting](../guides/TROUBLESHOOTING_GUIDE.md), [Incident Response](INCIDENT_RESPONSE_RUNBOOK.md) |
