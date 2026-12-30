# Docker Configuration

Docker images and compose files for snflwr.ai.

## Dockerfiles

| File | Purpose |
|------|---------|
| `Dockerfile` | Production API image (FastAPI + safety pipeline) |
| `Dockerfile.dev` | Development environment |
| `Dockerfile.ollama` | Ollama with Snflwr models baked in (configurable via build args) |

## Compose Files

See [compose/README.md](compose/README.md) for usage.

| File | Purpose |
|------|---------|
| `docker-compose.yml` | Full production stack (all services) |
| `docker-compose.redis-sentinel.yml` | Redis HA add-on |
| `docker-compose.monitoring.yml` | Prometheus, Alertmanager and Grafana add-on for the school stack |
| `cards/docker-compose.cards.yml` | Several 96 GB graphics cards that share the students. `scripts/several_cards.py` writes it. Not ready for students yet, see the [Scaling Guide](../docs/deployment/SCALING_GUIDE.md#more-graphics-cards) |

## Building Images

```bash
# Build API image
docker build -f docker/Dockerfile -t snflwr-api:latest .

# Build Ollama. All four build args are required.
docker build -f docker/Dockerfile.ollama \
  --build-arg CHAT_MODEL=gemma4:31b \
  --build-arg TUTOR_MODEL=snflwr.ai-31b \
  --build-arg SAFETY_MODEL=granite4.1-guardian:8b-q4_K_M \
  --build-arg DISCLOSURE_MODEL=gemma4:e4b \
  -t snflwr-ollama:latest .
```

For the school stack, use `enterprise/build.sh` instead. It picks the certified tutor for the server's GPU and writes the matching names to `.env.production`. The build refuses the name `snflwr.ai-31b` on any base other than `gemma4:31b`, because the app trusts that name.
