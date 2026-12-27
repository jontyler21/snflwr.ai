# Enterprise Deployment Guide

Production deployment for schools, districts, and multi-user environments.

For family/home use, see the [root README](../README.md#5-minute-setup) instead.

---

## Prerequisites

- **Server:** Linux (Ubuntu 22.04+ or similar)
- **GPU:** NVIDIA with 22 GB+ VRAM and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). The certified tutor needs it, and the app keeps tutoring switched off for any other tutor.
- **RAM:** 24 GB+ (the two safety models stay in memory and use about 15 GB)
- **Disk:** 110 GB+ free (the models alone are about 35 GB, and the build needs room for copies)
- **Docker Engine and Docker Compose:** Compose v2.20+
- **Python 3.10+** with the `cryptography` package, for the setup wizard (`sudo apt install python3-cryptography`)
- **Domain name** with DNS pointing to your server (for HTTPS)
- **SMTP credentials** for email notifications (SendGrid, Mailgun, etc.)
- **An adult who hears about reports from home**, such as a school counselor. See [Name the Safety Contact](#name-the-safety-contact).

## Quick Start

Run every command from the root of the repository.

```bash
# 1. Generate secrets and write .env.production
python3 scripts/setup_production.py

# 2. Build the Docker images (downloads the AI models)
enterprise/build.sh

# 3. Get an HTTPS certificate, then put your domain in enterprise/nginx/nginx.conf
sudo enterprise/setup-letsencrypt.sh

# 4. Start the stack (leave out the gpu.yml line on a server without a GPU)
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.gpu.yml \
  up -d --wait

# 5. Create the first administrator straight away
docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py
```

Then open `https://your-domain.com`.

> **Create the administrator before you share the address.** Nobody can sign in
> until step 5 is done, and nobody can make the first account from a browser.

---

## Step-by-Step

### 1. Generate Secrets

The setup wizard generates all credentials and writes `.env.production`, readable only by you:

```bash
python3 scripts/setup_production.py
```

Choose the **school** setup. It asks for:
- Domain name and admin email
- Database. Keep PostgreSQL and the copy included in the stack, unless you run your own.
- SMTP provider (SendGrid, Mailgun, or custom). Students cannot use the tutor until email is on, because the safety contact is told by email. The mail server needs a certificate from a public authority that names the server in `SMTP_HOST`: nothing is sent through a server with a self-signed, expired or wrong certificate. The admin page says so while the mail server can't be used.
- The email address of the safety contact, described below
- Redis. Keep the copy included in the stack, unless you run your own. The app does not start in production without Redis.

All secrets are auto-generated with cryptographically secure randomness.

If you edit `.env.production` by hand, put single quotes around any value that contains `$`, `#` or spaces. Docker Compose changes such values otherwise.

#### Name the Safety Contact

When a child writes that a parent, grandparent or another adult at home is hurting them, or doesn't say who it was, the parent account is told nothing, because telling could put the child at risk. The person in `SAFETY_CONTACT_EMAIL` gets an email instead. It names the child and says what to do, and never repeats what the child wrote.

In the school version this person is also told whenever a student may be at risk of suicide.

- **For students from your class list, this person is the only one who is told of a risk of suicide.** Their accounts belong to the administrator, who gets their other alerts. The administrator can't see that chat, and gets an alert about it, without the student's words, only if the safety contact can't be reached. The app can't know whether an email was read.
- Name somebody who can act on it the same day, such as a school counselor, and ask them first. A mailbox that several counselors read is safer than one person's, because of holidays and sick days. Ask your mail administrator to let mail from `SMTP_FROM_EMAIL` past the spam filter.
- Where parents have their own accounts, they are alerted about a risk of suicide too.
- They must not have an account here, so an administrator can't be the contact. The app refuses to make an account with the contact's address. If an account already has it, no email goes out, and `ADMIN_EMAIL` is told.
- **They have to confirm the address.** When the server starts with a new address, it emails that person a code. The email is the same for every school and says nothing about a student. Ask them for the code, sign in at `/admin`, and type it on the Overview page. There you can also send it again. Students can't use the tutor until this is done. If you name somebody else later, that person gets a code of their own. Without the admin page, use the command below.
- **The school version needs it, and needs email.** Without `SAFETY_CONTACT_EMAIL` or `SMTP_ENABLED`, Docker Compose stops with `required variable ... is missing`. If `SMTP_ENABLED` is not `true`, or a mail setting is empty, `enterprise/build.sh` stops and says which. The API doesn't start then either, and gives the reason in its log. If the app is started another way without a safety contact, it runs, but answers students' schoolwork with "The tutor isn't open at your school yet". A child who reports harm still gets help lines.

```bash
# Prints nothing when the code is right.
echo "ABCD-2345" | docker exec -i -u snflwr snflwr-api python scripts/check_safety_contact.py --confirm || echo "Not confirmed"
```

**Upgrading a school that has not named anybody:** add these lines to `.env.production`, with your mail server's `SMTP_` settings, before you run the start command. Until you do, Compose changes nothing, and the version that is running keeps running.

```bash
SAFETY_CONTACT_EMAIL=counselor@your-school.org
SMTP_ENABLED=true
```

**Parents can't sign up by themselves.** The administrator makes their accounts on the admin page. If parents signed up at your school before this version, their accounts keep working. To allow sign-up again, set `PARENT_REGISTRATION_ENABLED=true`.

### 2. Build Docker Images

```bash
enterprise/build.sh
```

This builds:
- **snflwr-api** — FastAPI backend with safety pipeline
- **snflwr-ollama** — Ollama with the tutor, the safety classifier and the disclosure model baked in

It also pulls the nginx, Open WebUI, PostgreSQL, Redis and study vault images.

**Tutor.** You do not choose it. Only a model with a sealed tutoring run may tutor students, and the app refuses to serve any other. The script reads the certified registry (`core/serving_plan.py`), picks the tutor that fits your GPU, and writes `OLLAMA_DEFAULT_MODEL` and `CHAT_MODEL` to `.env.production`. Today that is `snflwr.ai-31b`, built on `gemma4:31b`. If no certified tutor fits, the script stops and says what is needed.

**Safety classifier** (IBM Granite Guardian, Apache 2.0). The script asks which one to use: `granite4.1-guardian:8b-q4_K_M` by default, or `granite3-guardian:2b` for servers with little RAM. It is **mandatory** for enterprise deployments and cannot be disabled. It runs on every message alongside the deterministic pattern-matching pipeline.

**Disclosure model.** `gemma4:e4b` reads messages for signs of abuse, grooming or self-harm that the word lists miss. The script builds it into the image and writes `DISCLOSURE_MODEL` to `.env.production`. The build fails if the model cannot be downloaded, because without it the app skips this check and only logs an error.

**Speed and graphics memory.** The tutor uses the GPU, and both safety models run on the CPU, so that all three stay loaded together. These settings in `.env.production` change that, for a server with more graphics memory:

| Setting | Default | What it does |
|---|---|---|
| `SAFETY_MODEL_NUM_GPU` | `0` | Layers of the safety classifier to put on the GPU |
| `OLLAMA_MAX_LOADED_MODELS` | `3` | Models that Ollama keeps loaded at once |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long an unused model stays loaded |
| `LLAMA_ARG_MMPROJ_OFFLOAD` | `false` | Puts the tutor's image reader on the GPU. On a 24 GB card this runs out of memory |

For non-interactive builds:

```bash
enterprise/build.sh --auto                # picks the safety classifier from server RAM
enterprise/build.sh --model gemma4:31b \
  --safety granite4.1-guardian:8b-q4_K_M  # builds the certified tutor on a machine without the GPU
```

`--model` with an uncertified base still gives a stack that starts, for example for a trial on a small machine. The app keeps tutoring switched off in it.

**Rebuilding with other models.** Ollama keeps its models in the `ollama-data` volume, which is filled from the image only once. After you rebuild `snflwr-ollama` with different models, replace the volume. It holds nothing but models:

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml rm -sf ollama
docker volume rm compose_ollama-data
```

Then start the stack again.

### 3. Configure SSL

nginx does not start without a certificate in `enterprise/nginx/ssl/`.

**Option A: Let's Encrypt (recommended).** Port 80 must be free and reachable from the internet. The script also sets up renewal.

```bash
sudo enterprise/setup-letsencrypt.sh
```

**Option B: Self-signed (testing only)**

```bash
enterprise/nginx/ssl/generate-self-signed.sh
```

Then edit `enterprise/nginx/nginx.conf` and replace `snflwr.example.com` with your domain.

nginx serves the student chat (Open WebUI) and the parent and admin dashboards
(`/dashboard`, `/admin`) on that one domain. `/admin` is the snflwr.ai admin
dashboard; reach Open WebUI's own admin panel from the user menu inside the chat.

**A whole school behind one address.** Schools usually share one public address, so
nginx's limits per address fit a school and not a person. Opening the chat page takes
173 requests. 165 of them fetch the page's own program files, which nginx keeps a copy
of and does not limit. The rest is limited like this, for each address:

| What | Limit | When it is reached |
|---|---|---|
| Requests to the student chat (`chat_limit`) | 100 a second, after the first 500 | They wait their turn. Above 10,000 waiting, nginx answers 429 |
| Open chats (`open_chats`) | 3000 | 429 |
| Other requests in progress (`in_progress`) | 1000 | 429 |
| Requests to the dashboards' API (`api_limit`) | 50 a second, after the first 1000 | 429 |
| Student and staff sign-ins (`signin_limit`) | 1000 at once, then one a second | 429 |

In a test with Open WebUI 0.11.3 on 4 processor cores, 300 students opened the page,
signed in and asked a question in the same moment. Nobody was refused. Half of them had
signed in after 21 seconds, and the last one after 41, because Open WebUI checks one
password after another. Raise the limits in `enterprise/nginx/nginx.conf` if more
students than that arrive together.

Guessing is limited separately. For staff and parents it is 5 attempts a minute per
account and 100 failed attempts in 15 minutes per address. Open WebUI allows a student
15 attempts in 3 minutes.

These address limits need snflwr-api to know the visitor's address. It believes only
nginx's fixed address, `172.20.255.10` by default. `SNFLWR_NETWORK_PREFIX` moves that
address and the network together. If you edit the compose file instead,
`ipv4_address` and `FORWARDED_ALLOW_IPS` must match, and the address must be inside
the network's `subnet`.

### 4. Start the Stack

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.gpu.yml \
  up -d --wait
```

Leave out the `docker-compose.gpu.yml` line on a server without a GPU.

> **Pass `--env-file .env.production` to every Compose command**, including `ps`,
> `logs` and `down`. Compose does not read that file by itself, and stops with
> "required variable ... is missing" without it.

This starts nginx, Open WebUI, Snflwr API, Ollama, PostgreSQL, Redis, Celery worker, Celery beat, and the study vault. `--wait` returns when all of them are healthy. If it says that `snflwr-api` is unhealthy or has exited, `docker logs snflwr-api` ends with the reason, such as a missing mail setting. To look again later:

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml ps -a
```

Every service reads `healthy`, except `snflwr-db-tls`, which reads `Exited (0)`. That one makes the database certificate and stops.

**Open WebUI's connection to the tutor.** You set nothing up in Open WebUI. Each time its container starts, `enterprise/open-webui-start.sh` connects it to the Snflwr API with `INTERNAL_API_KEY` and turns off every other model provider, so that chats cannot skip the safety checks. After you change that key, run the start command again.

**Notes editor.** The dashboards show each student's study notes. The study vault container also has an editor, SilverBullet, which stays closed until you add `VAULT_AUTH_USER=name:password` to `.env.production` and run the start command again. Use only letters, digits and dashes in both, because Docker Compose changes a value with `$`. It opens only on the server itself, at `http://localhost:3001`. Whoever has the sign-in can read and change the notes of every student.

**Network addresses.** The stack uses one /16 address range, `172.20.0.0/16` by default. If another Docker network or a route on the server already uses it, `enterprise/build.sh` picks a free range and writes its first two numbers to `SNFLWR_NETWORK_PREFIX` in `.env.production`. If you install from image files and skip that script, set it yourself when the start command reports "Pool overlaps with other one on this address space".

**Database encryption in transit.** PostgreSQL uses a self-signed certificate that `snflwr-db-tls` makes on first start and renews before it expires. The API, the Celery services and Open WebUI refuse an unencrypted connection to it (`POSTGRES_SSLMODE=require`). To use your own PostgreSQL server, turn on TLS there.

### 5. Create the Administrator

```bash
docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py
```

Do this as soon as the stack is up. It makes you the administrator of the chat page and of the admin page (`/admin`), with one email and password. The script runs inside the API container, because the database is not reachable from the server itself.

You cannot add students until this is done. If you ran an older version of this step, run it again with the same email and password: it adds the missing chat page account and keeps your students. If a roster was imported with version 1.1.0 or older, first check [whether a student became an administrator](../docs/guides/ADMIN_BOOTSTRAP.md#if-a-student-became-an-administrator).

### 6. Validate

```bash
docker exec -u snflwr snflwr-api python scripts/validate_env.py --env production
```

It passes with one warning about `API_HOST=0.0.0.0`. That is expected: the address is inside the Docker network, and only nginx is published.

### 7. Add the Students

Sign in to `/admin`, open **Students** and choose **Bulk Import**. Paste one line per student:

```
name,email,age,grade_level
Alex Chen,alex@school.edu,12,7th
```

Every student gets a chat password of their own, made of three everyday words. The list appears once, when the import is done:

- **Print Slips** prints one slip per student, to cut apart and hand out. Nobody needs to see a classmate's password.
- **Download List** saves a file with all passwords. Keep it where students can't open it, and delete it when the slips are handed out.

snflwr.ai does not store the passwords, so the list can't be opened again. If a slip or the list is lost, make new passwords.

**New Passwords** on the same page gives new passwords to the students you select, to a grade, or to everybody. The old passwords stop working and the students are signed out on every device.

> **If you imported a roster before this version,** all its students have the same first password, and each of them can sign in as a classmate and read their chats. Use **New Passwords** for **All students** once, and hand out the new slips.

---

## Optional Add-ons

### Redis High Availability (Sentinel)

For automatic failover with 3 Sentinel nodes:

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.redis-sentinel.yml \
  up -d
```

### Centralized Logging (ELK Stack)

Elasticsearch + Logstash + Kibana for log aggregation:

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.elk.yml \
  up -d
```

### Multi-GPU Ollama Cluster

Load-balanced Ollama across multiple GPUs:

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/docker-compose.ollama-cluster.yml \
  up -d
```

### Monitoring (Prometheus + Grafana)

Monitoring configs are in `enterprise/monitoring/`:

| File | Purpose |
|------|---------|
| `prometheus.yml` | Scrape config for API, Redis, PostgreSQL, nginx |
| `alertmanager.yml` | Alert routing (configure your notification channels) |
| `alerts.yml` | 25 alert rules (system, app, safety, performance) |
| `grafana-dashboard.json` | Pre-built dashboard (import into Grafana) |

### Kubernetes

For a cluster of several servers, follow [enterprise/k8s/README.md](k8s/README.md). It keeps the service up when one server fails, and needs more hardware and more upkeep than the single-server stack above.

---

## Scaling

- **Children at once:** one graphics card answers one child at a time. With 4 messages at the same moment, some children were told to try again. See the [Scaling Guide](../docs/deployment/SCALING_GUIDE.md#how-many-children-at-once) before you buy hardware. More API servers don't change this.
- **Horizontal API scaling:** Adjust `replicas` in compose or use the Kubernetes HPA
- **More API processes:** Set `API_WORKERS` in `.env.production` (4 by default). Each one opens up to 8 database connections, and the stack's PostgreSQL has room for 16 processes.
- **Database:** PostgreSQL with connection pooling (PgBouncer recommended for 100+ users)
- **AI inference:** the Ollama cluster compose is for several cards. It hasn't been tested on real ones

See [docs/deployment/SCALING_GUIDE.md](../docs/deployment/SCALING_GUIDE.md) for details.

## Going Back to an Older Release

The snflwr.ai database needs nothing, unless the release notes say so. If the older release has an older Open WebUI (`image:` of `open-webui` in `docker/compose/docker-compose.yml`), change the chat database back first. Run this from the release that is in use, **before** you check out the older one, with the older Open WebUI version at the end:

```bash
scripts/chat_page_back.sh compose v0.11.3
```

It stops the chat page and changes its database so that the older version can read it. All chats stay, also those written since the update. Then check out the older release, run `enterprise/build.sh`, and use the start command from step 4. Without this step the older chat page doesn't start. If that happens, check out the newer release again and run the command.

## Backups

The Compose `celery-worker` backs up both databases, the Study Vault's notes and
uploaded files every day. See
[docs/guides/DR_RUNBOOK.md](../docs/guides/DR_RUNBOOK.md) for running one by hand,
restoring, the off-host copy, and saving `MASTER_KEY_PASSPHRASE`, which unlocks the
encryption key inside each backup.

## Further Reading

| Topic | Guide |
|-------|-------|
| Full production checklist | [PRODUCTION_DEPLOYMENT_CHECKLIST.md](../docs/deployment/PRODUCTION_DEPLOYMENT_CHECKLIST.md) |
| PostgreSQL setup | [POSTGRESQL_DEPLOYMENT.md](../docs/deployment/POSTGRESQL_DEPLOYMENT.md) |
| HTTPS/SSL | [HTTPS_DEPLOYMENT_GUIDE.md](../docs/deployment/HTTPS_DEPLOYMENT_GUIDE.md) |
| Monitoring & alerts | [MONITORING_GUIDE.md](../docs/deployment/MONITORING_GUIDE.md) |
| Performance tuning | [PERFORMANCE_OPTIMIZATION.md](../docs/deployment/PERFORMANCE_OPTIMIZATION.md) |
| Incident response | [INCIDENT_RESPONSE_RUNBOOK.md](../docs/deployment/INCIDENT_RESPONSE_RUNBOOK.md) |
| Credentials management | [PRODUCTION_CREDENTIALS_CHECKLIST.md](../docs/deployment/PRODUCTION_CREDENTIALS_CHECKLIST.md) |
