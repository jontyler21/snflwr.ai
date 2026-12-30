---
---

# Using snflwr.ai from other devices at home

For homes that install snflwr.ai with `./deploy.sh`, so that phones, tablets and other
computers can use it. Before a family uses it, read [Current Status](../CURRENT_STATUS.md).

## Install

You need:

- a computer that stays on while snflwr.ai is used, with Linux, or with Windows and
  [WSL](https://learn.microsoft.com/windows/wsl/install), and an NVIDIA graphics card with
  24 GB of memory. The [Hardware Guide](HARDWARE_OPTIMIZATION_GUIDE.md) says what works on
  other computers
- [Docker Desktop](https://www.docker.com/products/docker-desktop/), or Docker Engine with
  Compose on Linux. Start it first
- an email account that only snflwr.ai uses, with an
  [app password](SMTP_SETUP_GUIDE.md#which-mail-account)
- an adult outside the family who agreed to hear about it if a child says that somebody at
  home hurts them
- [Git](https://git-scm.com/downloads)

Open a terminal and get snflwr.ai. The number is that of the newest version on the
[releases page](https://github.com/jontyler21/snflwr.ai/releases/latest):

```bash
git clone https://github.com/jontyler21/snflwr.ai.git
cd snflwr.ai
git checkout v1.6.1
./deploy.sh
```

It asks for the email account, the adult outside the family and the owner account, and
downloads about 35 GB the first time. When it says "snflwr.ai is running!", ask the adult
for the code from their email, and type it with `./deploy.sh --confirm-safety-contact`.

If you stop it before that, run it again. It goes on from there.

## Addresses

`./deploy.sh` prints the exact addresses when it finishes. With `192.168.1.50`
as the address of the computer that runs snflwr.ai, they are:

| From | Chat | Parent dashboard | Admin page |
|------|------|------------------|------------|
| That computer | `http://localhost:3000` | `http://localhost:39150/dashboard` | `http://localhost:39150/admin` |
| Any other device | `https://192.168.1.50:3443` | `https://192.168.1.50:3444` | `https://192.168.1.50:3444/admin` |

Traffic to other devices is encrypted, so nobody else on the Wi-Fi can read a
chat or a password.

## Set up each device once

Open `http://192.168.1.50:3080` on the phone, tablet or laptop and follow the
steps shown for it. They install a certificate that was made on your own
computer. Until it is installed, the browser shows a warning.

- The certificate can only vouch for home network addresses. It cannot be used
  to imitate a bank, a school or any other website.
- To be sure you have the right one, compare the fingerprint on the page with
  the one `./deploy.sh` prints.
- It lasts ten years. It stays the same when you update snflwr.ai or when the
  computer's address changes.

A device managed by a school or an employer may not let you install a
certificate. We have not tested managed devices. See
[Devices that cannot install the certificate](#devices-that-cannot-install-the-certificate).

## The owner account

The first account made in chat owns the install, so `./deploy.sh` asks you to
create it before it lets any other device connect. The same email and password
open the parent dashboard and the admin page. Nobody can sign up on their own;
the owner adds other parents on the admin page.

If `./deploy.sh` ran without a terminal, other devices stay blocked until you run
it again and create the account.

## Add a child

In the parent dashboard, choose **Children**, then **Add Child**. For a child under 13,
first confirm your consent with the link that you get by email, and then choose **Create
Chat Login** on the same page. You get the child's chat login: the address, a sign-in
name such as `maya@snflwr.local`, and a password made of three words. Write it down,
because the password is shown only once. **New Chat Password** on the same page makes
another one and signs the child out on every device. The card says so if a device could not be signed out, which
happens when snflwr.ai was started with `start_snflwr` instead of `deploy.sh`.

For a young child, sign in for them. The device stays signed in for about four
weeks.

If the dashboard says that the person who runs snflwr.ai has to sign in first, the
owner opens the admin page and signs in. This is needed again when the owner has
not signed in there or to the dashboard for four weeks.

## Daily time limit

Each child has a limit of 120 minutes a day, which you can change under
**Children**, **Edit**. It counts the time a child spends chatting and starts again
at midnight. `./deploy.sh` takes the time zone from the computer. To set another
one, add it to `.env.home` and run `./deploy.sh` again:

```bash
SNFLWR_TIMEZONE=America/New_York
```

A child can set a shorter limit for themselves in the chat: [Students' Own Settings](STUDENT_SETTINGS.md).

## Email alerts

Without email, nobody is told when a child writes something that needs attention,
and children under 13 cannot chat, because a parent confirms consent by email.
To set it up, or to change it:

```bash
./deploy.sh --setup-email
```

Use an account that nobody in the family reads. Emails to the adult outside the home are
meant for them alone, and email providers keep copies of what an account sends. Alerts to
you go to the address of your own account in snflwr.ai.

Links in the emails open only on your home network, and only on a device that has been set
up. An alert says what to do without the link, so you can act on it anywhere.

It has presets for Gmail, iCloud and Yahoo and also takes any other mail server.
It sends you a test email and saves the settings only if that works. The mail
provider needs an app password, not your normal one. Personal Outlook and Hotmail
accounts no longer accept password sign-in, so they cannot be used.

The mail server needs a certificate that other programs accept too. Nothing is sent
through a server whose certificate has expired, is self-signed or names another server.
snflwr.ai tries the mail server every 15 minutes without sending an email. While it can't
be used, the parent dashboard and the admin page say so and give the reason.

## The notes editor

You can read, add and delete the notes that the tutor uses on the **Study Vault** page of
the parent dashboard. To write longer ones, there is also an editor, SilverBullet. It opens
only on the computer that runs snflwr.ai, at `http://localhost:3001`, and asks for a name
and a password. `./deploy.sh` made them. They are in `.env.home`:

```bash
VAULT_AUTH_USER=parent:the-password
```

Whoever has them can read and change the notes of all your children. To change the password,
edit that line and run `./deploy.sh` again.

## Keep a copy of your keys

Copy `.env.home` to somewhere other than the computer that runs snflwr.ai, such
as a USB stick you keep safe. It holds `DB_ENCRYPTION_KEY` and
`MASTER_KEY_PASSPHRASE`. Restoring a backup on another computer needs both, and
backups contain neither. It also opens the backups of chats and Study Vault notes.
Anyone who has the file and a backup can read
everything, so do not store the two together.

## If something changes

**The computer's address changed.** Run `./deploy.sh` again. It finds the new
address and updates the links in emails. The certificate stays valid. Reserving
the address in your router's settings stops this from happening again.

**The wrong address was found**, for example with a VPN, several network cards or
Windows Subsystem for Linux. Set the right one in `.env.home` and run
`./deploy.sh` again:

```bash
HOME_HOST=192.168.1.50
```

**A port is in use.** Set `GATEWAY_CHAT_PORT`, `GATEWAY_DASHBOARD_PORT`,
`GATEWAY_SETUP_PORT` or `API_HOST_PORT` in `.env.home`.

## Devices that cannot install the certificate

You can turn the unencrypted chat address back on for every device:

```bash
# in .env.home
WEBUI_BIND=0.0.0.0
```

Run `./deploy.sh` again, then open `http://192.168.1.50:3000` on the device.
Anyone on your network can then read chats and passwords from devices that use
that address. The dashboard stays encrypted.

## Removing snflwr.ai

`./deploy.sh --remove` takes it off this computer with all data, after it has asked you. Each
device then still has the certificate. [Removing snflwr.ai](REMOVING.md) says how to take it
off, and what else stays somewhere.

## Upgrading from an earlier version

Installs from before HTTPS keep `http://<address>:3000` working, so no device is
cut off. HTTPS is added next to it. Once each device is set up, add
`WEBUI_BIND=127.0.0.1` to `.env.home` and run `./deploy.sh` again to turn the
unencrypted address off. If nobody had created the owner account yet,
`./deploy.sh` turns it off for you.

Open WebUI's own OpenAI connection and its "direct connections" are switched off
by every `./deploy.sh` run. Chats through them would skip the safety checks and
never appear in the parent dashboard. A key saved there is kept but not used.
