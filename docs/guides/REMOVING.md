---
title: Removing snflwr.ai
---

# Removing snflwr.ai

How to take snflwr.ai off a computer with everything it stored: profiles, chats, notes,
safety records, accounts, backups and keys. **Nobody can bring any of it back, and neither
can we.** To delete one child or one family, use the dashboards instead:
[How Long Data Is Kept](DATA_RETENTION.md#deleting-a-child-at-once).

| Your install | Go to |
|---|---|
| A home server, started with `./deploy.sh` | [Home server](#home-server) |
| A school server, started from [the school guide](https://github.com/jontyler21/snflwr.ai/blob/main/enterprise/README.md) | [School server](#school-server) |
| One computer, started with `start_snflwr.sh`, `start_snflwr.ps1` or `START_SNFLWR.bat` | [One computer](#one-computer) |
| Kubernetes | [Kubernetes](#kubernetes) |

## Before you start

1. **Save what you want to keep.** In the parent dashboard, open **Children** and use
   **Export**. A school first asks its own lawyer which records it has to keep, and answers
   any open request to see a student's records.
2. **Tell the children** that the tutor is going away, and who helps them now. In the U.S. they
   can call or text **988** at any time, or call Childhelp at **1-800-422-4453**. In danger, 911.
3. **Leave snflwr.ai running and connected to the internet.** Messages that still wait for
   their safety check are read first, and alerts that could not be sent yet go out. The
   command waits for both.
4. **Tell the safety contact**, the adult who gets the reports of harm, that no more emails will
   come.

## Home server

Look at what would be removed. This changes nothing:

```bash
./deploy.sh --remove --show
```

Then remove it:

```bash
./deploy.sh --remove
```

It shows the list again, asks you to type a sentence, and deletes only after that. It takes
between 3 and 15 minutes. No option skips the question, and it doesn't run without a person at
the keyboard. `./deploy.sh --help` and an update never start it.

At the end it says what stayed. Do [these steps](#what-stays-somewhere-else) too, and
[take the certificate off each device](#take-the-certificate-off-each-device).

## School server

```bash
python3 scripts/remove_snflwr.py --show
python3 scripts/remove_snflwr.py
```

This works in the same way. It also covers the monitoring, when that was started with the same
settings. The report at the end names no student, so you can keep a copy of it as your record.

It can't do these for you:

- **The certificate of your domain.** The report has the commands that stop its renewal and
  delete it.
- **Your own PostgreSQL or Redis server**, if you named one in the setup. Delete the databases
  `snflwr_db` and `openwebui` there, and their backups.
- **The logins that your school gave to families.** Tell them that the address is gone.

## What the command never touches

It removes only what snflwr.ai's own setup made: containers, networks, volumes, images and the
settings file. It checks the name of each one, and the label with which Docker marks who made
it. When something with one of our names may belong to another program, it stays, and the
report lists it with the reason. Other programs that use Docker keep running.

These stay too, and the report names them:

- programs that were downloaded, such as Ollama and PostgreSQL. They hold no data, and other
  software may use them
- copies that you made in the snflwr.ai folder, such as a second settings file
- the snflwr.ai folder itself

If something can't be removed, the report says why. Run the command again after you fixed that.
The keys go last, so that the rest can still be read until then.

## One computer

1. Let waiting alerts go out. While snflwr.ai runs, open a second terminal in its folder and
   type the line for your computer. It takes at least two minutes and says nothing:

   ```bash
   venv/bin/python -m safety.finish_up            # Mac and Linux
   venv\Scripts\python -m safety.finish_up        # Windows
   ```

2. Stop snflwr.ai with Ctrl+C.
3. Look for `SNFLWR_DATA_DIR` and `BACKUP_PATH` in the file `.env`. They name the folders with
   the data and the backups, if you chose other ones than those below.
4. Delete the chat page, its chats and the data:

   Mac and Linux:

   ```bash
   docker rm -f open-webui
   docker volume rm open-webui_open-webui
   rm -rf ~/SnflwrAI
   ```

   Windows, in PowerShell:

   ```powershell
   docker rm -f open-webui
   docker volume rm open-webui_open-webui
   Remove-Item -Recurse -Force "$HOME\SnflwrAI"
   ```

   If you installed on a USB stick, delete the folder `SnflwrAI` there as well.

5. Delete the snflwr.ai folder. It holds the settings, the keys and the logs.
6. Delete the shortcuts:
   - Windows: **snflwr.ai** on the desktop and in the Start menu
   - Mac: **snflwr.ai** on the desktop and in the Applications folder of your home folder
   - Linux: `snflwr.ai.desktop` on the desktop, and
     `~/.local/share/applications/snflwr-ai.desktop`
7. On Windows, delete the firewall rules, if the installer made them. In PowerShell, opened
   with **Run as administrator**:

   ```powershell
   netsh advfirewall firewall delete rule name="snflwr.ai - port 3000"
   netsh advfirewall firewall delete rule name="snflwr.ai - port 39150"
   ```

8. The AI models take up most of the space and hold no data. `ollama list` shows them, and
   `ollama rm NAME` removes one. Docker, Ollama and Python stay, because other programs may
   use them.

Check that nothing is left: `docker ps -a` and `docker volume ls` don't show `open-webui`
any more. Then read [What stays somewhere else](#what-stays-somewhere-else).

## Kubernetes

1. Let waiting alerts go out. Close the student chat first, so that nothing new comes in:

   ```bash
   kubectl -n snflwr-ai scale deployment/open-webui --replicas=0
   kubectl -n snflwr-ai exec deploy/snflwr-api -- python -m safety.finish_up
   ```

2. Note which disks belong to snflwr.ai, then delete everything in its namespace:

   ```bash
   kubectl get pv | grep snflwr-ai
   kubectl delete namespace snflwr-ai
   ```

3. Look again with `kubectl get pv`. A disk that is still there as `Released` keeps its data,
   because your cluster is set to retain disks. Delete it, and the volume behind it at your
   cloud provider.
4. Delete what is outside the cluster: the database archive in object storage, if you turned
   that on in `postgres-cnpg.yaml`, snapshots of the disks, the images in your registry, and
   the copy you saved of the master key.

## What stays somewhere else

No command on this computer can reach these:

| What | What to do |
|---|---|
| **Emails that were sent.** Alerts name the child, and some quote what the child wrote | Each person deletes them in their own mailbox. The mailbox that snflwr.ai sent from may hold copies in its Sent folder, and your mail provider may keep deleted ones for a while |
| **Exports, printed login slips and other files** that somebody saved | Delete or shred them |
| **Copies of the backups or the keys** on another disk, a USB stick or in a password manager | Delete them. Without the keys, an encrypted backup can't be read |
| **Backups in another place**, such as a cloud drive | The command asks whether to delete them. If you answered no, or it could not reach them, delete the files that start with `snflwr_` there. Some providers keep deleted files or old versions for a while |
| **Copies of the whole computer**, such as Time Machine, File History, a disk image or a snapshot of a virtual machine | Delete the ones from the time of snflwr.ai |
| **Phones, tablets and laptops** | Delete the bookmark. In the browser's settings, clear the data of the site, because the browser may keep some of the page |
| **Error reports**, if you turned on Sentry | Delete them on that server |
| **What was on the disk.** Deleted files can sometimes be recovered with special tools | If the disk is encrypted, nothing more is needed. If not, erase the whole disk before you sell the computer or give it away |

We never had a copy: snflwr.ai runs on your own computer and sends us nothing. If you wrote to
us for help, ask us to delete those emails.

## Take the certificate off each device

Only for a home server. Each phone, tablet or laptop that you set up trusts a certificate called
**snflwr.ai Home**. It works only for addresses in a home network, and the key that belongs to
it was deleted with the server. Take it off anyway:

- **iPhone and iPad:** Settings, General, VPN & Device Management, **snflwr.ai Home**, Remove
  Profile.
- **Android:** open Settings, search for **user certificates** or **trusted credentials**, open the
  **User** tab, tap **snflwr.ai Home** and remove it. The names differ between makers.
- **Chromebook:** in Chrome, Settings, Privacy and security, Security, Manage certificates. Find
  **snflwr.ai Home** and delete it.
- **Windows:** press the Windows key, type `certmgr.msc` and press Enter. Open Trusted Root
  Certification Authorities, Certificates, and delete **snflwr.ai Home**.
- **Mac:** open Keychain Access, search for **snflwr.ai Home** and delete it.
- **Firefox on any computer:** Settings, Privacy & Security, Certificates, View Certificates,
  Authorities, **snflwr.ai Home**, Delete or Distrust.
