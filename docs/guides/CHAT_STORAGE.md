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

**Copies from before.** Upgrades of the chat page by earlier releases left
unencrypted copies in `/tmp`. `./deploy.sh` lists any it finds so that you can
delete them. When the database is converted the old file is overwritten, but an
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

- Withdrawing consent, and deleting a child or a family in the admin dashboard,
  also deletes the child's chat page account with all its chats. If the chat page
  cannot be reached at that moment, or the parent is not signed in through it,
  the account stays. After a withdrawal the operator is told by email to delete it by
  hand (Admin Panel > Users). After a deletion in the admin dashboard, only the
  log says so: check that the user is gone.
- The scheduled cleanup, which deletes chats after 180 days, covers snflwr.ai's
  copy only. In the chat page they stay until the account is deleted.
- Deactivating a child's profile deletes nothing.
- The data export contains snflwr.ai's copy, not the chat page's.
