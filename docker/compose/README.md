# Docker Compose Files

## Main Stack

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d
```

`docker-compose.yml` runs the full production stack: nginx, Open WebUI, Snflwr API, Ollama, PostgreSQL, Redis, Celery worker, Celery beat, and the study vault. `snflwr-db-tls` makes the database certificate and then exits, which is normal.

Compose does not read `.env.production` by itself, so pass `--env-file .env.production` to **every** command (`ps`, `logs` and `down` too). First-time setup is in [enterprise/README.md](../../enterprise/README.md).

## Home Stack (One Family, One Computer)

```bash
./deploy.sh
```

Use `deploy.sh` rather than `docker compose up`: it creates the keys in `.env.home`, has you create the owner account before other devices can connect, and works out the HTTPS addresses. See [Using snflwr.ai from other devices at home](../../docs/guides/HOME_NETWORK_ACCESS.md).

`docker-compose.home.yml` runs SQLite/SQLCipher, Ollama, Snflwr API (safety proxy + Parent/Admin Dashboards), Open WebUI, automated encrypted backups, the **SilverBullet (MIT) Academic Study Vault**, and a Caddy HTTPS gateway for the other devices in the home.

## Add-on Files

Combine with the home or production stack using multiple `-f` flags:

| File | What it adds |
|------|-------------|
| `docker-compose.tier1.yml` | **Tier 1 Appliance Suite**: Caddy auto-HTTPS gateway, Speaches offline CPU voice (reads answers aloud with Kokoro/Piper; Whisper speech input for administrators only), Excalidraw visual whiteboard, and optional Kiwix offline K–12 encyclopedia (`--profile library`) |
| `docker-compose.tier2.yml` | **Tier 2 School / Ops Suite**: Uptime Kuma v2 monitoring & backup-cron heartbeat alerts, plus optional allowlisted K–12 SearXNG live search (`--profile search`, default OFF) |
| `docker-compose.gpu.yml` | NVIDIA GPU passthrough for Ollama |
| `docker-compose.redis-sentinel.yml` | Redis HA with 3 Sentinel nodes for automatic failover |
| `docker-compose.monitoring.yml` | Prometheus, Alertmanager and Grafana for the production stack: [Monitoring Guide](../../docs/deployment/MONITORING_GUIDE.md) |
| `docker-compose.ollama-cluster.yml` | Several graphics cards behind one address. Unfinished: the API isn't connected to it, see the [Scaling Guide](../../docs/deployment/SCALING_GUIDE.md#more-graphics-cards) |

Example — Home stack + Tier 1 + Tier 2 monitoring (add `--profile library` / `--profile search` for Kiwix / allowlisted SearXNG):

```bash
docker compose \
  -f docker/compose/docker-compose.home.yml \
  -f docker/compose/docker-compose.tier1.yml \
  -f docker/compose/docker-compose.tier2.yml \
  up -d
```

To also include the **Kiwix Offline Encyclopedia** (Simple English Wikipedia, PhET Science Simulations, Project Gutenberg Classics):

```bash
python3 scripts/download_offline_library.py --pack starter
docker compose \
  -f docker/compose/docker-compose.home.yml \
  -f docker/compose/docker-compose.tier1.yml \
  -f docker/compose/docker-compose.tier2.yml \
  --profile library \
  up -d
```

Example — Enterprise stack with Redis HA:

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.redis-sentinel.yml \
  up -d
```
