---
---

# Where Children's Chats Are Stored, and What Protects Them

Chats are stored twice. snflwr.ai keeps the copy that parents and reports use.
The chat page, Open WebUI, keeps its own so that a child can reopen a chat.

| Install | snflwr.ai's copy | The chat page's copy |
|---|---|---|
| Home (`./deploy.sh`) | Encrypted | Encrypted (AES-256 with SQLCipher), in `webui.db` |
| School (Compose, PostgreSQL) | Encrypted | **Not encrypted by the database.** Encrypt the disk |
| Kubernetes (PostgreSQL) | Encrypted | **Not encrypted by the database.** Encrypt the volumes |
| Without the installer (`start_snflwr.sh`, `START_SNFLWR.bat`) | Encrypted | **Not encrypted.** Encrypt the disk |

## What encryption does and does not stop

It protects files that end up somewhere without their key: a copied database, a
backup, a disk that is thrown away.

It does not protect against someone who has both. On a home install the keys are
in `.env.home`, on the same computer, because the tutor has to start without
anyone typing a password. **If the computer could be stolen, turn on disk
encryption as well**: BitLocker on Windows, LUKS on Linux. It also covers what
is not encrypted otherwise, such as Study Vault notes.

Anyone who can sign in to the chat page as the child can read that child's chats.

## Home installs

`./deploy.sh` sets everything up. It adds `CHAT_DB_ENCRYPTION_KEY` to
`.env.home` and uses an image of Open WebUI with an encrypted database driver
added (`docker/open-webui`), because Open WebUI's own encryption setting does not
work in the version we use.

**An existing install is converted once**, when the chat page first starts after
the upgrade. That took 3 seconds for 90 MB. It needs free disk space of about
the size of the database. The new file is compared with the old one row by row
before it takes its place. If anything goes wrong, the chats stay as they were,
the chat page starts without encryption, and `./deploy.sh` says why. It tries
again at the next start.

To check:

```bash
docker exec snflwr-frontend python -m snflwr_chat_db status    # encrypted
```

**The key.** Keep a copy of `.env.home` somewhere else
([how](HOME_NETWORK_ACCESS.md#keep-a-copy-of-your-keys)). Without the key nobody
can open the chats, and the chat page does not start. The key is computed from
`DB_ENCRYPTION_KEY`, so a copy of `.env.home` from before this feature is enough:
run `./deploy.sh` with it.

**Backups.** The nightly backup saves both copies and the Study Vault's notes, all
encrypted: [how, and how to restore](DR_RUNBOOK.md#restore--home).

**Copies from before.** Upgrades of the chat page by version 1.2.0 and earlier left
copies in `/tmp`, some of them unencrypted. `./deploy.sh` lists any it finds so that
you can delete them. An upgrade now keeps its copy beside the database and deletes it
when it has worked. When the database is converted the old file is overwritten, but an
SSD can keep parts of it. Only disk encryption covers that.

### Going back to an older release

An older release cannot open the encrypted database. Convert it back **before**
you check out the older release:

```bash
# in .env.home:  CHAT_DB_ENCRYPTION_ENABLED=false
./deploy.sh
docker exec snflwr-frontend python -m snflwr_chat_db status    # plain
```

If you forget, the older chat page does not start and nothing is lost: return to
the newer release and do it then.

## Schools (Docker Compose, PostgreSQL)

PostgreSQL has no encryption of its own for stored data, and Open WebUI has none
for PostgreSQL. [PostgreSQL's documentation](https://www.postgresql.org/docs/16/encryption-options.html)
recommends encrypting the storage below it. Put Docker's data directory on an
encrypted volume before the first start:

1. Install the server with full-disk encryption (LUKS), or create a LUKS volume
   and set `data-root` in `/etc/docker/daemon.json` to a folder on it. On a cloud
   server, use an encrypted disk.
2. Check it. The output has to contain a line of type `crypt`; a cloud provider's
   own encryption shows in its console instead:

   ```bash
   lsblk -s -o NAME,TYPE,MOUNTPOINT "$(df --output=source "$(docker info -f '{{.DockerRootDir}}')" | tail -1)"
   ```

3. Keep backups private. The nightly backup encrypts the chat database, notes and
   uploads itself, with the master key ([how](DR_RUNBOOK.md#backup)). Copies you make
   in another way, such as with `pg_dump`, are readable.

## Kubernetes

Use a StorageClass whose volumes are encrypted, and make it the default before
you create the database, because existing volumes do not change with it. This
covers the PostgreSQL, backup and Open WebUI volumes.

- **AWS:** set [`encrypted: "true"`](https://docs.aws.amazon.com/eks/latest/userguide/create-storage-class.html)
  in the StorageClass, or turn on EBS encryption by default for the account.
- **Google Cloud:** disks are [encrypted by default](https://cloud.google.com/compute/docs/disks/disk-encryption).
- **Azure:** managed disks are [encrypted by default](https://learn.microsoft.com/azure/security/fundamentals/encryption-atrest).
- **Your own servers:** encrypt the disks that the storage driver uses.

The nightly backup encrypts the chat database itself, with the master key. WAL
archiving (`postgres-cnpg.yaml`) does not: encrypt that bucket.

## Deletion

- **Deleting a child.** Withdrawing consent, a parent deleting their own account, and
  deleting a child or a family in the admin dashboard also delete the child's chat page account with its chats, folders,
  tags and files. If the chat page cannot be reached, the deletion is unfinished:
  snflwr.ai tries again every hour (at home once a night), the first page of the
  admin dashboard shows it with the reason and a **Try again** button, and the operator gets
  one email a day while it lasts.
- **Children who wait for consent.** A child under 13 gets a chat login only after a parent
  has consented. A login that exists already, for example because the age was corrected, is
  closed until then: the child sees a page that says whom to ask. If the tutor never answered
  that child, what they wrote on the chat page is deleted. The login opens again within a
  minute after consent. An account that you set to "pending" yourself stays closed.
- **Old chats.** The daily cleanup deletes children's chats that were last used more than
  180 days ago from both copies. If it cannot check the chat
  page, the job counts as failed and is reported like any other failed job.
- An adult's own chat page account is never deleted, and its chats do not
  expire. If the adult made a child's profile for that account, deleting the
  profile deletes the account's chats.
- Backups keep deleted chats until the backup itself expires (`BACKUP_RETENTION_DAYS`).
- Deactivating a child's profile deletes nothing.
- Installs started with `start_snflwr*` run the daily cleanup only while snflwr.ai is
  running. All periods are in [How Long Data Is Kept](DATA_RETENTION.md).

Both need the same `WEBUI_SECRET_KEY` for snflwr.ai and the chat page. The Compose files
and the Kubernetes manifests take care of that.

### Upgrading to the version that does this

- The first cleanup deletes all children's chats in the chat page that were last used
  more than 180 days ago. This can't be undone, so make a backup first if you need them.
  The chats of parents, teachers and administrators are not deleted.
- Children deleted before the upgrade are not on the list. If the chat page was down at
  the time, their account is still there: compare **Admin Panel > Users** in the chat
  page with the children in the admin dashboard, and delete what is left.

## Data export

The export has the chats that snflwr.ai saved for the parent, not the chat page's copy.
That copy also holds chats from before snflwr.ai saved them, and chats that are kept from
parents because a child reported harm by someone at home. An export with those chats could
put the child at risk, so every export carries the same note, whether or not anything was
left out:

> This file has the chats that snflwr.ai saved for you. It may not be complete. snflwr.ai
> may leave out a chat when showing it could put a child at risk. This note is in every
> export and does not mean that it happened here.
