---
title: How Long Data Is Kept
---

# How long data is kept

A nightly job deletes data about children when its time is over. Nothing it deletes can
be brought back, except from a backup.

## Periods

| What | Deleted | Setting (days) |
|---|---|---|
| Messages that snflwr.ai saved | 180 days after they were written | fixed |
| Messages that a safety check has not read yet | as soon as it has read them, after 180 days at the latest | fixed |
| Alert emails that could not be sent yet, without the child's words | as soon as they were sent, after 7 days at the latest | fixed |
| Children's chats on the chat page | 180 days after their last use | fixed |
| Safety records and alerts, resolved | 90 days after they were resolved | `SAFETY_LOG_RETENTION_DAYS` |
| Safety records and alerts that nobody resolved | after 365 days, **30 days after a warning at the earliest** | `OPEN_INCIDENT_RETENTION_DAYS` |
| Reports of messages blocked by mistake | after 180 days | `FALSE_POSITIVE_RETENTION_DAYS` |
| Study Vault notes | 365 days after their last change, **30 days after a warning at the earliest** | `STUDY_NOTE_RETENTION_DAYS` |
| Profiles of children under 13 whose parent doesn't consent | 30 days after the consent email | `CONSENT_WAIT_DAYS` |
| When children were online, and the learning activity that parents see | 180 days after the session was last used | `SESSION_RETENTION_DAYS` |
| Recorded errors | 90 days after they last happened | `ERROR_RETENTION_DAYS` |
| Log of who did what in snflwr.ai | after 365 days | `AUDIT_LOG_RETENTION_DAYS` |
| Log files | after 30 days | `LOG_FILE_RETENTION_DAYS` |
| Backups | after 30 days | `BACKUP_RETENTION_DAYS`, `OFFHOST_RETENTION_DAYS` |

Set a period in `.env.home`, `.env.production`, `.env` or `enterprise/k8s/configmap.yaml`,
and restart. A value that is too small or not a number stops the start, with the name of
the setting. The consent email tells parents the periods you set, so keep your privacy
policy in step with them.

## Messages that wait for a safety check

A model reads every message for signs that a child needs help. When the computer is busy
or the model is down, the message is kept until it has been read, also after a restart.
It is encrypted. That goes for every message, whatever it says, and dashboards don't show
which messages are waiting. Messages that may be about a child's own life are saved for the
parent only after they have been read.

They go at once when the child is deleted. Without a parent's consent, they are not read.

## Warnings

Before a safety record that nobody resolved, a study note or a profile without consent is
deleted, the parent sees the date on the Overview page of the dashboard. When email is
on and the parent wants email, they also get one, and the 30 days start when it goes out.
An email that can't be sent is tried again every day. The date on the dashboard stands
in any case.

- **A safety record:** press **Resolve** on the Safety page. It then stays for the period of
  resolved records.
- **A study note:** change it, or copy what you want to keep.
- **A profile without consent:** give consent. Asking for the consent email again starts the
  30 days again. The link in the email works for 7 days.

Safety records that belong to no child any more are announced to the operator instead.

Profiles that a school imported with its own consent record are not deleted this way.
The parent's account stays until somebody deletes it (see below).

## Deleting a child at once

**Delete All Data** in the parent dashboard, and deleting a child or a family in the admin
dashboard, remove the profile, chats, notes, safety records, alerts, statistics and the
child's account on the chat page. If the chat page or the notes folder can't be reached,
snflwr.ai tries again until it works.

## Deleting a parent's account

Parents delete their own account in the parent dashboard, under **Settings > Delete
Account**. It asks for the password, names every child in the account, and offers each
child's data as a download first. Then the account and everything about its children go
at once, as described above, and all devices are signed out. When email is on, the parent
gets a confirmation. An administrator can do the same in the admin dashboard.

- **Administrators** can't delete their own account in snflwr.ai, because nobody could run
  it afterwards. At home, that includes the parent who installed it. They can still use
  **Delete All Data** for each child.
- **Students that a school imported for itself** belong to the school's administrator. They
  stay when a parent leaves.
- **A child who is an administrator of the chat page** stops the deletion, because the chat
  page may refuse to remove that child. Nothing is deleted until the operator changes it.

## Removing everything

[Removing snflwr.ai](REMOVING.md) has the steps for the whole install.

## What is left after a deletion

- the log of who did what, which holds identification numbers and no names, for up to a year
- log files, for up to about 30 days
- backups, until they expire. Restoring one brings the data back: delete it again

## What is not deleted by age

- Chats of adults on the chat page.
- Accounts and profiles in use. Deactivating a profile deletes nothing.
- The total numbers of sessions and questions on a child's profile. They go with the profile.
- Pages that somebody made in SilverBullet outside a child's own folder.
- The marks that keep a chat with a report of harm at home out of what parents see. They
  hold none of the chat's words, and stay as long as the child's profile.

## When it runs

| Install | When |
|---|---|
| Home, with `deploy.sh` | every night at `BACKUP_HOUR` (03:00), after the backup |
| School and Kubernetes | every day, by the Celery worker |
| `start_snflwr.sh`, `start_snflwr.ps1`, `START_SNFLWR.bat` | while snflwr.ai is running: five minutes after the start, and once a day from then on |

The last kind makes a backup before it deletes anything, on the same disk: see
[Installs without Docker](DR_RUNBOOK.md#installs-that-start-with-start_snflwr) for how to
keep one somewhere else. Its `logs/api.log` is emptied at every start, so restart it at least once
a month. `MAINTENANCE_IN_API` turns these jobs on or off when neither the start script
nor Docker sets it. Without it, they run when Redis is off.

If a job fails, the operator gets an email, and it is tried again the next day.

## See what would be deleted

This only counts:

```bash
# Docker
docker exec -u snflwr snflwr-api python -m utils.data_retention_cli cleanup --dry-run
# Without Docker, in the snflwr.ai folder with its Python environment active
python -m utils.data_retention_cli cleanup --dry-run
```

It doesn't count notes, profiles without consent, the chat page or log files.
