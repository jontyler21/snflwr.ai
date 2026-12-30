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
| `docker-compose.tier1.yml` | Home stack only. Learning tools: a voice that reads answers aloud (Speaches), a whiteboard (Excalidraw), science simulations (PhET, with `--profile library`), and one HTTPS address for all of it (Caddy) |
| `docker-compose.tier2.yml` | Home stack only. A status page that tells you when the tutor or the nightly backup stops (Uptime Kuma) |
| `docker-compose.gpu.yml` | NVIDIA GPU passthrough for Ollama |
| `docker-compose.monitoring.yml` | Prometheus, Alertmanager and Grafana for the production stack: [Monitoring Guide](../../docs/deployment/MONITORING_GUIDE.md) |
| `cards/docker-compose.cards.yml` | Several 96 GB graphics cards that share the students. `scripts/several_cards.py` writes it. Not ready for students yet, see the [Scaling Guide](../../docs/deployment/SCALING_GUIDE.md#more-graphics-cards) |

The home stack with the learning tools and the status page:

```bash
python3 scripts/download_offline_library.py --pack starter   # the simulations, 110 MB
docker compose --env-file .env.home \
  -f docker/compose/docker-compose.home.yml \
  -f docker/compose/docker-compose.tier1.yml \
  -f docker/compose/docker-compose.tier2.yml \
  --profile library \
  up -d --build
```

- Leave out the first command and `--profile library` if you don't want the simulations.
- The first start also downloads the voice, about 700 MB. Until it is there, "read aloud" gives an error.
- `./deploy.sh` starts the home stack alone and takes the add-ons away. Run the command again after each update. Drawings, simulations and the status page's data stay.
- Only the simulations in `data/library` are shown. Wikipedia and the other packs of older versions are not, because no safety check reads what is in them. You can delete those files.
- Each one opens on this computer at `http://localhost:3003` (whiteboard), `http://localhost:3002` (simulations) and `http://localhost:3004` (status page). The first two are also at `https://localhost:8443/whiteboard` and `/library`.
