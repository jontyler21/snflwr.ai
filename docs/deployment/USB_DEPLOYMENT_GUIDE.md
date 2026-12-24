---
title: snflwr.ai and USB Sticks
---

# snflwr.ai and USB sticks

> **snflwr.ai can't run from a USB stick. That doesn't work yet.** The image that
> `scripts/build_usb_image.py` used to build doesn't start: files and programs that it needs
> are missing. The script now stops and says so. Install snflwr.ai on
> a computer, and delete a stick or ZIP file that the script made, unless it once worked for you
> and holds something you need.

**What works:** snflwr.ai is installed on a computer and keeps its **data** on a stick. We tried
this on Linux only.

For most families the data is better kept on the computer, with [`./deploy.sh`](../guides/HOME_NETWORK_ACCESS.md).
A stick is easy to lose, wears out sooner than a disk, and works only with the computer that it was
set up on.

## Keep the data on a stick

The computer needs what every install needs: for tutoring, an NVIDIA card with 24 GB of memory.

1. Use a stick that holds nothing else, and turn on encryption for the whole stick:
   **BitLocker To Go** (Windows Pro), **LUKS** (Linux, in the Disks program) or an encrypted
   **APFS** volume (Mac). See below for why. Format it as **NTFS** on Windows and as **Ext4** on
   Linux: a FAT or exFAT stick can't limit who reads a file, and snflwr.ai doesn't start with its
   key on one.
2. Unlock it and plug it in. Run `python install.py`, choose **1**, and answer **yes** when it
   asks about the USB drive.
3. **Copy the file `.env`** from the snflwr.ai folder to a password manager or another safe place.
   Not to the stick.
4. Start snflwr.ai: `./start_snflwr.sh`, or `START_SNFLWR.bat` on Windows. The chat page is at
   http://localhost:3000, the dashboard at http://localhost:39150/dashboard.

Plug in and unlock the stick **before** you start snflwr.ai. Stop snflwr.ai and eject the stick
before you pull it out, or the database can be damaged.

## If the stick is lost

| On the stick | Can a finder read it, if the whole stick isn't encrypted? |
|---|---|
| Database: names, email addresses, saved chats, safety records | **No.** It is encrypted with AES-256, and the key is in `.env` on the computer |
| Study Vault notes that the tutor saved about a child's schoolwork | **Yes.** They are plain text files, in folders `vault` and below |
| `.encryption_key`, a second key for single fields | Yes. It doesn't open the database |
| Backups | The database: **no**. The study notes: **yes**, with the second key |
| Log files | **Yes.** They say when snflwr.ai was used, without names or messages |

So encrypt the whole stick. If it is lost without that, treat the study notes as seen by
somebody else.

**Without `.env`, nobody can open the stick, and neither can you.** If the computer breaks and
there is no copy of `.env`, the data is gone.

## What stays on the computer

The chat page keeps its own copy of every chat **on the computer, not on the stick**, and with
this kind of install it isn't encrypted. Pulling out the stick doesn't take the chats
away. Use disk encryption on the computer: [Where Children's Chats Are
Stored](../guides/CHAT_STORAGE.md).

## What is the same as for other home installs

- Data is deleted on the [same schedule](../guides/DATA_RETENTION.md), while snflwr.ai is
  running: five minutes after the start, and then once a day.
- The notice that the tutor is a computer program, the checks on messages, the help lines, and
  who hears about a report of harm.
- A child under 13 needs a parent's consent by email.

## Backups

This kind of install makes no backup by itself. Start one in the snflwr.ai folder, with its
Python environment active:

```bash
python scripts/backup_database.py backup
```

Without `MASTER_KEY_PASSPHRASE` it saves the database, and then reports an error because it
can't save the second key: see the [Disaster Recovery Runbook](../guides/DR_RUNBOOK.md#backup).

The backup lands **on the same stick**, in `backups`. Copy it to another place, and keep it for
no longer than you need it: a child's data that you delete stays in old copies.

## Another computer

A stick opens only where snflwr.ai is installed with the same `.env`. Install the same
version there, put the copy of `.env` in its folder, and correct the path to the stick in
`SNFLWR_DATA_DIR`, `ENCRYPTION_KEY_PATH` and `LOG_PATH`. The chat page's own copy of the
chats doesn't move. Never use one stick with two computers at the same time.

## What it would take to run from a stick

The missing files are the small part. Every computer would also need the chat page and Ollama,
a graphics card with 24 GB of memory and an encryption driver for its system. The keys
would need a place that isn't the stick, and every copy its own keys. That is a project of its own,
and none is planned yet.
