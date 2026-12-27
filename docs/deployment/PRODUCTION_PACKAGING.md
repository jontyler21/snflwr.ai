---
---

# snflwr.ai - Production Packaging Guide

## Overview

snflwr.ai packages as a **self-contained Docker stack** with all models, code, and dependencies baked into container images. This enables easy deployment to any Docker-compatible hosting platform.

## Production Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Docker Host Server                       │
│                                                             │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  Nginx (SSL Termination & Reverse Proxy)             │  │
│  │  Port 80/443 → Internet                              │  │
│  └────────┬────────────────────────────────────┬────────┘  │
│           │                                    │           │
│  ┌────────▼──────────┐              ┌─────────▼────────┐  │
│  │  Open WebUI       │              │  Snflwr API   │  │
│  │  (Pre-built)      │◄────────────►│  (Custom Build)  │  │
│  │  Port: 8080       │              │  Port: 8000      │  │
│  └────────┬──────────┘              └─────────┬────────┘  │
│           │                                    │           │
│           │         ┌──────────────────────────┤           │
│           │         │                          │           │
│  ┌────────▼─────────▼───┐         ┌───────────▼────────┐  │
│  │  Ollama + Models      │         │  PostgreSQL        │  │
│  │  (Custom Build)       │         │  (Official Image)  │  │
│  │  - certified tutor    │         │  + Redis Cache     │  │
│  │    (snflwr.ai-31b)    │         │                    │  │
│  │  - safety classifier  │         └────────────────────┘  │
│  │    (Granite Guardian) │                                 │
│  └───────────────────────┘                                 │
│                                                             │
│  All containers connected via internal Docker network      │
└─────────────────────────────────────────────────────────────┘
```

## Key Design Decisions

### 1. **Pre-Built Ollama Image with Models**

**Why:** Models are large (about 35GB together). Downloading them on first run causes:
- Slow initial startup (10+ minutes)
- Race conditions (API starts before models ready)
- Network dependency during deployment
- Inconsistent deployments (model versions can change)

**Solution:** Bake models into Ollama Docker image during build time.

**Benefits:**
- ✅ Instant startup (models already present)
- ✅ Consistent deployments (same models every time)
- ✅ Offline deployment capable
- ✅ Version control for models
- ✅ Faster scaling (spin up new instances immediately)

**How:** `docker/Dockerfile.ollama` pulls the base model, the safety classifier and the disclosure model, then creates the tutor from its modelfile. `enterprise/build.sh` passes the certified tutor's name and base.

**Image size:** ~35GB (includes all models)

### 2. **Pre-Built Snflwr API Image**

**Why:** Your safety pipeline code should be:
- Version controlled
- Reproducible
- Fast to deploy
- Independent of Open WebUI changes

**Solution:** Separate Docker image for Snflwr API.

**Benefits:**
- ✅ Independent versioning (API v1.0, v2.0, etc.)
- ✅ Can update API without rebuilding Ollama
- ✅ Horizontal scaling (run multiple API instances)
- ✅ Easier testing and CI/CD

### 3. **Official Open WebUI Image**

**Why:** Open WebUI is actively maintained. Using their official image means:
- Automatic security updates
- Bug fixes from upstream
- Community improvements
- Less maintenance burden

**How we customize it:**
- Mount custom middleware as volume (if needed)
- Configure via environment variables
- Point to Snflwr API for safety checks

**Benefits:**
- ✅ Stay up-to-date with Open WebUI releases
- ✅ Minimal custom code to maintain
- ✅ Community support

### 4. **Single Docker Compose Stack**

All services defined in one `docker-compose.yml`:
- Easy to deploy: one start command
- Easy to update: rebuild the images, then run the start command again
- Self-documenting: All infrastructure as code

## Packaging Process

### Build Phase (One-time setup or when updating)

```bash
# 1. Configure environment
python3 scripts/setup_production.py

# 2. Build images with models baked in
./enterprise/build.sh

# This creates:
# - snflwr-ollama:latest (~35GB) - Ollama + all models
# - snflwr-api:latest (500MB) - Your safety pipeline
```

**Build time:** mostly the model download, about 35GB

### Deployment Phase (Quick - just start containers)

```bash
# Start entire stack
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d

