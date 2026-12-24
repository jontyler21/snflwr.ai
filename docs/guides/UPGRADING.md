---
title: Upgrading
---

# Upgrading from 1.2.0 to a later version

> **Back up first. The first cleanup after this upgrade deletes for good what 1.2.0 kept without an end date.**
> At home, `docker exec -u snflwr snflwr-backup-cron python /app/scripts/backup_database.py backup` makes a backup. For a school, follow step 1 under [School](#school). Copy it to another computer.

The first cleanup deletes:

- safety records that were resolved more than 90 days ago. 1.2.0 counted from the day they were written, so some now stay longer
- alerts left over from records or children that are already gone
- reports of wrongly blocked messages older than 180 days
- recorded errors that last happened more than 90 days ago
- on installs that start with `start_snflwr`, also everything in the 1.1.0 list below, because no cleanup ran there before. **There it starts five minutes after snflwr.ai does**, so back up before you start it, with `python scripts/backup_database.py backup`
- notes of children who were deleted earlier, 30 days after the first run

These get a warning first and go 30 days after it at the earliest: safety records that nobody resolved for a year, study notes that nobody changed for a year, and profiles of children under 13 whose parent never consented. Parents see the dates on the dashboard, and by email if it is on.

**Look for children under 13 without consent now.** Children who were added before 1.2.0 may have no saved consent record, and their chats and safety records go with the profile. The parent dashboard marks them **COPPA Pending**. Consent needs email, so set that up first.

To see the numbers before the first cleanup, run `docker exec -u snflwr snflwr-api python -m utils.data_retention_cli cleanup --dry-run` right after the upgrade.

Also new:

- The periods are settings, listed in [How Long Data Is Kept](DATA_RETENTION.md). `SAFETY_LOG_RETENTION_DAYS`, `AUDIT_LOG_RETENTION_DAYS` and `SESSION_RETENTION_DAYS` were in the example files before but had no effect. **Check the values in your settings file: they count from now on.** snflwr.ai doesn't start with a value that is out of range, and names it.
- Log files older than 30 days are deleted.
- Installs that start with `start_snflwr` now also send the daily digest to parents who asked for it, if email is on. They still make no backup by themselves.
- Going back to 1.2.0 needs the backup only for data that was deleted. The database works with both.

# Upgrading from 1.1.0 to 1.2.0

Already on 1.2.0? Go to [From 1.2.0](#from-120). Otherwise read this before you start.

> **1. Back up first. The first cleanup after this upgrade deletes overdue data for good.**
> Earlier versions often failed to delete expired data, so there can be a large backlog. The cleanup deletes chat messages and ended sessions older than 180 days, resolved safety incidents older than 90 days, learning analytics older than 730 days, and audit log entries older than 365 days. On the chat page, it deletes the chats of every child in the admin dashboard that were last used more than 180 days ago. The chats of parents, teachers and administrators stay there. The periods are in `SafetyConfig` in `config.py`.
>
> **2. Schools: delete the old nginx cache.** It can hold account details of the people who used the server. The steps are below.
>
> **3. Older reports are not hidden.** Reports from before this version stay visible to parents in the dashboard and in exports, with the child's words, also when they are about someone at home. Unresolved ones are not deleted automatically. Chats started before the upgrade keep their old titles in the child's chat list.

## Home

You need 24 GB of RAM, a 24 GB NVIDIA graphics card, and about 7 GB of free disk for one more safety model, plus the size of your chat database, which is encrypted at the first start.

1. In the snflwr.ai folder, while snflwr.ai is running, back everything up into a folder beside it:

   ```bash
   mkdir -m 700 ../snflwr-backup
   docker exec -u snflwr snflwr-backup-cron python /app/scripts/backup_database.py backup
   docker exec snflwr-frontend python -c "import sqlite3; sqlite3.connect('/app/backend/data/webui.db').execute(\"VACUUM INTO '/tmp/webui-backup.db'\")"
   docker cp snflwr-api:/app/data/backups ../snflwr-backup/database
   docker cp snflwr-api:/app/data/.encryption_key ../snflwr-backup/encryption_key
   docker cp snflwr-api:/app/data/vault ../snflwr-backup/vault
   docker cp snflwr-frontend:/tmp/webui-backup.db ../snflwr-backup/webui.db
   docker exec snflwr-frontend rm /tmp/webui-backup.db
   cp .env.home ../snflwr-backup/env.home
   ```

   Stop if a command prints an error. Copy the `snflwr-backup` folder to another computer or a USB stick and keep it safe: anyone who has it can read everything. Do not copy `webui.db` straight out of the container, because the newest accounts and chats may be missing from that file.

2. Get the new version and deploy it:

   ```bash
   git fetch --tags
   git checkout v1.2.0
   ./deploy.sh
   ```

3. Read what `./deploy.sh` prints. It says so if the chats could not be encrypted, and it lists copies of the chats that earlier upgrades left in `/tmp`, for you to delete.
4. Name an adult outside the home, such as a school counselor or a doctor. When a child reports harm by a parent or another adult at home, or doesn't say who it was, no parent is told. The same happens to about half of the reports about other people, such as a coach or an uncle, because it is often unclear who did it. This person gets an email instead, which never repeats what the child wrote. snflwr.ai emails them a code first, which shows that the address is right. Without such a person, the child still gets help lines, but no adult hears of any of these reports. Email has to work first:

   ```bash
   ./deploy.sh --setup-email
   ./deploy.sh --setup-safety-contact
   # Then, with the code that this person got:
   ./deploy.sh --confirm-safety-contact
   ```

   The first run of the new version can't ask for this person, because it checks the address against the accounts of the version that is running.
5. The owner signs in once at `http://localhost:39150/admin`. After that, parents can make a chat login, or a new password, for each child in the parent dashboard under **Children**. A new password signs the child out on every device. If a child gets a new sign-in name, the old one was never connected to this child. Their earlier chats stay under the old name.
6. Copy `.env.home` again. `./deploy.sh` adds a passphrase that the backups need and the key to the chats. From now on, that file and one night's backup are all you need to bring everything back on a new computer. `docs/guides/DR_RUNBOOK.md` has the steps.

7. Compare **Admin Panel > Users** in the chat page with the children in the admin dashboard. Chats under an account that isn't connected to a child are not cleaned up, and a child who was deleted earlier can still have one. Delete only accounts that you are sure belonged to a deleted child: that also deletes their chats.

The first cleanup runs the next night at 03:00 (`BACKUP_HOUR`), right after that night's backup. Unresolved safety incidents are kept, however old they are.

What you will notice:
- Other devices reach the chat over HTTPS on port 3443 and the parent dashboard on 3444. The page on port 3080 sets up each device. The old address on port 3000 keeps working until you set `WEBUI_BIND=127.0.0.1`.
- `./deploy.sh` stops if the graphics card doesn't have enough free memory, or if a safety model can't be downloaded. In 1.1.0 it carried on without them.
- Parents who turned on notifications get the daily digest once email works.
- **The daily time limit now works on the chat page.** It is 120 minutes for each child unless you change it, and nobody was stopped before. It starts again at midnight in this computer's time zone. Change it in the parent dashboard under **Children**, **Edit**.
- What a child writes on the chat page now appears in the parent dashboard, except reports of harm at home. Chats written there before the upgrade don't appear.
- Nobody can open or export a child's chats from the chat page's admin panel any more. Everyone stays signed in, and the children keep their chats.
- The AI models are loaded when the server starts and when somebody opens the chat page, so the first reply is no longer slow.
- The parent dashboard says when some of a child's messages were not fully checked.

## School

The server needs 24 GB of RAM and 110 GB of disk. The old version keeps running until step 5, so students are interrupted only while the models are copied, about 35 GB, and the new version starts.

1. Back up both databases, the notes and the settings, then copy these files off the server. Without the key and `.env.production`, names, emails and chats in the backup can't be read.

   ```bash
   mkdir -m 700 ../snflwr-backup
   docker exec snflwr-db pg_dump -U snflwr -Fc snflwr_db > ../snflwr-backup/snflwr_db.dump
   docker exec snflwr-db pg_dump -U snflwr -Fc openwebui > ../snflwr-backup/openwebui.dump
   docker cp snflwr-api:/app/data/.encryption_key ../snflwr-backup/encryption_key
   docker cp snflwr-api:/app/data/vault ../snflwr-backup/vault
   cp .env.production ../snflwr-backup/env.production
   ```

2. Add the settings that the new version needs to `.env.production`. Edit the file by hand. **Don't run the setup wizard again:** it makes new passwords and keys, and your data can't be opened with them.
   - `SAFETY_CONTACT_EMAIL`: an adult outside the families, such as a school counselor, who is told when a child reports harm by a parent, or when it is unclear who did it. Ask them first. They must not have an account here. [Name the Safety Contact](../../enterprise/README.md#name-the-safety-contact) explains it.
   - `SMTP_ENABLED=true` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` and `SMTP_FROM_EMAIL`, if email isn't set up yet. **Students can't use the tutor until email works and this adult is named.**
   - `MASTER_KEY_PASSPHRASE`: locks the encryption key in backups. Create one with the command below, and save it somewhere other than this server. Until it is set, every backup run reports failure. Don't change or remove it later: earlier backups open only with the passphrase they were made with.
   - `SNFLWR_TIMEZONE`, for example `America/New_York`. Students' daily limits start again at midnight there. Without it, that is midnight UTC.

   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
   ```

   If you use your own PostgreSQL server, turn on TLS there.
3. Get the new version. You put your domain in `enterprise/nginx/nginx.conf`, so Git refuses to replace that file. Keep a copy, take the new one, and put your domain in again:

   ```bash
   cp enterprise/nginx/nginx.conf ../snflwr-backup/nginx.conf
   git checkout enterprise/nginx/nginx.conf
   git fetch --tags
   git checkout v1.2.0
   sed -i 's/snflwr\.example\.com/your-domain.org/g' enterprise/nginx/nginx.conf
   ```

4. Build it with `enterprise/build.sh`. It stops before the long build if the safety contact or one of the email settings is missing.
5. Stop the old version. Never add `-v`, which deletes all data.

   ```bash
   docker compose --env-file .env.production -f docker/compose/docker-compose.yml down
   ```

6. Delete two volumes and nothing else. One holds the old models, and would hide the new ones. The other is the old nginx cache.

   ```bash
   docker volume rm compose_ollama-data compose_nginx-cache
   ```

7. Start the new version. Every Compose command now needs `--env-file .env.production`. Leave out the `gpu.yml` line on a server without a GPU. The first start indexes the saved messages for search, at a few hundred a second.

   ```bash
   docker compose --env-file .env.production \
     -f docker/compose/docker-compose.yml \
     -f docker/compose/docker-compose.gpu.yml \
     up -d --wait
   ```

8. The adult in `SAFETY_CONTACT_EMAIL` now gets an email with a code. Ask them for it and type it on the Overview page of `/admin`. **Students can't use the tutor until you have.** In Open WebUI, check that Admin Panel > Settings > Connections lists no OpenAI connection.
9. **Check that no student is an administrator of the chat page.** Before this version, the first student added became one if no adult had an account there yet.

   ```bash
   docker exec snflwr-db psql -U snflwr -d openwebui -c "SELECT name, email FROM \"user\" WHERE role = 'admin'"
   ```

   - If every address belongs to an adult, run `scripts/bootstrap_admin.py` once, with the email and password that you use on the chat page. `docs/guides/ADMIN_BOOTSTRAP.md` describes it. Students can't be added until you have.
   - If a student is listed, do **not** delete them. Follow "If a student became an administrator" in the same guide. It keeps their chats. Then change the roster password, look through the settings and users of the chat page and the System Log in `/admin`, and decide whether the chats and email addresses must be treated as seen.
10. **Give students passwords of their own.** Until now, everyone on an imported roster had the same first password. **New Passwords** on the Students page of `/admin` makes one for each student, shown once, with slips to print. The shared password then stops working.
11. Backups made before this version hold readable chats. They expire after 30 days. Delete copies that others can read.
12. Compare **Admin Panel > Users** in the chat page with the students in `/admin`. Chats under an account that isn't connected to a student are not cleaned up, and a student who was deleted earlier can still have one. Delete only accounts that you are sure belonged to a deleted student: that also deletes their chats.
13. Children under 13 who were added before this version may have no saved consent record and can't chat. Record consent for them again.

What you will notice:
- The daily time limit now works on the chat page. It is 120 minutes for each student unless you change it.
- Administrators can no longer open or export a student's chats on the chat page. A parent account sees new chats in the parent dashboard, except reports of harm at home.
- Parents can't sign up by themselves any more. You make their accounts on the admin page, and existing accounts keep working. `PARENT_REGISTRATION_ENABLED=true` allows sign-up again.
- If you moved a home install to the school version, its administrator becomes an ordinary parent.

If you set `POSTGRES_MAX_CONNECTIONS` for your own PostgreSQL server, it now applies to each process. Multiply it by the number of API and Celery processes, and keep the result under the server's `max_connections`.

## Kubernetes

The manifests in `enterprise/k8s/` were rewritten. PostgreSQL now runs on CloudNativePG, and Traefik replaces the retired Ingress NGINX controller. Back up both databases and the encryption key, then follow `enterprise/k8s/README.md` as for a new cluster and restore into it. `scripts/k8s_deploy.sh` changes nothing until `SAFETY_CONTACT_EMAIL` and `SMTP_ENABLED: "true"` are set in `enterprise/k8s/configmap.yaml`.

## From 1.2.0

Back up as above, check out the new version, and start it as you did before. No settings have to change. Two things are new:

- **The adult outside the family has to confirm the address.** They get an email with a code at the first start. It says nothing about a child. **At a school the tutor closes until you type the code** on the Overview page of `/admin`, so tell that person before you upgrade, and do it outside school hours. A home stays open and shows a reminder until you run `./deploy.sh --confirm-safety-contact`.
- **A new email address has to be confirmed too.** An account's address changes only after the code that was sent to the new one is typed.

## Going back

Going back returns you to the moment of the backup. Everything written since then is lost. Version 1.1.0 also shows a child's report about a parent to that parent again, and lets the chat page's administrator open children's chats.

### Home

The chats have to come from the backup too, because 1.1.0 can't open an encrypted chat database.

```bash
./deploy.sh --stop
git checkout v1.1.0
cp ../snflwr-backup/env.home .env.home
docker run --rm -u 0 --entrypoint sh \
  -v compose_snflwr-home-data:/data -v "$(cd ../snflwr-backup && pwd)":/backup:ro \
  snflwr-api:latest -c '
    set -e
    rm -f /data/snflwr.db /data/snflwr.db-wal /data/snflwr.db-shm
    gunzip -c "$(ls -t /backup/database/snflwr_sqlite_*.db.gz | head -1)" > /data/snflwr.db
    cp /backup/encryption_key /data/.encryption_key
    chmod 600 /data/snflwr.db /data/.encryption_key
    chown --reference=/data/vault /data/snflwr.db /data/.encryption_key'
docker run --rm -u 0 --entrypoint sh \
  -v compose_open-webui-data:/data -v "$(cd ../snflwr-backup && pwd)":/backup:ro \
  snflwr-api:latest -c '
    set -e
    rm -f /data/webui.db-wal /data/webui.db-shm
    cp /backup/webui.db /data/webui.db'
./deploy.sh
```

### School

Stop the new version, and put the old one back with its settings. If you had changed other files to make 1.1.0 start, make those changes again before you build.

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml down
git checkout enterprise/nginx/nginx.conf
git checkout v1.1.0
cp ../snflwr-backup/nginx.conf enterprise/nginx/nginx.conf
cp ../snflwr-backup/env.production .env.production
enterprise/build.sh
docker volume rm compose_ollama-data
```

Bring back the databases before anything else starts. The encryption key on the server is still the right one.

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --wait postgres
for db in snflwr_db:snflwr openwebui:openwebui; do
  name=${db%:*}
  docker exec snflwr-db dropdb -U snflwr --maintenance-db=postgres "$name"
  docker exec snflwr-db createdb -U snflwr --maintenance-db=postgres -O "${db#*:}" "$name"
  docker exec -i snflwr-db pg_restore -U snflwr -d "$name" --exit-on-error < "../snflwr-backup/$name.dump"
done
```

Then start the old version as you did before.
