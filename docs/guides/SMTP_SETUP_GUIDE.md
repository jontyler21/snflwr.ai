---
---

# Email Setup Guide

snflwr.ai sends its emails through a mail account that you give it. It needs one for:

- alerts to parents when a child may be at risk
- the message to the adult outside the family, or to the school's counselor
- the consent of parents of children under 13, who can't chat without it
- codes that confirm an address, new passwords, and notes about faults

## Set it up

| Install | Command |
|---|---|
| One computer | `./start_snflwr.sh --setup-email`, on Windows `.\START_SNFLWR.bat --setup-email` |
| Home server | `./deploy.sh --setup-email` |
| School | `python3 scripts/setup_production.py` asks for it. To change it later, edit `.env.production`, see [below](#the-settings), and run the start command again |

At home the command asks for the address and the password, sends you a test email, and saves the settings only if the mail server took it. Look into the mailbox, and into the spam folder, to see that it arrived.

At a school, check the settings after the start:

```bash
docker exec -u snflwr snflwr-api python scripts/validate_env.py --test-smtp
```

## Which mail account

**At home, use an account that nobody in the family reads**, such as a new free Gmail address. If a child says that somebody at home hurts them, the adult outside the home gets an email, and the parents don't hear of it. Mail providers keep a copy of what an account sends, and answers go back to it. Your own address is asked for separately.

**You need an app password**, not the password that you sign in with. Most providers show the page for it only after you turn on two-step verification.

| Provider | Server | Port | Notes |
|---|---|---|---|
| Gmail | `smtp.gmail.com` | 587 | [Make an app password](https://myaccount.google.com/apppasswords). A school or work account needs its administrator to allow them |
| iCloud Mail | `smtp.mail.me.com` | 587 | Make an app-specific password at [account.apple.com](https://account.apple.com) |
| Yahoo Mail | `smtp.mail.yahoo.com` | 587 | Make one under [Account security](https://login.yahoo.com/account/security) |
| Outlook.com, Hotmail | none | | **Doesn't work.** Personal Microsoft accounts no longer take a password from a program |
| Microsoft 365 | `smtp.office365.com` | 587 | **Don't start with it.** Microsoft is [turning password sign-in off](https://techcommunity.microsoft.com/blog/exchange/reminder-smtp-auth-basic-authentication-will-be-disabled-by-default-soon/4583078) for sending, from the end of January 2027. If you use it today, move to another service |
| SendGrid | `smtp.sendgrid.net` | 587 | The user name is the word `apikey`, the password an API key with the permission Mail Send. Verify the sender address there. It has had [no free plan](https://www.twilio.com/en-us/changelog/sendgrid-free-plan) since 2025 |
| Any other | ask the provider | 587 or 465 | |

For a school, use a sending service or your own mail server, with an address on the school's domain. Set up SPF, DKIM and DMARC for the domain as the service describes, so that the emails don't land in spam. A free personal account allows only a few hundred emails a day.

## The settings

They are in `.env` (one computer), `.env.home` (home server) or `.env.production` (school):

```bash
SMTP_ENABLED=true
SMTP_HOST=smtp.example.org
SMTP_PORT=587
SMTP_USERNAME=snflwr@example.org
SMTP_PASSWORD='the app password'
SMTP_FROM_EMAIL=snflwr@example.org
SMTP_FROM_NAME='snflwr.ai Safety Monitor'
SMTP_USE_TLS=true
```

- Port 587 begins unencrypted and `SMTP_USE_TLS` turns encryption on. Port 465 is encrypted from the start, which snflwr.ai knows from the number. For another port that is encrypted from the start, add `SMTP_USE_SSL=true`.
- Put single quotes around a value with `$`, `#` or spaces.
- `ADMIN_EMAIL` gets the notes about faults, such as a failed backup.
- `BASE_URL` is the address in the links. With the install for one computer it is `http://localhost:39150`, so **the links open only on that computer**, not on a phone. The home server and the school version use an address that works on other devices.

## The mail server's certificate

Emails name a child, so nothing is sent through a server whose certificate has expired, is self-signed or belongs to another name. snflwr.ai tries the mail server every 15 minutes without sending anything. While it can't be used, the parent dashboard and the admin page say so and give the reason: the certificate, the sign-in or the connection.

## When an email can't be sent

An alert that the mail server doesn't take is kept, encrypted, and tried again for a week, also after a restart. An email that goes out late says so. The alert is on the parent dashboard at once in any case.

A mail server that takes an email can still lose it or put it into spam, and snflwr.ai can't see that. So send yourself a test alert after the setup, as the [Quick Start](QUICKSTART.md#4-add-a-child) describes, and mark the first emails as "not spam".

## If it doesn't work

| Message | What to do |
|---|---|
| The sign-in was refused | Use an app password. For SendGrid the user name is `apikey` |
| The connection failed or timed out | Look at the server name and port. Some networks block 587: try 465 |
| The certificate can't be trusted | The name in `SMTP_HOST` must be the one in the certificate. An antivirus program that reads emails can also be the cause |
| The sender was refused | `SMTP_FROM_EMAIL` must be an address that the account may send from |
| No email arrives, and no fault is shown | Look into spam, and ask the mail provider what became of it |

The reason is also in the log: `logs/api.log`, `./deploy.sh --logs` or `docker logs snflwr-api`.
