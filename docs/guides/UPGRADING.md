---
title: Upgrading to 1.7.0
---

# Upgrading to 1.7.0

Read this before you start. `cat api/__init__.py` shows which version you have:

- **1.6.1 or 1.6.0:** read only [From 1.6.1 or 1.6.0](#from-161-or-160), and what is [new since 1.6.0](#what-you-will-notice).
- **1.5.1 or 1.5.0:** read [For everybody](#for-everybody), [From 1.5.1 or 1.5.0](#from-151-or-150), [What you will notice](#what-you-will-notice) and [Going back](#going-back).
- **1.4.0:** read [From 1.4.0](#from-140) and everything after it. You don't need to install a version in between.

From an older version, go one version at a time, with the guide of each: [1.4.0](https://github.com/jontyler21/snflwr.ai/blob/v1.4.0/docs/guides/UPGRADING.md), [1.3.0](https://github.com/jontyler21/snflwr.ai/blob/v1.3.0/docs/guides/UPGRADING.md), [1.2.0](https://github.com/jontyler21/snflwr.ai/blob/v1.2.0/docs/guides/UPGRADING.md).

## From 1.6.1 or 1.6.0

Nobody has to consent again, and no chat is deleted. The database gets two small additions at the first start, and older versions still work with it. Make a backup as before every upgrade: step 1 for [homes](#home) or [schools](#school), with another folder name, or the four steps for installs [without Docker](#without-docker).

- **Home:** `git fetch --tags`, `git checkout v1.7.0`, then `./deploy.sh`. The chat page is away for a few minutes, because its image is built again. Ollama is updated too, a download of about 4 GB, so have 10 GB of free disk space. When all is well, `docker image rm ollama/ollama:0.30.9` frees the space of the old one.
- **School:** `git fetch --tags`, `git checkout -m v1.7.0`, `git diff enterprise/nginx/nginx.conf`, `enterprise/build.sh`, and the start command from step 4 for [schools](#school). `nginx.conf` now has `microphone=(self)` in its `Permissions-Policy`. Without it, no student can speak to the tutor. The third command should show only your own changes.
- **Kubernetes:** build and push the new image and run `scripts/k8s_deploy.sh`. The script applies the new `open-webui-deployment.yaml`. If you keep your own copy of that file, take over the new script in its ConfigMap `open-webui-scripts`, the new command and the higher limits. If students should speak to the tutor, copy the speech program by hand, as the [guide](VOICE_INPUT.md) says.
- **Without Docker** (`start_snflwr`): stop snflwr.ai, `git fetch --tags`, `git checkout v1.7.0`, and start it as before. The start installs the packages that the new version needs. On Windows, start it with a double-click on `START_SNFLWR.bat`. Update Ollama too, because older versions have known security holes: `ollama --version` should say 0.40.26 or newer. On Linux, `curl -fsSL https://ollama.com/install.sh | sh` updates it, on Windows a new download from [ollama.com](https://ollama.com/download).

`docker-compose.vllm.yml` and the two `docker-compose.ollama-cluster` files are gone. Large graphics cards are now set up with `scripts/several_cards.py`, which isn't ready for students yet: see the [Scaling Guide](../deployment/SCALING_GUIDE.md).

If you restored a backup on a new computer with 1.6.0 and profiles are missing, restore the same backup again: [Backups and Restore](DR_RUNBOOK.md#restore--home). It replaces everything on that computer, also what was written there since.

To go back, use the same commands with the version that you had. What students set for themselves then doesn't count, and nobody can speak to the tutor. Both come back with the next upgrade. The section [Going back](#going-back) is only for older versions.

## For everybody

This is for everybody who comes from 1.5.1 or older.

- **The chat page moves to a new version of Open WebUI (0.14.3), which changes how chats are stored.** That happens by itself, and all chats stay. Make the backup first.
- **You need about 8 GB of free disk space** for the new chat page. `df -h` shows how much there is.
- **If you want to go back later, don't just check out the older version.** The chat database has to be changed back first: see [Going back](#going-back).

## From 1.5.1 or 1.5.0

Nobody has to consent again, and no chat is deleted. Make a backup first: step 1 for [homes](#home) or [schools](#school), with another folder name, or the four steps for installs [without Docker](#without-docker).

- **Home:** `git fetch --tags`, `git checkout v1.7.0`, then `./deploy.sh`. It downloads the new chat page, keeps a copy of the chats, tests the new page, and goes back to the old one by itself if something is wrong. The chat page is away for a few minutes.
- **School:** `git fetch --tags`, `git checkout -m v1.7.0`, `git diff enterprise/nginx/nginx.conf`, `enterprise/build.sh`, and the start command from step 4 for [schools](#school). `nginx.conf` has two new parts, `location ^~ /api/v1/auths/oauth/` and `log_format no_tokens`, and the third command should show only your own changes. For emails when a part of the server stops working, see the [Monitoring Guide](../deployment/MONITORING_GUIDE.md#monitoring-stack-for-schools).
- **Kubernetes:** build and push the new image and run `scripts/k8s_deploy.sh`. `configmap.yaml` and `ingress.yaml` haven't changed since 1.5.0.
- **Without Docker** (`start_snflwr`): `git fetch --tags`, `git checkout v1.7.0`, and start snflwr.ai as before. The first start adds missing secrets to `.env`. **Copy that file to a safe place again**, because it holds the key that opens your data. Everybody signs in to the chat page once more, with the same name and password.

**Did you run the installer (`install.py`) a second time with an older version, and snflwr.ai can't open its data since then?** The older installer wrote a new `.env` without the keys. The old ones may still be in `.env.backup`, in the same folder. Copy that file to a safe place before you do anything else. From 1.6.1 on, the installer keeps the keys.

## From 1.4.0

> **1. The chat of every child under 13 closes until a parent consents again.** What parents agree to has changed, so an earlier consent isn't enough. If the school consented for its students, an administrator does it once for all of them. Nothing is deleted for these children. The chat opens within about a minute after the consent. Children of 13 or older aren't affected.
>
> **2. Email has to work before you upgrade,** because a parent consents through an email. Consent emails that you sent before the upgrade stop working, and so do emails that confirm an account's address.
>
> **3. Some chats are deleted for good:** those of a child under 13 who has no parent's consent and whom the tutor never answered. Only the backup from step 1 still has them.
>
> **4. This upgrade is important for security and privacy.** Install it soon.

**Did you make a separate chat page for students** from the old "Admin Setup" or "Model Restriction" guide? Stop it (its container is often called `snflwr-k12`). It was connected straight to the AI model, so its chats skip the safety checks and no parent sees them. Students use the normal chat page.

## Home

1. In the snflwr.ai folder, while snflwr.ai is running, back everything up into a new folder beside it:

   ```bash
   mkdir -m 700 ../snflwr-backup-1.4.0
   docker exec -u snflwr snflwr-backup-cron python /app/scripts/backup_database.py backup
   docker cp snflwr-api:/app/data/backups ../snflwr-backup-1.4.0/backups
   cp .env.home ../snflwr-backup-1.4.0/env.home
   ```

   Stop if a command prints an error. Copy the folder to another computer or a USB stick and keep it safe: anyone who has it can read everything.

2. Check that email works. This sends you a test email:

   ```bash
   ./deploy.sh --setup-email
   ```

3. Tell your children that the chat of the ones under 13 will be closed for a short time. Then get the new version and deploy it:

   ```bash
   git fetch --tags
   git checkout v1.7.0
   ./deploy.sh
   ```

4. [Consent again](#consent-again) for each child under 13.
5. Look at the top of the dashboard about 20 minutes later. If it says that no emails can go out, [fix that first](#if-the-dashboard-says-that-no-emails-can-go-out).
6. If nobody outside the home is named for reports about home, name an adult with `./deploy.sh --setup-safety-contact`. [Notes about sex, dating and puberty](#what-you-will-notice) say why that matters now.

## School

The old version keeps running while the new one is built and downloaded, so students are interrupted only during step 4, and those under 13 until step 5. Choose a time for that, and tell teachers and parents.

1. Back up both databases, the notes, the key and the settings, then copy these files off the server. Without the key and `.env.production`, names, emails and chats in the backup can't be read.

   ```bash
   mkdir -m 700 ../snflwr-backup-1.4.0
   docker exec snflwr-db pg_dump -U snflwr -Fc snflwr_db > ../snflwr-backup-1.4.0/snflwr_db.dump
   docker exec snflwr-db pg_dump -U snflwr -Fc openwebui > ../snflwr-backup-1.4.0/openwebui.dump
   docker cp snflwr-api:/app/data/.encryption_key ../snflwr-backup-1.4.0/encryption_key
   docker cp snflwr-api:/app/data/vault ../snflwr-backup-1.4.0/vault
   cp .env.production enterprise/nginx/nginx.conf ../snflwr-backup-1.4.0/
   ```

2. Look at `PRIVACY_POLICY_URL` in `.env.production`. The setup wizard used to fill in `<your address>/privacy`, a page that snflwr.ai doesn't have, and the consent emails link to it. Put in the address of your own published notice, or empty the line.

3. Get the new version and build it. **`git checkout` needs `-m` this time**, because `nginx.conf` has changed and your copy has your domain in it. **Don't run the setup wizard again:** it makes new passwords and keys, and your data can't be opened with them.

   ```bash
   git fetch --tags
   git checkout -m v1.7.0
   git diff enterprise/nginx/nginx.conf
   enterprise/build.sh
   ```

   The third command shows how your `nginx.conf` differs from the new one. It should show only your own changes, usually the two lines with `server_name`. If it shows lines that begin with `<<<<<<<`, you and the new version changed the same place: edit the file there until it has the new lines and your domain.

4. Start it with the command that you used before. Leave out the `gpu.yml` line on a server without a GPU. PostgreSQL moves from 16.8 to 16.16 by itself.

   ```bash
   docker compose --env-file .env.production \
     -f docker/compose/docker-compose.yml \
     -f docker/compose/docker-compose.gpu.yml \
     up -d --wait
   ```

   The chat page changes its database at this start. With many chats that takes some minutes.

5. [Consent again](#consent-again) for the students under 13.
6. Scripts that call `/api/admin/students/import` have to send `school_name` and `consent_given_by` when a student is under 13.
7. Tell teachers, students and parents [what changed](#what-you-will-notice). A notice to parents that describes the old behavior needs the new text.

## Kubernetes

Back up both databases and the encryption key. Build and push the new image and run `scripts/k8s_deploy.sh` as `enterprise/k8s/README.md` describes. `configmap.yaml` and `ingress.yaml` have changed: apply both again, with your own values in them. We haven't tried this upgrade on a cluster.

## Without Docker

This is for installs that start with `start_snflwr.sh`, `start_snflwr.ps1` or `START_SNFLWR.bat`. Versions up to 1.5.1 make no backup by themselves, and their backup command leaves out the chat page and the key. So copy these three things yourself:

1. Stop snflwr.ai with Ctrl+C in its window.
2. Make a new folder outside the snflwr.ai folder that nobody else can open. Copy the data folder into it, which is the one that `SNFLWR_DATA_DIR` in `.env` names, or `data` if there is no such line. If `.env` has a line with `ENCRYPTION_KEY_PATH`, copy that file too.
3. Save the chat page's data. Run this in the snflwr.ai folder, and move the file `chat-page.tgz` that it makes into the new folder:

   ```bash
   docker run --rm -v open-webui_open-webui:/from:ro -v "${PWD}:/to" --entrypoint tar ghcr.io/open-webui/open-webui:v0.11.3 -czf /to/chat-page.tgz --exclude=./cache -C /from .
   ```

4. Save a copy of `.env` somewhere else, not together with the backup. It can hold the key that opens the data.

Anyone who has the new folder can read the names and chats in it.

Look at `PRIVACY_POLICY_URL` in `.env`, as in step 2 for schools.

Then get the new version with `git fetch --tags` and `git checkout v1.7.0`, start snflwr.ai as before, and [consent again](#consent-again).

## Consent again

- **A parent** opens the dashboard, chooses **Complete COPPA Consent** for the child, and gets an email that begins with what is new. The link in it leads to the consent. Every parent does this for their own children.
- **A school that consented for its students:** an administrator opens the Students page, which shows a notice with the button **Read and consent**. One consent covers all of them.

Name and password of the chat login stay as they are. Until then the child sees a page that says whom to ask, with help lines.

## If the dashboard says that no emails can go out

Alerts now go only to a mail server with a valid certificate, as the other emails already did. The notice says whether the certificate, the sign-in or the connection is the problem. At home, `./deploy.sh --setup-email` checks new settings at once. The notice goes away by itself within about 20 minutes after emails work again. Until then, look at the dashboard often: alerts are always there.

## What you will notice

New since 1.6.1 and 1.6.0:

- **More messages get a reply that says what to do**, for example when a child writes about a dare, an unsafe driver, running away, drugs or meeting somebody from the internet. An adult is alerted. A child who writes about a death, a scam or a hateful claim gets a kind reply that names people who can help, and nobody is alerted.
- **A child can speak to the tutor instead of typing**, once a parent or the school allows it. It is off until then. The [guide](VOICE_INPUT.md) says what happens to the recording and what a safety check can miss.
- An answer with help lines, such as 988, is no longer read aloud by itself.
- A student who writes `my settings` can set a shorter time limit, earlier breaks, and whether the tutor uses what was written before. The [guide](STUDENT_SETTINGS.md) says what stays with the parent or the school.

New since 1.5.1, so only if you come from there or from an older version:

- The chat page looks a little different. A child who has written before sees the last chats on the start page in place of the suggested questions.
- Voice calls are gone from the chat page.
- What the settings turn off for children in the chat page is turned off again at each start. A school that wants it another way changes the `USER_PERMISSIONS_` line, not the admin settings of the chat page.
- An alert email that the mail server doesn't take is sent again for up to a week. The email then says that it is late.
- Administrators no longer have to sign in to the admin page again every four weeks to add children.
- Installs without Docker make a backup once a day, on the same disk. Copy it somewhere else from time to time.

New since 1.4.0, so only if you come from there:

- **Replies take longer.** The app now checks whether the tutor gave away the answer to a homework question. With a 24 GB graphics card, a typical homework reply took 20 seconds in place of 11, and other replies 11 in place of 7. `GUIDANCE_ENFORCEMENT_ENABLED=false` in the settings file turns the check off.
- **The note about sex, dating or puberty comes about an hour after the question.** The child is told so, and can stop the note by writing "not safe". Then the rules for reports about home decide who hears of it: at home that is the adult you named outside the family. Without one, nobody does.
- Children who write about suicide again, or that they want to hurt somebody, get their own replies.
- When the safety model is busy or down, messages are kept encrypted and checked later. Every parent's dashboard says so in the meantime, and alerts can come later than the message. An alert that goes out before the check has finished doesn't show the child's words. A second one follows if there is something to report.
- Changing the email address of an account asks for the password.
- Schools: administrators see notes about sex, dating and puberty only for their own children.

## Going back

**Change the chat database back first, from the new version, before you check out the older one.** Otherwise the older chat page doesn't start. If that happens, no chat is lost: check out `v1.7.0` again and begin here. All chats stay, also those written since the upgrade. The rest of the database needs nothing.

Put the version that you had in place of `v1.5.1`:

- **Home:**

  ```bash
  ./deploy.sh --upgrade owui v0.11.3
  git checkout v1.5.1
  ./deploy.sh
  ```

- **School:** use the start command from step 4 for [schools](#school) at the end.

  ```bash
  scripts/chat_page_back.sh compose v0.11.3
  git checkout -m v1.5.1
  enterprise/build.sh
  ```

- **Kubernetes:** `scripts/chat_page_back.sh k8s v0.11.3`, then set the older version and run `scripts/k8s_deploy.sh`.
- **Without Docker:** stop snflwr.ai and follow the [steps for the simple start](UPGRADE_FRAMEWORK.md#going-back-to-an-older-open-webui).

After that:

- An administrator signs in to the admin page once before adding children.
- Emails, notes and messages that were waiting stay where they are until you upgrade again. Look at the dashboard: alerts are always there.
- Only after going back to 1.4.0: children under 13 still need the new consent, and 1.4.0 doesn't open their closed chat logins. An administrator of the chat page sets the role of such an account from "pending" to "user" under **Admin Panel > Users**, only for children whose parent has consented.
