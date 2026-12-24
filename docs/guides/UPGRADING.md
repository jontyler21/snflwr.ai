---
title: Upgrading to 1.3.0
---

# Upgrading from 1.2.0 to 1.3.0

Read this before you start. `cat api/__init__.py` shows which version you have. On 1.1.0, follow the [1.2.0 guide](https://github.com/jontyler21/snflwr.ai/blob/v1.2.0/docs/guides/UPGRADING.md) first, and then this one.

> **1. Back up first. The first cleanup after this upgrade deletes overdue data for good.** It runs the next night, and [five minutes after the start](#without-docker) on installs that start with `start_snflwr`. [What it deletes](#what-the-first-cleanup-deletes) is listed below.
>
> **2. Schools: the tutor closes until the adult in `SAFETY_CONTACT_EMAIL` has confirmed the address.** They get an email with a code when the new version starts, and you type that code in `/admin`. Tell them before you upgrade, and upgrade outside school hours.
>
> **From this version, that adult is also the only one who is told when a student from your class list may be at risk of suicide.** The administrator can't see that chat, and gets an alert about it, without the student's words, only if the safety contact can't be reached. Until the address is confirmed, both are told. Make sure that somebody reads that mailbox every school day, for example by using one that several counselors share, and tell your administrator.
>
> **3. Look for children under 13 without consent.** Their profiles are now deleted 30 days after a warning, with their chats and safety records. Children who were added before 1.2.0 may have no saved consent record. The parent dashboard marks them **COPPA Pending**. Consent needs email, so set that up first.

## Home

1. In the snflwr.ai folder, while snflwr.ai is running, back everything up into a new folder beside it:

   ```bash
   mkdir -m 700 ../snflwr-backup-1.2.0
   docker exec -u snflwr snflwr-backup-cron python /app/scripts/backup_database.py backup
   docker cp snflwr-api:/app/data/backups ../snflwr-backup-1.2.0/backups
   cp .env.home ../snflwr-backup-1.2.0/env.home
   ```

   Stop if a command prints an error. Copy the folder to another computer or a USB stick and keep it safe: anyone who has it can read everything.

2. Get the new version and deploy it:

   ```bash
   git fetch --tags
   git checkout v1.3.0
   ./deploy.sh
   ```

3. If you named an adult outside the home, they now get an email with a code. Ask them for it and type it. Your home stays open meanwhile, with a reminder on the dashboard.

   ```bash
   ./deploy.sh --confirm-safety-contact
   ```

   If you haven't named anybody, do it now: `./deploy.sh --setup-safety-contact`. Without such a person, no adult is told when a child reports harm by somebody at home. Email has to work first (`./deploy.sh --setup-email`).
4. If `./deploy.sh` lists copies of the chats in `/tmp`, delete them once you have seen that the chats are in the chat page. Earlier upgrades of the chat page left them.
5. See what the next cleanup will delete. This only counts, and it leaves out alerts, study notes, log files and children without consent:

   ```bash
   docker exec -u snflwr snflwr-api python -m utils.data_retention_cli cleanup --dry-run
   ```

## School

The old version keeps running while the new one is built, so students are interrupted only from step 4 until you type the code.

1. Back up both databases, the notes, the key and the settings, then copy these files off the server. Without the key and `.env.production`, names, emails and chats in the backup can't be read.

   ```bash
   mkdir -m 700 ../snflwr-backup-1.2.0
   docker exec snflwr-db pg_dump -U snflwr -Fc snflwr_db > ../snflwr-backup-1.2.0/snflwr_db.dump
   docker exec snflwr-db pg_dump -U snflwr -Fc openwebui > ../snflwr-backup-1.2.0/openwebui.dump
   docker cp snflwr-api:/app/data/.encryption_key ../snflwr-backup-1.2.0/encryption_key
   docker cp snflwr-api:/app/data/vault ../snflwr-backup-1.2.0/vault
   cp .env.production enterprise/nginx/nginx.conf ../snflwr-backup-1.2.0/
   ```

2. Check the three periods in `.env.production` if they are there. They had no effect before and count from now on: `SAFETY_LOG_RETENTION_DAYS`, `AUDIT_LOG_RETENTION_DAYS` and `SESSION_RETENTION_DAYS`. [How Long Data Is Kept](DATA_RETENTION.md) explains every period. Nothing else in the file has to change. **Don't run the setup wizard again:** it makes new passwords and keys, and your data can't be opened with them.
3. Get the new version and build it. Your domain in `enterprise/nginx/nginx.conf` stays.

   ```bash
   git fetch --tags
   git checkout v1.3.0
   enterprise/build.sh
   ```

4. Start it with the command that you used before. Leave out the `gpu.yml` line on a server without a GPU.

   ```bash
   docker compose --env-file .env.production \
     -f docker/compose/docker-compose.yml \
     -f docker/compose/docker-compose.gpu.yml \
     up -d --wait
   ```

5. **Open the tutor again.** Ask the adult in `SAFETY_CONTACT_EMAIL` for the code in their email, sign in at `/admin`, and type it on the Overview page. There you can also send it again. Students can't use the tutor until you have.
6. See what the next cleanup will delete, with the command in step 5 under [Home](#home).

## Kubernetes

Back up both databases and the encryption key. Build and push the new image, compare your `enterprise/k8s/configmap.yaml` with the new one, which has the periods in it, and run `scripts/k8s_deploy.sh` as `enterprise/k8s/README.md` describes. Then type the code as in step 5 under [School](#school).

## Without Docker

This is for installs that start with `start_snflwr.sh`, `start_snflwr.ps1` or `START_SNFLWR.bat`. **The first cleanup starts five minutes after snflwr.ai does.** No cleanup ran on these installs before, so it can delete a lot. They also make no backup by themselves. Before you start the new version, run this in the snflwr.ai folder with its Python environment active, and copy the result somewhere else:

```bash
python scripts/backup_database.py backup
```

Save a copy of the `.env` file too, but not together with the backup. It holds the key that opens the data.

Then get the new version with `git fetch --tags` and `git checkout v1.3.0`, and start snflwr.ai as before.

These installs now also send the daily digest to parents who asked for it, if email is on.

## What the first cleanup deletes

- Safety records that were resolved more than 90 days ago, with their alerts. 1.2.0 counted from the day they were written, so some now stay longer.
- Alerts left over from records or children that are already gone.
- Reports of wrongly blocked messages older than 180 days.
- Recorded errors that last happened more than 90 days ago, and log files older than 30 days.
- Only on installs without Docker: messages and sessions older than 180 days, statistics older than 730 days, audit log entries older than 365 days, and children's chats on the chat page that were last used more than 180 days ago.

These go 30 days after a warning at the earliest: safety records that nobody resolved for a year, study notes that nobody changed for a year, and profiles of children under 13 whose parent never consented. Parents see the dates on the dashboard, and get an email if it is on. Notes that are left of children who were deleted earlier go 30 days after the first run.

The periods are settings. [How Long Data Is Kept](DATA_RETENTION.md) lists them. snflwr.ai doesn't start with a value that is out of range, and names it.

## What you will notice

- The tutor says that it is an AI and not a human at the top of the first reply of every stretch of chat, and whenever a child asks.
- A reply that asks a child to keep a secret, or talks them out of getting help, is not shown.
- A child's chat stays hidden from the parent for good once the child was told that the family won't see what they wrote.
- A parent's new email address counts only after the code sent to it is typed. This needs email.
- Every install shows how it handles a crisis at `/dashboard/crisis-protocol`. A school's page also shows last year's number of referrals to 988.

## Going back

The database works with both versions, so going back needs no restore, unless you want deleted data back. Version 1.2.0 can show a parent the words of a child who was told that they stay private.

- **Home:** `git checkout v1.2.0`, then `./deploy.sh`.
- **School:** `git checkout v1.2.0`, `enterprise/build.sh`, and the start command. The tutor opens without the code.

To bring deleted data back, follow the [restore guide](DR_RUNBOOK.md).
