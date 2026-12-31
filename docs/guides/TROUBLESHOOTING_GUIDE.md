---
---

# Troubleshooting

Find what you see, and do what is next to it. If data may have got out, go to
[Incident Response](../deployment/INCIDENT_RESPONSE_RUNBOOK.md) instead.

- [Look here first](#look-here-first)
- [Installing and starting](#installing-and-starting)
- [Signing in](#signing-in)
- [The chat](#the-chat)
- [Emails and alerts](#emails-and-alerts)
- [Other devices at home](#other-devices-at-home)
- [Asking for help](#asking-for-help)

---

## Look Here First

The **admin page** says what doesn't work and why: the tutor, the safety checks, email, the backup.
It is at `http://localhost:39150/admin`, or at `/admin` of your school's address.

| Install | Log | Errors only |
|---|---|---|
| One computer (`start_snflwr`) | `logs/api.log` in the snflwr.ai folder | `SnflwrAI/logs/errors.log` in your home folder |
| Home server (`deploy.sh`) | `./deploy.sh --logs` | `docker exec snflwr-api tail /app/logs/errors.log` |
| School | `docker logs --tail 100 snflwr-api` | the same as for a home server |

---

## Installing and Starting

| What you see | What to do |
|---|---|
| `Python ... is not installed`, `Docker ... not found` or `not installed` | Run the installer again: `./setup.sh`, or `.\setup.bat` on Windows. It installs what is missing or gives the address |
| `Docker daemon is not running`, `Docker Desktop is not running` | Start Docker Desktop and wait until it says that it is running. On Linux: `sudo systemctl start docker` |
| `permission denied` with Docker on Linux | `sudo usermod -aG docker $USER`, then sign out of the computer and in again |
| `snflwr.ai needs port ..., but ... uses it` | Close the program it names. With `deploy.sh` you can also choose another port: `./deploy.sh --port 3005` |
| `API server failed to start`, `The server doesn't start` | The last lines of `logs/api.log` name the reason |
| `The tutor needs an NVIDIA graphics card` | This computer can't run the tutor, and no Mac can: [Hardware Guide](HARDWARE_OPTIMIZATION_GUIDE.md). If the card is there, install its newest driver from NVIDIA and restart the computer |
| `The Python packages could not be installed` | Look at the internet connection and the free disk space, and start again |
| `There is data of an earlier install here` | Copy the `.env` of the earlier install into the snflwr.ai folder and run the installer again. Only that file opens the data |
| `INTERNAL_API_KEY`, `JWT_SECRET_KEY` or another setting is missing | One computer: start with `start_snflwr`, which adds missing keys. School: compare `.env.production` with `.env.production.example` |
| `MASTER_KEY_PASSPHRASE is missing` | Put the saved `.env` or `.env.home` back. **Don't make up a new value**: only the old one opens your data |
| A model can't be downloaded | Look at the internet connection and at the free space, about 60 GB. Start again, and it goes on where it stopped |
| Windows doesn't run `start_snflwr.ps1` | Use `.\START_SNFLWR.bat`, or double-click it |

---

## Signing In

| What you see | What to do |
|---|---|
| Forgot the password of the dashboard | **Forgot password?** on the sign-in page. It needs [email](SMTP_SETUP_GUIDE.md) |
| Forgot it, and email isn't set up | Set up email, for example with `./start_snflwr.sh --setup-email`, then use **Forgot password?** |
| Too many attempts | Wait half an hour |
| A child forgot their password | Parent dashboard, **Children**: make a new one |
| Nobody ever made the owner account | One computer: start again, and it asks. Home server: `./deploy.sh`. School: [First Administrator](ADMIN_BOOTSTRAP.md) |
| You have to sign in to the chat page once more | This happens after some updates and is no fault |

---

## The Chat

| What you see | What to do |
|---|---|
| No model to choose, or a message that the tutor can't answer now | The admin page gives the reason. The usual one is a graphics card with too little memory: the tutor needs [24 GB](HARDWARE_OPTIMIZATION_GUIDE.md) |
| The child can't chat at all | A child under 13 needs a parent's consent first: parent dashboard, **Children**. Also look for a daily limit that is used up |
| "Ask me again in a moment" | One graphics card answers one child at a time: [How many children at once](../deployment/SCALING_GUIDE.md#how-many-children-at-once) |
| Every reply takes minutes | The tutor runs on the processor. `nvidia-smi` shows whether the card is used. Close games and other programs that use it, and start snflwr.ai again |
| The first question after a start is slow | The models are still loading. That takes a minute or two |
| Ordinary schoolwork is refused | Dashboard, **Safety**: press **False Positive** at the message. Sex, dating and puberty are [never answered](../compliance/AGE_16_POLICY.md) |
| Everything is refused | The safety model doesn't run. The two safety models need about 15 GB of memory (RAM). Close other programs or add memory |

Never add another model, connection or key to the chat page to get an answer. Chats through it would
skip the safety checks.

---

## Emails and Alerts

[Email Setup](SMTP_SETUP_GUIDE.md#if-it-doesnt-work) has the messages and what to do about each. An
alert that couldn't be sent is tried again for a week, and it is on the parent dashboard at once.

A link in an email opens only on the computer that runs snflwr.ai? That is how the install for one
computer works. Open the email there, or use the [home server](HOME_NETWORK_ACCESS.md).

---

## Other Devices at Home

Only the home server (`./deploy.sh`) can be used from phones and tablets.
[Using snflwr.ai from Other Devices](HOME_NETWORK_ACCESS.md) says how to set each one up, and what to
do when the computer's address changes or a certificate isn't accepted.

---

## Asking for Help

On the first page of the admin dashboard, press **Make a Support Report**. It holds the version, what
works, and where errors happened, without names or a child's words. Write at the top what you did and
what you saw, read it, and send it yourself. snflwr.ai sends it nowhere. Without the page:
[Making a Support Report](SUPPORT_REPORT.md).

**If you are asked for lines of a log, take out names and anything a child wrote.** Never send
`.env`, `.env.home`, `.env.production`, a backup or the database.

Report a hole in the security as [SECURITY.md](https://github.com/jontyler21/snflwr.ai/blob/main/SECURITY.md)
says, not in a public issue.
