---
---

# Horizontal Scaling Guide
**snflwr.ai - Production Scaling Strategies**

**Last Updated:** 2025-12-25
**Version:** 1.0

---

## Table of Contents

1. [Overview](#overview)
2. [How Many Children at Once](#how-many-children-at-once)
3. [Component Scaling](#component-scaling)
4. [Load Testing](#load-testing)
5. [Monitoring for Scale](#monitoring-for-scale)
6. [Cost Optimization](#cost-optimization)
7. [Troubleshooting](#troubleshooting)

---

## Overview

snflwr.ai is designed to scale horizontally across multiple dimensions:
- **API servers** (stateless, easy to scale)
- **Celery workers** (background task processing)
- **Ollama instances** (AI inference)
- **Database** (read replicas, connection pooling)
- **Redis** (caching and session storage)

### Scaling Architecture

```
                    Internet
                       │
                       ▼
                Load Balancer
                       │
        ┌──────────────┼──────────────┐
        │              │              │
        ▼              ▼              ▼
    API Server 1   API Server 2   API Server 3
        │              │              │
        └──────────────┼──────────────┘
                       │
        ┌──────────────┼──────────────┐
        │              │              │
        ▼              ▼              ▼
   PostgreSQL     Redis Cluster   Ollama Cluster
   (Primary +     (3-6 nodes)     (3-10 instances)
    Replicas)
```

---

## How Many Children at Once

**The graphics card sets the limit.** With Ollama, one card answers one child at a time. More API servers, a bigger database or a faster processor don't change that.

Measured with the full tutor on one 24 GB card (RTX 3090 Ti, 2026-12-25). All messages were sent at the same moment. "Busy" is a short reply that asks the child to try again in a moment.

| Messages at the same moment | Typical wait | Longest wait | Schoolwork answered with "busy" |
|---|---|---|---|
| 1 | about 10 to 20 s | 34 s | none |
| 4 | 29 s | 40 s | 4 of 9 |
| 8 | 38 s | 71 s | 15 of 21 |

These are small tests of three rounds each, with the check for homework answers given away switched on, as in a new install. With it off, 2 of 9 and 13 of 21 were answered with "busy".

**For planning:** one card gives about 6 answers a minute, and fewer when the children do homework, because that check uses the card too. In a class of 30 in which each child asks once every three minutes, the card would have to give 10 answers a minute. One card can't do that. A home with a few children is fine, and so is a small group that takes turns.

**With 8 messages at the same moment,** the check for a child reporting harm also comes close to its time limit, because its model answers one message at a time, on the processor. A message that wasn't checked in time is checked again, so an adult may hear later. Don't plan for more than that on one server.

More children need more cards. Nobody has tested snflwr.ai with more than one card, or in a school with many students at once. Measure your own server with `tests/load/gpu_load_test.py` before a class uses it.

---

## Component Scaling

### 1. API Servers (Stateless)

**Why Scale:**
- Handle more concurrent requests
- Reduce response time under load
- Provide redundancy

**How to Scale:**

**Docker Compose:**
```bash
# Scale to 5 instances
docker-compose up -d --scale snflwr-api=5
```

**Kubernetes:**
```bash
# The HPA in enterprise/k8s/api-deployment.yaml sets the number of pods (3 to 6).
# Change its limits there. Before raising them, check max_connections in
# postgres-cnpg.yaml, which has to fit all pods.
kubectl get hpa snflwr-api-hpa -n snflwr-ai
```

**When to Scale:**
- CPU usage > 70% sustained
- Response time > 500ms (p95)
- Queue depth > 100 requests

**Metrics to Monitor:**
- `api_request_duration_seconds` (Prometheus)
- `api_requests_total` (Prometheus)
- CPU and memory usage

---

### 2. Celery Workers (Background Tasks)

**Why Scale:**
- Process more background tasks (emails, AI generation, data export)
- Reduce task queue backlog
- Handle spikes in alert volume

**How to Scale:**

**Docker Compose:**
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --scale celery-worker=10
```

**Kubernetes:**
Set `replicas` in `enterprise/k8s/celery-deployment.yaml` and run
`scripts/k8s_deploy.sh`. Each worker pod can open up to 50 database connections, so
check `max_connections` in `postgres-cnpg.yaml` too.

**When to Scale:**
- Task queue depth > 1000
- Task wait time > 30 seconds
- Email delivery delays

**Metrics to Monitor:**
- Celery queue depth (Redis)
- Task processing time
- Worker CPU/memory usage

---

### 3. Ollama Instances (AI Inference)

**Why Scale:**
- Reduce AI response time
- Handle more concurrent inference requests
- Support multiple models simultaneously

**How to Scale:**

**Docker Compose:**
```bash
# Run Ollama cluster
docker-compose -f docker/compose/docker-compose.ollama-cluster.yml up -d
```

**Kubernetes:**
The manifests run one Ollama pod on one GPU. Do not raise its `replicas`: the model
volume attaches to one pod only. More GPUs need a StatefulSet with one volume per
pod, and a matching `INFERENCE_MAX_CONCURRENT`.

**GPU Considerations:**
- Each Ollama instance requires 1 GPU
- Use GPU node pools in Kubernetes
- Consider GPU sharing (MIG on A100)

**When to Scale:**
- AI inference time > 5 seconds (p95)
- GPU utilization > 80%
- Request queue depth > 50

**Metrics to Monitor:**
- `ollama_generate_time` (custom metric)
- GPU utilization (nvidia-smi)
- Request queue depth

---

### 4. PostgreSQL Database

**Scaling Strategies:**

**Vertical Scaling (Single Instance):**
```bash
# Increase instance size
# AWS RDS: Modify instance class (db.m5.large → db.m5.xlarge)
# GCP Cloud SQL: Increase CPU/RAM
```

**Read Replicas (Horizontal Read Scaling):**
```bash
# Create read replica
# Route read-only queries to replica

# Application code:
# Use connection pooling with read/write splitting
```

**Connection Pooling:**
```python
from storage.connection_pool import PostgreSQLConnectionPool

# Increase pool size
pool = PostgreSQLConnectionPool(
    min_connections=10,
    max_connections=50
)
```

**When to Scale:**
- CPU usage > 70%
- Read query latency > 100ms
- Active connections > 80% of max
- Disk I/O saturated

**Metrics to Monitor:**
- `pg_stat_database` (connections, queries)
- `pg_stat_activity` (active queries)
- Disk I/O, CPU, memory

---

### 5. Redis (Caching & Sessions)

**Scaling Strategies:**

**Single Instance (Small Scale):**
```bash
docker run -d redis:7-alpine
```

**Redis Cluster (High Availability):**
```bash
# 6-node cluster (3 masters, 3 replicas)
docker-compose -f docker/compose/docker-compose.redis-cluster.yml up -d
```

**Kubernetes:**
```yaml
# Use Redis Operator or Bitnami Helm Chart
helm install redis bitnami/redis-cluster \
  --set cluster.nodes=6 \
  --namespace snflwr-ai
```

**When to Scale:**
- Memory usage > 80%
- Cache hit rate < 80%
- Eviction rate increasing

**Metrics to Monitor:**
- `redis_memory_used_bytes`
- `redis_keyspace_hits_total`
- `redis_keyspace_misses_total`

---

## Load Testing

### Tools

**1. Apache Bench (ab):**
```bash
# Test API endpoint
ab -n 10000 -c 100 -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/api/profiles/list
```

**2. Locust (Python-based):**
```python
# locustfile.py
from locust import HttpUser, task, between

class SnflwrUser(HttpUser):
    wait_time = between(1, 3)

    @task
    def list_profiles(self):
        self.client.get("/api/profiles/list", headers={
            "Authorization": f"Bearer {self.token}"
        })

    def on_start(self):
        # Login and get token
        response = self.client.post("/api/auth/login", json={
            "email": "test@example.com",
            "password": "password"
        })
        self.token = response.json()['access_token']

# Run:
locust -f locustfile.py --host=http://localhost:8000
```

**3. k6 (JavaScript-based):**
```javascript
// load-test.js
import http from 'k6/http';
import { check, sleep } from 'k6';

export let options = {
  stages: [
    { duration: '2m', target: 100 },  // Ramp up to 100 users
    { duration: '5m', target: 100 },  // Stay at 100
    { duration: '2m', target: 0 },    // Ramp down
  ],
};

export default function () {
  const response = http.get('http://localhost:8000/api/profiles/list');
  check(response, {
    'status is 200': (r) => r.status === 200,
    'response time < 500ms': (r) => r.timings.duration < 500,
  });
  sleep(1);
}

// Run: k6 run load-test.js
```

### Load Test Scenarios

**1. Baseline (Current Capacity):**
- 100 concurrent users
- 10-minute test
- Measure: p50, p95, p99 response times

**2. Peak Load (2x Baseline):**
- 200 concurrent users
- Identify bottlenecks
- Measure: error rate, response times

**3. Stress Test (Until Failure):**
- Gradually increase load
- Find breaking point
- Identify weakest component

**4. Spike Test:**
- Sudden traffic spike (0 → 500 users in 1 minute)
- Test auto-scaling response
- Measure: recovery time

---

## Monitoring for Scale

### Prometheus Queries

**API Throughput:**
```promql
# Requests per second
rate(api_requests_total[5m])

# 95th percentile response time
histogram_quantile(0.95, rate(api_request_duration_seconds_bucket[5m]))

# Error rate
rate(api_requests_total{status=~"5.."}[5m]) / rate(api_requests_total[5m])
```

**Database:**
```promql
# Active connections
pg_stat_database_numbackends{datname="snflwr_db"}

# Query duration (p95)
histogram_quantile(0.95, rate(pg_stat_statements_mean_time_bucket[5m]))
```

**Celery:**
```promql
# Queue depth
celery_queue_length{queue="default"}

# Task processing rate
rate(celery_tasks_total{state="SUCCESS"}[5m])
```

### Grafana Dashboards

**Import Pre-built Dashboards:**
- API Performance Dashboard
- Database Metrics Dashboard
- Celery Worker Dashboard
- Ollama Inference Dashboard

(See `docs/MONITORING_GUIDE.md` for dashboard JSON)

---

## Cost Optimization

### 1. Right-Sizing

**Monitor Resource Usage:**
```bash
# CPU and memory usage
kubectl top pods -n snflwr-ai

# Adjust resource requests/limits
kubectl edit deployment snflwr-api -n snflwr-ai
```

**Example:**
```yaml
resources:
  requests:
    memory: "512Mi"  # Start lower
    cpu: "500m"
  limits:
    memory: "1Gi"    # Reduce if unused
    cpu: "1000m"
```

### 2. Auto-Scaling

**Scale Down During Low Traffic:**
```yaml
# HPA min replicas
minReplicas: 2  # Reduce from 3 to 2 during off-hours

# Use cron-based scaling (Kubernetes CronJob)
```

### 3. Spot Instances

**Use Spot/Preemptible VMs (50-90% cost savings):**
```bash
# AWS EKS with Spot instances
eksctl create nodegroup \
  --cluster snflwr-prod \
  --spot \
  --instance-types=m5.xlarge,m5a.xlarge
```

### 4. Database Optimization

**Use Connection Pooling:**
- Reduces database connections
- Improves performance
- Allows smaller database instance

**Read Replicas:**
- Route read-only queries to replicas
- Primary handles writes only

### 5. Caching

**Aggressive Caching (Redis):**
- Profile data (5-minute TTL)
- Safety incidents (1-minute TTL)
- API responses (30-second TTL)

**Expected Savings:** 30-50% reduction in database load

---

## Troubleshooting

### Issue: API Servers Not Scaling

**Symptoms:**
- HPA shows `<unknown>` for metrics
- Replicas not increasing under load

**Solutions:**
```bash
# Check metrics-server is installed
kubectl get deployment metrics-server -n kube-system

# Install if missing
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml

# Verify metrics
kubectl top pods -n snflwr-ai
```

### Issue: Database Connection Pool Exhausted

**Symptoms:**
- `psycopg2.OperationalError: could not connect to server`
- High connection count

**Solutions:**
```python
# Increase pool size
PostgreSQLConnectionPool(max_connections=50)

# Or increase PostgreSQL max_connections
# postgresql.conf: max_connections = 200
```

### Issue: Ollama High Latency

**Symptoms:**
- AI response time > 10 seconds
- GPU utilization low

**Solutions:**
```bash
# Scale Ollama instances
kubectl scale deployment ollama --replicas=10 -n snflwr-ai

# Check GPU availability
kubectl describe node | grep nvidia.com/gpu

# Preload models (reduce cold start)
docker exec ollama-1 ollama pull gemma4:e4b
```

### Issue: Redis Out of Memory

**Symptoms:**
- `OOM command not allowed when used memory > 'maxmemory'`

**Solutions:**
```bash
# Increase memory limit
docker run -d redis:7-alpine --maxmemory 2gb

# Enable eviction policy
redis-cli config set maxmemory-policy allkeys-lru

# Or scale to Redis cluster
```

---

## Production Checklist

### Before Scaling

- [ ] Load test current infrastructure
- [ ] Identify bottlenecks (CPU, memory, disk, network)
- [ ] Set up monitoring and alerting
- [ ] Document current performance metrics
- [ ] Plan scaling strategy (vertical vs horizontal)

### During Scaling

- [ ] Monitor metrics in real-time
- [ ] Test incrementally (don't jump from 1 → 10 instances)
- [ ] Verify load balancer distribution
- [ ] Check database connection pooling
- [ ] Test failover scenarios

### After Scaling

- [ ] Verify all components healthy
- [ ] Review costs vs performance
- [ ] Update runbooks with new architecture
- [ ] Document scaling decisions
- [ ] Set up alerts for new thresholds

---

## Additional Resources

- [Kubernetes HPA Documentation](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)
- [PostgreSQL High Availability](https://www.postgresql.org/docs/current/high-availability.html)
- [Redis Clustering](https://redis.io/topics/cluster-tutorial)
- [Load Testing Best Practices](https://k6.io/docs/test-types/)

---

**Document Version:** 1.0
**Last Updated:** 2025-12-25
**Next Review:** 2026-03-25 (quarterly)
