---
title: Security Controls
---

# Security controls

What snflwr.ai does to protect data about children, and where each control ends. It
describes the software. It is not an audit, a certificate or a legal review: see
[Current Status](../CURRENT_STATUS.md). To report a security problem, see
[Reporting a vulnerability](#reporting-a-vulnerability).

**Last updated:** 2026-12-24

---

## 1. Encryption

### The database

| Install | Encryption of the whole database |
|---|---|
| Home (SQLite) | SQLCipher, AES-256, when `DB_ENCRYPTION_ENABLED=true`. `./deploy.sh` and `install.py` turn it on |
| School (PostgreSQL) | None by snflwr.ai. Use an encrypted disk |

### Single fields

On both databases, snflwr.ai also encrypts some fields by themselves, with Fernet
(AES-128 in CBC mode, with an HMAC-SHA256 check): children's names and birthdates, account
email addresses, saved chat messages, and the parts of a safety record that hold words.

| Part of a safety record | Encrypted by itself |
|---|---|
| Excerpt of the message, at most 500 characters (`content_snippet`) | yes |
| Details of the check (`metadata`) | yes |
| Notes on how it was resolved (`resolution_notes`) | yes |
| Kind, severity, time, child's profile number, whether it is resolved | **no** |

At a school, somebody who can read the database's files or a copy of them therefore sees
that a profile had, for example, a severe record at a certain time, but not what the child
wrote. Disk encryption covers that.

### What is not encrypted

- Study Vault notes are Markdown files on the server's disk.
- The chat page keeps its own copy of every chat, which is encrypted only on home installs
  made with `deploy.sh`: see [Where Children's Chats Are Stored](../guides/CHAT_STORAGE.md).
- Log files. They are written without names, email addresses and messages, but show when
  something happened.

Use an encrypted disk on every server.

### The key for single fields

- It is made at the first start, in `.encryption_key` in the data folder
  (`SNFLWR_DATA_DIR`), or where `MASTER_KEY_FILE` says. Only the server's own user can read
  the file.
- With `MASTER_KEY_PASSPHRASE` set, the key in the file is locked with that passphrase.
  Without it, whoever can read the data folder can read the key.
- **Nothing replaces the key by itself.** snflwr.ai only knows how old it is.
- Without the key, these fields can't be read again. Keep a copy somewhere else.
  For a home install: [Keep a copy of your keys](../guides/HOME_NETWORK_ACCESS.md#keep-a-copy-of-your-keys).

Code: `storage/encryption.py`, `safety/incident_logger/`.

---

## 2. Accounts and sign-in

- **Passwords** are stored only as Argon2id hashes, each with its own random salt. If the
  Argon2 library is missing, PBKDF2-HMAC-SHA256 is used.
- **A password needs** at least 8 characters, with an upper-case letter, a lower-case letter, a
  number and a special character.
- **A sign-in lasts 24 hours**, whether it is used or not. The server stores only a hash of
  the session token. There is no shorter limit for an idle browser.
- **After 5 wrong passwords** an account is locked for 30 minutes.
- **Forms** are protected against requests from other websites (CSRF).

A parent's account opens only that parent's children. An administrator's account can open
every student's records: see [Who Can See a Child's Data](PARENT_DASHBOARD_SECURITY.md).

Code: `core/authentication.py`, `core/auth_password.py`, `api/middleware/`.

---

## 3. How long data is kept

A daily job deletes data about children when its time is over. [How Long Data Is
Kept](../guides/DATA_RETENTION.md) lists every period with its setting, the warnings
parents get first, what is left after a deletion, and when the job runs on each kind of
install.

**Delete All Data** in the parent dashboard deletes a child's data at once.
**Settings > Delete Account** deletes the parent's account with all its children, after
asking for the password again. Only a backup could bring either back.

Code: `tasks/background_tasks.py` (the jobs), `core/retention.py` (periods that need a
warning), `core/child_deletion.py` (deleting a child at once),
`api/routes/account_deletion.py` (a parent deletes the account).

---

## 4. Checks on what children write and read

Every message and every answer passes several checks. If one of them fails to run, the
message is blocked. [Request Flow and Safety Pipeline](../architecture/REQUEST_FLOW_AND_SAFETY.md)
describes them, and [Safety Limitations](../safety/SAFETY_LIMITATIONS.md) says what they
miss.

A major or critical finding alerts the parent, except some reports of harm (Safety
Limitations, section 6). A minor one is only recorded. Alerts are on the dashboard, and
also go out by email once email is set up.

---

## 5. Log of who did what

The API writes to the `audit_log` table when somebody opens, exports, changes or deletes a
child's profile, chats or alerts, when the cleanup deletes something, and when a safety
alert is emailed.

- Sign-ins, wrong passwords and locked accounts are **not** in this table.
- It is an ordinary table. Whoever runs the server can change it, and nothing would show that.
- Entries are kept for 365 days (`AUDIT_LOG_RETENTION_DAYS`).

```sql
SELECT * FROM audit_log
WHERE event_type = 'data_retention'
ORDER BY timestamp DESC
LIMIT 100;
```

---

## 6. Privacy laws

### What supports COPPA

- A child under 13 can't use the tutor until a parent consents by email. No consent is
  asked for a student of 13 or over. See
  [Parental Consent](COPPA_CONSENT_MECHANISM.md).
- Old data is deleted on a schedule (section 3).
- A parent can export and delete a child's data, and withdraw consent.

### What supports FERPA

- A parent's account opens only that parent's children.
- The API records who opens, exports or changes a student's records (section 5).

### Where data goes

The AI models run on your own server. Data leaves it only through services that the
operator turns on:

- **Email**: consent requests and alerts carry the child's name through your mail provider.
- **Web search, off-site backup, error reporting and remote inference**: each is optional.

---

## 7. Before children use it

- [ ] The data folder's key and `DB_ENCRYPTION_KEY` have a copy somewhere else
- [ ] The server's disk is encrypted
- [ ] A backup was made and restored once
- [ ] The daily cleanup has run
- [ ] A test alert arrived by email
- [ ] An unsafe test message was blocked

This only counts, and shows the periods in use:

```bash
python -m utils.data_retention_cli status             # periods and volumes
python -m utils.data_retention_cli cleanup --dry-run  # counts, deletes nothing
```

---

## 8. If data may have got out

[Incident Response Runbook](../deployment/INCIDENT_RESPONSE_RUNBOOK.md) has the steps.
Which authorities, schools and families have to be told, and how soon, depends on where you
are. Ask a lawyer.

---

## Reporting a vulnerability

Email **security@snflwr.ai**. Don't open a public issue.
[SECURITY.md](https://github.com/jontyler21/snflwr.ai/blob/main/SECURITY.md) says what to
write and what happens next.