# The first start also copies the models from the image into a volume.
```

## Distribution Methods

### Method 1: Docker Registry (Recommended for SaaS)

**For:** Deploying to cloud platforms, selling to enterprises

```bash
# Tag images
docker tag snflwr-ollama:latest your-registry.com/snflwr-ollama:v1.0
docker tag snflwr-api:latest your-registry.com/snflwr-api:v1.0

# Push to private registry (Docker Hub, AWS ECR, etc.)
docker push your-registry.com/snflwr-ollama:v1.0
docker push your-registry.com/snflwr-api:v1.0

# Customers deploy with:
docker pull your-registry.com/snflwr-ollama:v1.0
docker pull your-registry.com/snflwr-api:v1.0
docker tag your-registry.com/snflwr-ollama:v1.0 snflwr-ollama:latest
docker tag your-registry.com/snflwr-api:v1.0 snflwr-api:latest
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d
```

**Advantages:**
- Professional distribution
- Version control (v1.0, v1.1, etc.)
- Automatic updates possible
- Metrics on usage

**Image sizes:**
- Ollama image: ~35GB
- API image: under 1GB
- Total download: ~36GB (one-time)

### Method 2: Save Images to File (Self-Hosted/Offline)

**For:** Schools with limited internet, air-gapped environments

```bash
# Save images to tarball
docker save snflwr-ollama:latest | gzip > snflwr-ollama-v1.0.tar.gz
docker save snflwr-api:latest | gzip > snflwr-api-v1.0.tar.gz

# Package includes:
# - Image tarballs (~35GB; the models do not compress)
# - docker/compose/
# - .env.production.example
# - enterprise/ (database and Open WebUI start scripts)
# - scripts/owui_connect.py
# - nginx configs
# - Documentation

# Customer loads with:
docker load < snflwr-ollama-v1.0.tar.gz
docker load < snflwr-api-v1.0.tar.gz
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d
```

**Advantages:**
- Works offline
- One-time transfer (USB drive, download)
- No ongoing connection to your servers
- Full privacy

**Package size:** ~35GB

### Method 3: Cloud Marketplace (AWS/Azure/GCP)

**For:** Selling to enterprises via cloud marketplaces

Package as:
- **AWS AMI** - Pre-configured EC2 instance
- **Azure VM Image** - Pre-configured Azure VM
- **GCP Instance Template** - Pre-configured GCE instance

**Advantages:**
- One-click deployment
- Integrated billing
- Enterprise credibility
- Automatic infrastructure setup

## Deployment Targets

### Target 1: Single Server (Small Schools/Families)

**Specs:** a 24 GB NVIDIA graphics card, 24 GB of RAM and about 120 GB of SSD. Without the card, the app doesn't tutor. See [Hardware](../guides/HARDWARE_OPTIMIZATION_GUIDE.md).

**Capacity:** a few children at once. The card answers one child at a time: see [How Many Children at Once](SCALING_GUIDE.md#how-many-children-at-once).

**Deployment:**
```bash
# One command
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d
```

### Target 2: Cloud Server with a Graphics Card

The same as a single server, rented from a cloud provider. The tutor needs a machine with a 24 GB NVIDIA card, so platforms that only run containers without one don't work.

### Target 3: Kubernetes (Large Scale/Enterprise)

**For:** School districts, multi-tenant SaaS

```yaml
# Deploy to K8s cluster
kubectl apply -f kubernetes/
```

**Features:**
- More API servers when they are busy. Graphics cards are not added by themselves
- Zero-downtime updates

**Cost:** $500-2000+/month
**Capacity:** 10,000+ users

## Update Process

### Updating Models or Code

```bash
# 1. Rebuild the images
enterprise/build.sh

# 2. Only if the models changed: the ollama-data volume still holds the old
#    ones, so remove it and let the new image fill it again.
docker compose --env-file .env.production -f docker/compose/docker-compose.yml rm -sf ollama
docker volume rm compose_ollama-data

# 3. Recreate the containers whose image changed
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --wait
```

**Downtime:** the API or Ollama is away while its container is replaced.

## Backup Strategy

```bash
# Backup user data (PostgreSQL)
docker exec snflwr-db pg_dump -U snflwr snflwr_db > backup.sql

# Backup Open WebUI data
docker run --rm -v snflwr_open-webui-data:/data -v $(pwd):/backup \
  alpine tar czf /backup/webui-backup.tar.gz -C /data .

