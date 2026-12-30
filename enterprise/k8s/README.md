# snflwr.ai on Kubernetes

This guide takes you from an empty cluster to a running school installation, and
covers updates, backups and restores. For a single server, use Docker Compose
instead: see [enterprise/README.md](../README.md).

Run every command from the root of the repository.

## What you need

- **A Kubernetes cluster, version 1.31 to 1.36**, with:
  - three nodes, so that the loss of one does not stop the service. Together they
    need about 8 CPUs and 16 GB of memory besides the GPU node;
  - one node with an NVIDIA GPU of at least 24 GB, and with 8 CPUs and 32 GB of
    memory left for the models. The
    [NVIDIA device plugin](https://github.com/NVIDIA/k8s-device-plugin) or GPU
    operator has to be installed;
  - a network plugin that enforces NetworkPolicy, such as Calico or Cilium.
    **Child safety depends on this**, and step 6 tests it;
  - a default StorageClass, and a way to give a Service a public address (every
    managed cloud has both);
  - metrics-server, for automatic scaling.
- **Two host names**, one for the API and one for the student chat.
- **An SMTP account.** Parents' safety alerts and consent requests go out by email.
- `kubectl`, `helm`, `docker` and Python 3.10 or newer on your machine, and a
  container registry that the cluster can pull from.

## Install

### 1. Install the cluster services

These run once per cluster, next to the app. The versions are the tested ones.

```bash
# Database operator
kubectl apply --server-side -f \
  https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/release-1.30/releases/cnpg-1.30.3.yaml
kubectl -n cnpg-system rollout status deployment/cnpg-controller-manager

# Ingress controller. It has to be in the namespace "traefik": the network rules
# let traffic in from there.
helm upgrade --install traefik traefik --repo https://traefik.github.io/charts \
  --version 43.3.1 --namespace traefik --create-namespace \
  --values enterprise/k8s/platform/traefik-values.yaml --wait

# Certificates
kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.22.0/cert-manager.yaml
kubectl -n cert-manager rollout status deployment/cert-manager-webhook
kubectl apply -f enterprise/k8s/platform/cluster-issuer.yaml
```

Point both host names at the address of the ingress controller:

```bash
kubectl -n traefik get service traefik
```

### 2. Build the image

```bash
docker build -f docker/Dockerfile -t REGISTRY/snflwr.ai-api:1.6.1 .
docker push REGISTRY/snflwr.ai-api:1.6.1
```

Put the registry and the version in `enterprise/k8s/image/kustomization.yaml`. If
the registry is private, give the cluster access to it:

```bash
kubectl apply -f enterprise/k8s/namespace.yaml
kubectl -n snflwr-ai create secret docker-registry registry \
  --docker-server=REGISTRY --docker-username=USER --docker-password=TOKEN
kubectl -n snflwr-ai patch serviceaccount default \
  -p '{"imagePullSecrets":[{"name":"registry"}]}'
```

### 3. Edit the settings

Change every line marked `EDIT` in:

- `enterprise/k8s/configmap.yaml`: addresses, privacy policy, mail server, GPU size, and
  `SAFETY_CONTACT_EMAIL`, [the adult who hears about reports from home](../README.md#name-the-safety-contact).
  The deploy script changes nothing until that adult is named and `SMTP_ENABLED` is `"true"`.
- `enterprise/k8s/ingress.yaml`: the two host names, each in two places

### 4. Create the secrets

```bash
kubectl apply -f enterprise/k8s/namespace.yaml
python3 scripts/k8s_create_secrets.py \
  --admin-email YOU@SCHOOL.ORG --smtp-username USER --smtp-from TUTOR@SCHOOL.ORG
```

It asks for the SMTP password and generates everything else. It never replaces a
secret that exists, so it is safe to run again.

**Save the master key outside the cluster now.** It encrypts the children's data,
and no backup contains it. If it is lost, so is the data:

```bash
kubectl -n snflwr-ai get secret snflwr-master-key \
  -o jsonpath='{.data.master-key}' | base64 -d
```

Moving an existing installation here? Pass its key with `--master-key-file`.
Otherwise the restored data cannot be read.

To use a secret manager instead, create the Secrets that
`enterprise/k8s/secrets.yaml.example` describes.

### 5. Deploy

```bash
scripts/k8s_deploy.sh
```

It checks the steps above, starts everything in order and downloads the models
(about 32 GB, the first time only). It stops at the first problem and says what to
do. You can run it again at any time.

### 6. Check it works

```bash
# Every pod is Running or Completed, and both certificates are ready.
kubectl -n snflwr-ai get pods,certificate

# CHILD SAFETY: the student chat must not reach the models directly. This has to
# print "blocked". "REACHABLE" means that the network plugin ignores NetworkPolicy:
# do not let students in until that is fixed.
kubectl -n snflwr-ai exec deploy/open-webui -- python -c "
import socket
try:
    socket.create_connection(('ollama-service', 11434), 5); print('REACHABLE')
except OSError: print('blocked')"

# A backup works.
kubectl -n snflwr-ai create job --from=cronjob/snflwr-db-backup backup-test
kubectl -n snflwr-ai wait --for=condition=complete job/backup-test --timeout=300s
kubectl -n snflwr-ai delete job backup-test
```

Then type the code that the safety contact got by email on the Overview page of `/admin`.
[The tutor stays closed to students](../README.md#name-the-safety-contact) until you do.

Then sign in to the student chat with the email address from step 4 and this
password:

```bash
kubectl -n snflwr-ai get secret open-webui-admin -o jsonpath='{.data.password}' | base64 -d
```

Open the API host in a browser to reach the administrator dashboard, and sign in
with the same account. Create a family with a test child, sign in to the chat as
that child, and check that the tutor answers a homework question and turns down an
unsafe one.

## Run it

### Update

1. Build and push the new version, and set it in `image/kustomization.yaml`.
2. Run `scripts/k8s_deploy.sh`.

Pods are replaced one after another, and running answers are finished first. Make a
backup before an update.

To go back, set the previous version and run the script again. If that version has an
older Open WebUI (`image:` in `open-webui-deployment.yaml`), first run this from the
version in use, with the older Open WebUI version at the end:

```bash
scripts/chat_page_back.sh k8s v0.11.3
```

It stops the student chat and changes its database so that the older version can read
it. All chats stay. Without it the older student chat doesn't start.

### Look at logs

```bash
kubectl -n snflwr-ai logs -l app=snflwr-api --tail=100 --prefix
kubectl -n snflwr-ai logs -l app=celery-worker --tail=100 --prefix
```

These are lost with the pod. For anything longer, collect them with the log service
of your cloud. They can contain personal data, so treat them like the database.

### Change a setting

Edit `configmap.yaml` and run the script, which restarts what reads it. To change a
secret, edit it with `kubectl -n snflwr-ai edit secret NAME` and restart:

```bash
kubectl -n snflwr-ai rollout restart deployment/snflwr-api deployment/celery-worker deployment/celery-beat
```

- After `INTERNAL_API_KEY`, also run `scripts/owui_k8s_seed_and_restart.sh`.
- After `REDIS_PASSWORD`, restart `deployment/redis` first.
- After the password in `chat-sessions`, restart `deployment/chat-sessions` and
  then `deployment/open-webui` instead.
- `WEBUI_ADMIN_PASSWORD` only counts on the first start. Change that password in
  the chat itself.
- **Never change the master key.** There is no way yet to encrypt the stored data
  again with a new one.

### Add capacity

The GPU sets how many children can be tutored at once: one answer at a time, and
the others wait. More API pods do not change that. More GPUs need more than one
Ollama pod, which these files do not cover, because each needs its own copy of the
models.

### Update the cluster services

Keep the database operator on a supported version, with the newest patch. Version
1.30 is supported until March 2027. Change it in this guide and in
`.github/workflows/postgres-cnpg-ci.yml` together, so that the failover test runs
what you run.

## Back up and restore

Both databases are dumped every night at 03:00 UTC to the volume `snflwr-backups`.
A failed backup is reported to the administrator's address. The student chat's file is
encrypted with the master key, because the conversations in it are readable.

That volume is lost with the cluster. Before real children use the system, turn on
copies to another place: see
[DR_RUNBOOK.md](../../docs/guides/DR_RUNBOOK.md). For recovery to any point in time,
see "OFF-CLUSTER WAL ARCHIVING" in `postgres-cnpg.yaml`.

To restore, list what there is and name both files of one night. The script stops
the app, restores, and starts it again:

```bash
scripts/k8s_restore.sh list
scripts/k8s_restore.sh restore SNFLWR_FILE OPEN_WEBUI_FILE
```

**Files uploaded to the student chat are not in these backups.** Students cannot upload,
so this concerns only documents an administrator added. They are on the volume
`open-webui-data`, which only one node can use at a time. A nightly job that needed it
could not run while the chat is down or starting elsewhere, and then the databases
would not be saved either. If you upload documents, save them yourself after each
change, or schedule snapshots of that volume if your storage supports them:

```bash
# Save. The archive is not encrypted, so keep it where only you can read it.
kubectl -n snflwr-ai exec deploy/open-webui -c open-webui -- \
  tar -C /app/backend/data -czf - uploads > uploads.tar.gz
# Put back, then rebuild the search index under Admin Settings > Documents.
kubectl -n snflwr-ai exec -i deploy/open-webui -c open-webui -- \
  tar -C /app/backend/data --no-same-owner -xzf - < uploads.tar.gz
```

Try a restore once before launch. A backup that was never restored is only a hope.

Moving to a newer PostgreSQL image that is based on another Debian release needs
`REINDEX DATABASE` and `ALTER DATABASE ... REFRESH COLLATION VERSION` afterwards,
because text can sort differently.

## Redis failover

`redis-deployment.yaml` runs one Redis. If its node fails, sign-ins and background
jobs stop until the pod is back, usually within minutes, and nothing that was saved
is lost. To fail over automatically instead:

1. In `kustomization.yaml`, replace `redis-deployment.yaml` with
   `redis-sentinel.yaml`.
2. In `configmap.yaml`, turn on the three `REDIS_SENTINEL_` lines.
3. Run `scripts/k8s_deploy.sh`, then delete the old Redis:
   `kubectl -n snflwr-ai delete deployment/redis service/redis-service`.
   Everyone has to sign in again.

## What is where

| File | What it holds |
|---|---|
| `kustomization.yaml` | The list of files below that are applied |
| `image/kustomization.yaml` | Which version of the app runs |
| `configmap.yaml` | Settings |
| `secrets.yaml.example` | What each Secret contains |
| `api-deployment.yaml` | The API, its scaling and its disruption budget |
| `celery-deployment.yaml` | Background workers and the scheduler |
| `open-webui-*.yaml` | The student chat, its database and its volume |
| `postgres-cnpg.yaml` | PostgreSQL: one primary and two standbys |
| `redis-deployment.yaml`, `redis-sentinel.yaml` | Redis, without and with failover |
| `chat-sessions.yaml` | Remembers ended sign-ins of the student chat, so that a new password signs every device out |
| `ollama-deployment.yaml` | The model server on the GPU |
| `network-policies.yaml` | Who may talk to whom, including the child-safety rule |
| `ingress.yaml` | The two public addresses |
| `backup-cronjob.yaml` | The nightly backup |
| `jobs/` | One-off jobs: installing models, connecting the chat to the API |
| `platform/` | Settings for the ingress controller and certificates |

## When something is wrong

`scripts/k8s_deploy.sh` checks the usual causes, so run it first. After that:

```bash
kubectl -n snflwr-ai get pods
kubectl -n snflwr-ai describe pod POD      # why it does not start
kubectl -n snflwr-ai logs POD --previous   # why it stopped
```

| What you see | Cause |
|---|---|
| Pod is `CreateContainerConfigError` | A Secret is missing: run `scripts/k8s_create_secrets.py` |
| API log says a value is a placeholder | A Secret still holds a `CHANGE-THIS` value |
| Ollama is `Pending` | No node offers `nvidia.com/gpu`, or another pod has it |
| `install-models` fails with "Cannot install the models" | The GPU is too small, or the tutor is not a certified one. The message says which |
| The student chat shows an error to everyone | `chat-sessions` or the database is down: the chat lets nobody in while it cannot tell whether a sign-in was ended |
| No model in the student chat | Run `scripts/owui_k8s_seed_and_restart.sh` |
| Certificate stays not ready | The host name does not point at Traefik yet: `kubectl -n snflwr-ai describe challenge` |
| Every visitor has the same address in the logs | `externalTrafficPolicy` or `FORWARDED_ALLOW_IPS` does not fit your load balancer |
| Students behind one address see "Too Many Requests" | More of them arrive together than the limit fits. Raise `average` and `burst` in `ingress.yaml`; the comment there has the number of requests a student makes |

## Remove it

[Removing snflwr.ai](../../docs/guides/REMOVING.md#kubernetes) has the steps. Deleting the
namespace deletes all data in it, including the backups on the cluster, but not a disk that
your cluster is set to retain, nor anything outside the cluster.
