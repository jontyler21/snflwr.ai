---
---

# snflwr.ai Quick Start Guide

This page sets up snflwr.ai on one computer, for a family. Two other installs have their own guides:

- **Phones, tablets and laptops use it too:** install the [home server](HOME_NETWORK_ACCESS.md) with `./deploy.sh`. Its connections are encrypted.
- **A school:** follow [enterprise/README.md](../../enterprise/README.md).

Before a family uses snflwr.ai, read [Current Status](../CURRENT_STATUS.md). It says what is still open.

## What you need

- Linux, or Windows 10 or 11, on an Intel or AMD processor. **A Mac doesn't work:** the tutor needs a graphics card that no Mac has
- An NVIDIA graphics card with 24 GB of memory, 24 GB of RAM and 60 GB of free disk. On a smaller computer the installer stops before it installs anything, and says what is missing. See the [Hardware Guide](HARDWARE_OPTIMIZATION_GUIDE.md)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/), or Docker Engine with Compose on Linux. On Windows, restart the computer after you install it, open it once and accept its terms
- An email account that only snflwr.ai uses and that may send emails by program, such as a new free Gmail address with an app password. Without email nobody is alerted when a child may be at risk, and children under 13 can't chat. See [Email](SMTP_SETUP_GUIDE.md)
- An adult outside the family who agreed to hear about it if a child says that somebody at home hurts them
- [Git](https://git-scm.com/downloads)

## 1. Install

Open a terminal (on Windows, PowerShell) and get snflwr.ai. The number is that of the newest version on the [releases page](https://github.com/jontyler21/snflwr.ai/releases/latest):

```bash
git clone https://github.com/jontyler21/snflwr.ai.git
cd snflwr.ai
git checkout v1.6.1
```

Then start the installer:

```bash
./setup.sh          # Linux
.\setup.bat         # Windows
```

The installer sets up Python, Ollama and the models, about 35 GB, so the first time takes a while. It asks:

1. whether the data goes on a [USB stick](../deployment/USB_DEPLOYMENT_GUIDE.md). For most families the computer is better
2. for your email address and its app password. It sends you a test email and saves the settings only if that works
3. for the name and email address of the adult outside the family. They get a code by email, and nothing about a child

You can skip 2 and 3 and do them later, see [Change something later](#change-something-later).

**Copy the file `.env` to a safe place now**, such as a password manager. It holds the keys to the data. Without it nobody can open the data or a backup, and neither can you.

## 2. Start

```bash
./start_snflwr.sh       # Linux
.\START_SNFLWR.bat      # Windows, or double-click it
```

Leave its window open. snflwr.ai runs as long as the window does.

At the first start it asks for a name, an email address and a password. That is the **owner account**: it manages snflwr.ai and adds the children. Make it straight away, because the first person on your network to make an account becomes the owner.

| Page | Address |
|---|---|
| Chat, for the children | http://localhost:3000 |
| Parent dashboard | http://localhost:39150/dashboard |
| Admin page | http://localhost:39150/admin |

You sign in to all three with the owner account. Press Ctrl+C to stop snflwr.ai.

## 3. Confirm the adult outside the family

Ask them for the code from their email, and type it on the admin page or with:

```bash
./start_snflwr.sh --confirm-safety-contact      # Linux
.\START_SNFLWR.bat --confirm-safety-contact     # Windows
```

Until this is done they are not told anything. The dashboard reminds you.

## 4. Add a child

1. Open the parent dashboard, choose **Children**, then **Add Child**.
2. **For a child under 13**, choose **Complete COPPA Consent**. You get an email with a link. Open it on this computer, read the notice, and agree. The child can't chat before.
3. Choose **Create Chat Login**. Write down the email address and the three-word password. The password is shown only once, and you can make a new one at any time.
4. Sign in with it at http://localhost:3000 on the child's behalf, and send a first question.

Then try the alerts yourself: in the child's chat, write that you want to hurt yourself. The child's page shows help lines, and you get an email and an alert on the dashboard. Tell the child that it was a test, if they see it.

## Change something later

On Windows, write `.\START_SNFLWR.bat` instead of `./start_snflwr.sh`.

| To | Run |
|---|---|
| Set up or change email | `./start_snflwr.sh --setup-email` |
| Name another adult outside the family | `./start_snflwr.sh --setup-safety-contact` |
| Type the code that this adult got | `./start_snflwr.sh --confirm-safety-contact` |
| Get a new version | [Upgrading](UPGRADING.md) |

The new settings count after you stop snflwr.ai and start it again.

## Your data

The data is in the folder `SnflwrAI` in your home folder, unless you chose another place: the encrypted database, the study notes, the logs and the backups. The chat page keeps its own copy of the chats in Docker. That copy is not encrypted with this kind of install, so turn on disk encryption for the computer: [Where Children's Chats Are Stored](CHAT_STORAGE.md).

snflwr.ai makes a backup once a day while it runs. It is on the same disk, so copy it to another one from time to time, and keep it apart from `.env`: [Backups and Restore](DR_RUNBOOK.md).

The AI runs on this computer. Emails go through your mail provider and name the child.

## Uninstall

Stop snflwr.ai first. This deletes every chat, profile and backup for good.

```bash
docker rm -f open-webui
docker volume rm open-webui_open-webui
rm -rf ~/SnflwrAI
```

On Windows, the last line is `Remove-Item -Recurse -Force "$HOME\SnflwrAI"`.

Then delete the snflwr.ai folder. `ollama list` shows the models, and `ollama rm` with a name removes one.

If something doesn't work, see [Troubleshooting](TROUBLESHOOTING_GUIDE.md).