# Restore process is documented in PRODUCTION_DEPLOYMENT_GUIDE.md
```

## Security Considerations

### 1. **Secrets Management**

**Development:**
```bash
# .env.production (not committed to git)
WEBUI_SECRET_KEY=random-generated-key
POSTGRES_PASSWORD=strong-password
SMTP_PASSWORD=email-password
```

**Production:**
- Use Docker Secrets (Swarm)
- Use Kubernetes Secrets (K8s)
- Use AWS Secrets Manager (ECS)
- Use Azure Key Vault (ACI)

### 2. **Network Isolation**

All services on internal Docker network:
- Only Nginx exposed to internet (ports 80/443)
- Database, Ollama, API not directly accessible
- Inter-service communication encrypted (optional)

### 3. **SSL/TLS**

```bash
# Automated with Let's Encrypt
certbot certonly --standalone -d snflwr.ai
```

Or mount certificates as volume:
```yaml
volumes:
  - ./ssl/cert.pem:/etc/nginx/ssl/cert.pem:ro
  - ./ssl/key.pem:/etc/nginx/ssl/key.pem:ro
```

## Monitoring & Logging

### Logs

```bash
# View all logs
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f

# View specific service
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f snflwr-api

# Export logs to file
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs --no-color > logs-$(date +%Y%m%d).txt
```

### Metrics

Add Prometheus + Grafana (optional):
```yaml
# docker-compose.yml
prometheus:
  image: prom/prometheus
  volumes:
    - ./prometheus.yml:/etc/prometheus/prometheus.yml

grafana:
  image: grafana/grafana
  ports:
    - "3001:3000"
```

## Cost Analysis

### Self-Hosted (One-time build + hosting)

**Initial Setup:**
- Development time: $0 (you've already built it)
- Image building: Free (local or CI/CD)

**Ongoing:**
- VPS (24GB RAM): $40-80/month
- Domain: $10/year
- SSL: Free (Let's Encrypt)
- **Total: ~$50-100/month**

### SaaS Distribution

**Per Customer Deployment:**
- Docker images: Already built (shared across customers)
- Each customer runs own instance: $40-80/month (their cost)
- You charge: $200-500/month
- **Margin: $120-420/month per customer**

## Comparison to Traditional Deployment

| Aspect | Docker Packaging | Traditional (npm/Python) |
|--------|------------------|--------------------------|
| Setup time | 5 minutes | 1-2 hours |
| Consistency | Perfect (containers) | Variable (dependencies) |
| Update process | `enterprise/build.sh`, then the start command | Complex migration scripts |
| Portability | Run anywhere (Docker) | OS-specific issues |
| Scaling | Add replicas easily | Complex load balancing |
| Rollback | Change image tag | Restore backups |
| Model management | Baked in | Download on startup |

## Recommended Package for Different Customers

### 1. **Individual Families / Homeschool**
- **Method:** Docker Compose (single server)
- **Distribution:** Documentation + support
- **Pricing:** One-time $99 + $9.99/month hosting guide

### 2. **Small Schools (50-500 students)**
- **Method:** Cloud marketplace or managed hosting
- **Distribution:** One-click deploy on DigitalOcean/AWS
- **Pricing:** $200-500/month subscription

### 3. **School Districts (1000+ students)**
- **Method:** Kubernetes or private cloud
- **Distribution:** Enterprise support + custom deployment
- **Pricing:** $2000-5000/month + setup fee

## Summary

**Production packaging uses:**
1. ✅ Pre-built Docker images with models baked in
2. ✅ Docker Compose for orchestration
3. ✅ Nginx for SSL and reverse proxy
4. ✅ PostgreSQL for data persistence
5. ✅ Redis for caching and rate limiting

**Deployment is:**
- 🚀 Fast (5 minutes from zero to running)
- 🔒 Secure (network isolation, SSL, secrets)
- 📦 Portable (runs anywhere Docker runs)
- 🔄 Updateable (rolling updates, zero downtime)
- 💰 Cost-effective ($50-100/month for small scale)

**Next Steps:**
1. Run `./enterprise/build.sh` to create images
2. Test deployment locally
3. Deploy to staging environment
4. Get feedback from beta users
5. Launch!
