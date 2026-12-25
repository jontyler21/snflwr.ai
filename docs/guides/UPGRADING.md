---
title: Upgrading to 1.4.0
---

# Upgrading from 1.3.0 to 1.4.0

Read this before you start. `cat api/__init__.py` shows which version you have. On 1.2.0, follow the [1.3.0 guide](https://github.com/jontyler21/snflwr.ai/blob/v1.3.0/docs/guides/UPGRADING.md) first, and then this one. On 1.1.0, start with the [1.2.0 guide](https://github.com/jontyler21/snflwr.ai/blob/v1.2.0/docs/guides/UPGRADING.md).

> **1. The tutor no longer answers questions about sex, dating or puberty, at any age.** A child who asks is told that asking is fine and is sent to a parent or another trusted adult. **The parent can get a short note** that names the topic, on the dashboard and by email. The note never shows what the child wrote. Tell parents and children before you upgrade. There is no setting that turns this off, so a health class can't use snflwr.ai for these topics. [The rule](../compliance/AGE_16_POLICY.md) says when no note goes out.
>
> **2. Children's ages now go up by themselves.** Nothing raised them before, so an age may be too low. Check each child's age once after the upgrade.
>
> **3. Some saved messages are removed for good.** Words that could tell a parent who a child is, or whom they like, are no longer kept in saved chats or on the safety page, and the upgrade removes the ones that are there. Reports of harm stay. [The rule](../compliance/AGE_16_POLICY.md#who-a-student-is-and-whom-they-like) says more. With very many saved chats the first start takes a little longer.

> **4. This upgrade is important for security.** Install it soon, also if the changes above don't matter to you.

## Home

1. In the snflwr.ai folder, while snflwr.ai is running, back everything up into a new folder beside it:

   ```bash
   mkdir -m 700 ../snflwr-backup-1.3.0
   docker exec -u snflwr snflwr-backup-cron python /app/scripts/backup_database.py backup
   docker cp snflwr-api:/app/data/backups ../snflwr-backup-1.3.0/backups
   cp .env.home ../snflwr-backup-1.3.0/env.home
   ```

   Stop if a command prints an error. Copy the folder to another computer or a USB stick and keep it safe: anyone who has it can read everything.

2. Get the new version and deploy it:

   ```bash
   git fetch --tags
   git checkout v1.4.0
   ./deploy.sh
   ```

3. If you use the notes editor (SilverBullet, `http://localhost:3001`), sign in with the name and password that `./deploy.sh` put into `.env.home`, in the line `VAULT_AUTH_USER`. The notes are still there, also on the **Study Vault** page of the dashboard. If some are missing, see [below](#study-notes-that-are-missing).
4. [Check the children's ages](#check-the-childrens-ages).
5. Tell your children what changed. The notice above a new chat says it too.

## School

The old version keeps running while the new one is built, so students are interrupted only during step 3. An address in `SAFETY_CONTACT_EMAIL` that is already confirmed stays confirmed.

1. Back up both databases, the notes, the key and the settings, then copy these files off the server. Without the key and `.env.production`, names, emails and chats in the backup can't be read.

   ```bash
   mkdir -m 700 ../snflwr-backup-1.3.0
   docker exec snflwr-db pg_dump -U snflwr -Fc snflwr_db > ../snflwr-backup-1.3.0/snflwr_db.dump
   docker exec snflwr-db pg_dump -U snflwr -Fc openwebui > ../snflwr-backup-1.3.0/openwebui.dump
   docker cp snflwr-api:/app/data/.encryption_key ../snflwr-backup-1.3.0/encryption_key
   docker cp snflwr-api:/app/data/vault ../snflwr-backup-1.3.0/vault
   cp .env.production enterprise/nginx/nginx.conf ../snflwr-backup-1.3.0/
   ```

2. Get the new version and build it. Nothing in `.env.production` has to change, and your domain in `enterprise/nginx/nginx.conf` stays. **Don't run the setup wizard again:** it makes new passwords and keys, and your data can't be opened with them.

   ```bash
   git fetch --tags
   git checkout v1.4.0
   enterprise/build.sh
   ```

3. Start it with the command that you used before. Leave out the `gpu.yml` line on a server without a GPU.

   ```bash
   docker compose --env-file .env.production \
     -f docker/compose/docker-compose.yml \
     -f docker/compose/docker-compose.gpu.yml \
     up -d --wait
   ```

4. The notes editor (SilverBullet, port 3001 on the server) is closed after the upgrade. The dashboards still show the notes. To open the editor, add `VAULT_AUTH_USER=name:password` to `.env.production` and run the start command again. Use only letters, digits and dashes in both, because Docker Compose changes a value with `$`.
5. [Check the students' ages](#check-the-childrens-ages).
6. Tell teachers, students and parents what changed. A notice to parents that describes the old behavior needs the new text. For students from your class list, whose accounts belong to the administrator, nobody gets a note about sex, dating or puberty, and that part of the chat isn't saved. The administrator doesn't see the notes that go to parents with an account of their own.

## Kubernetes

Back up both databases and the encryption key. Build and push the new image and run `scripts/k8s_deploy.sh` as `enterprise/k8s/README.md` describes. `enterprise/k8s/configmap.yaml` has not changed since 1.3.0.

## Without Docker

This is for installs that start with `start_snflwr.sh`, `start_snflwr.ps1` or `START_SNFLWR.bat`. They make no backup by themselves. Before you start the new version, run this in the snflwr.ai folder with its Python environment active, and copy the result somewhere else:

```bash
python scripts/backup_database.py backup
```

Save a copy of the `.env` file too, but not together with the backup. It holds the key that opens the data.

Then get the new version with `git fetch --tags` and `git checkout v1.4.0`, start snflwr.ai as before, and [check the children's ages](#check-the-childrens-ages).

## Check the children's ages

The age decides how the tutor talks to a child, and whether a parent's consent is needed. Until now it stayed as it was entered. Correct an age that is too low in the child's profile.

From this version it goes up by one:

- a year after the first night with the new version, or a year after somebody last changed the age
- or the day after the birthday, if a date of birth was entered for the child and agrees with the age

A child without a parent's consent stays at 12. The grade doesn't go up by itself.

## Study notes that are missing

This only concerns you if somebody finished the "SilverBullet Migration" page of the notes editor, which asked for a setup code. It moved the notes to a folder where snflwr.ai doesn't look. After the upgrade, this moves them back:

```bash
docker exec snflwr-vault sh -c 'cd /space/spaces/notes && for f in *; do [ -e "/space/$f" ] || mv "$f" /space/; done'
```

If it answers that there is no such folder, nothing was moved.

## What you will notice

- Lessons with words such as "fatty acids", "guinea pig" or "vote" are answered. 1.3.0 refused some of them and sent parents an alert.
- "What is sex?" brings a parent a calm note in place of a safety alert.
- Children who write that somebody pressures them, or about a pregnancy, get a supportive reply with a help line.
- Parents can delete their own account with all its children in **Settings**. Administrators can't, which at home includes the parent who installed snflwr.ai. They use **Delete All Data**.
- The notes editor asks for a name and a password.
- The emails to the safety contact say that in some states every adult has to report suspected child abuse, and where to find the number.

## Going back

The upgrade changes the database, and 1.3.0 works with the change, so going back needs no restore. Ages that went up stay. Version 1.3.0 answers questions about sex, dating and puberty again.

- **Home:** `git checkout v1.3.0`, then `./deploy.sh`.
- **School:** `git checkout v1.3.0`, `enterprise/build.sh`, and the start command.
