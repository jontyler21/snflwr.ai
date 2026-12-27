---
---

# Keys and Passwords

Which secrets snflwr.ai has, what happens if one is lost, and how to change one. The installers make
all of them, each different for every install. You never have to invent one.

---

## Where They Are

| Install | File |
|---|---|
| One computer (`start_snflwr`) | `.env` |
| Home server (`deploy.sh`) | `.env.home` |
| School | `.env.production` |
| Kubernetes | Kubernetes Secrets, made by `scripts/k8s_create_secrets.py` ([README](../../enterprise/k8s/README.md)) |

The installers let only your own user read the file, and git ignores it. Keep it that way:

```bash
chmod 600 .env.production
```

**Copy the file to a safe place away from the computer**, such as a password manager. Do it after the
installation and after every change. Never keep it together with a backup: whoever has both can read
everything.

A school that already runs a secrets manager can keep the values there and write the file, or the
Kubernetes secret, from it. snflwr.ai itself reads environment variables only.

---

## What Each One Is For

| Name | What it does | If it is lost |
|---|---|---|
| `MASTER_KEY_PASSPHRASE` | Locks the key to names, emails and messages, on disk and in backups | **Backups can't be read on another computer, by anyone** |
| `DB_ENCRYPTION_KEY` | Encrypts the database file of a home install | **The data is gone** |
| `WEBUI_SECRET_KEY` | Signs people in to the chat page | Make a new one. Everybody signs in to the chat page again |
| `JWT_SECRET_KEY` | Signs values that the server's processes share | Make a new one |
| `INTERNAL_API_KEY` | Lets the chat page talk to the tutor | Make a new one, [see below](#internal_api_key) |
| `POSTGRES_PASSWORD`, `OWUI_DB_PASSWORD` | The two databases of the school version | [See below](#the-databases-passwords) |
| `REDIS_PASSWORD` | The school version's Redis | Make a new one |
| `SMTP_PASSWORD` | Sends emails | Make a new one at the mail provider |
| `PROMETHEUS_METRICS_TOKEN`, `GRAFANA_PASSWORD` | [Monitoring](../deployment/MONITORING_GUIDE.md) | Make new ones |

`ENCRYPTION_KEY` and `SESSION_SECRET` are in files from the setup wizard, but this version doesn't use
them.

The key itself to names, emails and messages is a file in the data folder, `.encryption_key`. Every
backup contains it, locked with the passphrase.

---

## Changing a Secret

Change one when it got out, or when somebody who knew it leaves. Make a new value like this:

```bash
openssl rand -hex 32
```

Then write it into the file and let snflwr.ai read it:

| Install | Command |
|---|---|
| One computer | Press Ctrl+C in its window and start it again |
| Home server | `./deploy.sh` |
| School | `docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d` |

On Kubernetes, edit the secret and restart what reads it, as its
[README](../../enterprise/k8s/README.md) describes. The rest of this page is about the other installs.

`docker restart` is not enough: a container keeps the old values until it is made new, which the
commands above do.

That is all for `JWT_SECRET_KEY`, `WEBUI_SECRET_KEY`, `REDIS_PASSWORD`, `SMTP_PASSWORD` and
`PROMETHEUS_METRICS_TOKEN`. These need more:

### INTERNAL_API_KEY

The tutor accepts the old and the new key for a while, so nobody is interrupted:

```bash
python3 scripts/rotate_internal_key.py --env-file .env.production
```

Run the command for your install from the table above. Send a question in the chat. If it is answered,
delete the line `INTERNAL_API_KEY_PREVIOUS` from the file and run the command again. **Until then the
old key still works**, so do this at once if somebody else has it.

### The databases' passwords

A new value in the file doesn't change the password in the database. Change it there first. The command
asks for the new password twice:

```bash
docker exec -it snflwr-db psql -U snflwr -d snflwr_db -c '\password snflwr'
```

Then write it into `POSTGRES_PASSWORD` and run the command from the table. For `OWUI_DB_PASSWORD`, use
`'\password openwebui'`. Use only letters and digits.

### GRAFANA_PASSWORD

The value in the file counts only at the first start. Change it in Grafana under your profile.

### The encryption keys

**Don't change `MASTER_KEY_PASSPHRASE` or `DB_ENCRYPTION_KEY` in the file.** snflwr.ai could then no
longer open its data. There is no supported way to change them on an install that has data.

It would also help less than it seems. Whoever has the key needs a copy of the data as well, and a
copy they already have stays readable. If a key got out, find out whether the data or a backup did too:
[Incident Response](../deployment/INCIDENT_RESPONSE_RUNBOOK.md#somebody-may-have-got-at-the-data).

---

## Sign Everybody Out

A changed secret doesn't sign anybody out of the parent dashboard and the admin page. This does:

```bash
docker exec -i snflwr-api python - <<'PY'
from core.authentication import auth_manager
from storage.database import db_manager

for account in db_manager.execute_query("SELECT parent_id FROM accounts"):
    auth_manager.end_all_sessions(account["parent_id"])
PY
```

It also ends every link and code that was sent by email. On a home server, run
`docker restart snflwr-api` afterwards. For the chat page, change `WEBUI_SECRET_KEY`.

---

## Check for Leaks

```bash
git log --all --oneline -- .env .env.home .env.production   # should print nothing
```

If a secret was ever in git, an email or a chat, change it. Deleting the message is not enough.
