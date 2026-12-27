---
---

# Incident Response Runbook

What to do when something goes wrong, in the order to do it. It is written for one person, because
most places that run snflwr.ai have one. For getting data back from a backup, see
[Disaster Recovery](../guides/DR_RUNBOOK.md). For everyday faults, see
[Troubleshooting](../guides/TROUBLESHOOTING_GUIDE.md).

- [First: which of these is it?](#first-which-of-these-is-it)
- [Somebody may have got at the data](#somebody-may-have-got-at-the-data)
- [A key or password got out](#a-key-or-password-got-out)
- [Someone else uses an adult's account](#someone-else-uses-an-adults-account)
- [snflwr.ai doesn't work](#snflwrai-doesnt-work)
- [Parent breach notification by state](#parent-breach-notification-by-state)
- [Telling people](#telling-people)
- [Afterwards](#afterwards)

Fill in now, and keep a copy that doesn't need the server:

| Who | Name | Phone and email |
|---|---|---|
| Runs the server | | |
| Decides for the school or the company | | |
| Safety contact, who hears when a child reports harm | | |
| Lawyer | | |
| Insurance | | |

---

## First: Which of These Is It?

| What happened | Can it wait? |
|---|---|
| A child may be in danger now | **No.** Call 911 or your local emergency number. Everything here comes after that |
| Somebody may have read or copied data | **No.** [Go here](#somebody-may-have-got-at-the-data) |
| A key or password got out, for example into git or an email | **No.** [Go here](#a-key-or-password-got-out) |
| The safety model or the check for signs of harm is down | **No.** Messages that need them are refused or checked later, so children get no answer and a report can wait. [Go here](#snflwrai-doesnt-work) |
| Emails can't be sent | A few hours at most. Alerts about children are waiting |
| The tutor is down or slow | Until morning |

Write down from the first minute what you see, what you do, and when. Tell the people affected early,
even if you only know half: "We are looking into it, and I will write again at 3 PM."

---

## Somebody May Have Got at the Data

### 1. Close the door, and keep the traces

Don't delete, reinstall or restore anything yet. Take the pages off the network and leave the rest
running:

| Install | Stop | Start again |
|---|---|---|
| School | `docker stop snflwr-nginx` | `docker start snflwr-nginx` |
| Home server | `docker stop snflwr-gateway snflwr-frontend snflwr-api` | `./deploy.sh` |
| One computer | Ctrl+C in the window of snflwr.ai | `./start_snflwr.sh` |
| Kubernetes | Take away the ingress: `kubectl -n snflwr-ai get ingress`, save it to a file, delete it | Apply the file |

With `snflwr-nginx` stopped, alerts that are waiting still go out.

### 2. Save what shows what happened

Do this before any restart or update: a container's log goes when the container is made new. On a
school server:

```bash
umask 077; D=~/incident-$(date +%Y%m%d-%H%M); mkdir "$D"
for C in $(docker ps -a --format '{{.Names}}' | grep '^snflwr-'); do
  docker logs --timestamps "$C" > "$D/$C.log" 2>&1
done
docker cp snflwr-api:/app/logs "$D/app-logs"
docker compose --env-file .env.production -f docker/compose/docker-compose.yml \
  exec -u snflwr celery-worker python scripts/backup_database.py backup
```

On a home server the loop and the copy are the same, and this makes the backup:
`docker exec -u snflwr snflwr-backup-cron python scripts/backup_database.py backup`.

snflwr.ai deletes old records once a day ([how long data is kept](../guides/DATA_RETENTION.md)). The
backup keeps what was there. Copy it and the folder to another computer, encrypted: both hold
children's data.

### 3. Find out how far it went

- **System Log** on the admin page: what was done with which account.
- `nginx` log: which addresses asked for what. `errors.log`: see
  [Finding Production Errors](MONITORING_GUIDE.md#finding-production-errors).
- Which children and which adults are affected, in which states, which kinds of data, from when to when.
- Did they get the keys as well? `.env.production` or `.env.home` together with a copy of the data
  opens all of it. Without the keys, names, emails and messages are unreadable. Chats that the chat
  page keeps are [stored apart](../guides/CHAT_STORAGE.md) and may not be.

### 4. Ask a lawyer, and tell the people affected

The time limits run from the day you found it: [by state](#parent-breach-notification-by-state).

### 5. Come back

Close the hole, [change the keys](#a-key-or-password-got-out), sign everybody out, and update to the
newest version. Then open the door again and watch the logs for a few days.

---

## A Key or Password Got Out

1. Change it: the [Secrets guide](../guides/SECRETS_MANAGEMENT_GUIDE.md#changing-a-secret) has the
   steps for each one. For `INTERNAL_API_KEY` there is no break in service.
2. Look at the logs since the day it got out.
3. If it opened children's data, go to
   [Somebody may have got at the data](#somebody-may-have-got-at-the-data).

Deleting it from git or from a message is not enough. Assume that somebody has it.

---

## Someone Else Uses an Adult's Account

1. **Admin page**, **Parents**, **Edit**: untick **Account active**. This signs the account out
   everywhere, and nobody can sign in with it. Nothing is deleted.
2. The children of that account can still chat. If they shouldn't, open **Students**, **Edit**, and
   untick **Profile active** for each.
3. Look in the **System Log** for what was done with the account.
4. Make sure that you are talking to the right person, by phone or face to face and not by the
   email address on the account. Correct the address if it was changed, and turn the account on again.
   They then choose a new password with **Forgot password**.

An administrator's account can't be turned off there. Sign everybody out as in the
[Secrets guide](../guides/SECRETS_MANAGEMENT_GUIDE.md#sign-everybody-out), and choose a new password
at once with **Forgot password**. If the mailbox is taken over too, get that back first.

---

## snflwr.ai Doesn't Work

```bash
docker ps -a --filter name=snflwr --format 'table {{.Names}}\t{{.Status}}'
docker logs --tail 80 snflwr-api
docker exec snflwr-api tail -n 20 /app/logs/errors.log
df -h
```

| What you see | Do |
|---|---|
| `snflwr-api` restarts again and again | The last lines of its log name the reason. After a change of `.env.production` it is usually a missing or wrong value |
| `snflwr-db` isn't healthy | `docker logs snflwr-db`. A full disk is the most common cause. Make room, but never delete anything in the database's volume |
| The safety model or the check for signs of harm is down | `docker logs snflwr-ollama`. Often the memory ran out: both need about 15 GB together. `docker restart snflwr-ollama`, then look at the admin page after five minutes |
| The tutor is down | `docker exec snflwr-ollama nvidia-smi`. If the graphics card isn't there, `docker restart snflwr-ollama` |
| Emails can't be sent | The admin page gives the reason. See [Email Setup](../guides/SMTP_SETUP_GUIDE.md#if-it-doesnt-work). Alerts are kept for a week and go out once it works. Until then, look at **Safety Alerts** on the admin page and phone whoever has to know |
| The database is damaged | Stop, save a copy, and follow [Disaster Recovery](../guides/DR_RUNBOOK.md) |
| It began with an update | Go back as [Upgrading](../guides/UPGRADING.md) describes. Don't just check out the old version: the database may have changed |

Never switch off a safety check to get the tutor running. If it can't be repaired soon, stop the chat
page and tell the families.

---

## Parent Breach Notification by State

The person or company that owns the data has to tell the people affected. For a school that is
usually the school, and whoever holds the data for it has to tell the school. Neither COPPA nor
FERPA sets a deadline for telling parents about a breach. State laws do. The time runs from the day
the breach is found or confirmed, so write that day down.

| State | Tell the people affected | Tell the state | Source |
|---|---|---|---|
| **California** | Within 30 calendar days of finding it. The notice has a set title and headings | Attorney General, within 15 days of telling them, if more than 500 residents are told | [Civil Code 1798.82](https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=CIV&sectionNum=1798.82), as amended for 2026 |
| **Florida** | Within 30 days | Department of Legal Affairs, within 30 days, from 500 people | [Statutes 501.171](http://www.leg.state.fl.us/statutes/index.cfm?App_mode=Display_Statute&URL=0500-0599/0501/Sections/0501.171.html) |
| **Texas** | Within 60 days | Attorney General, within 30 days, from 250 residents | [Business & Commerce Code 521.053](https://statutes.capitol.texas.gov/Docs/BC/htm/BC.521.htm) |
| **New York** | Within 30 days of finding it | Attorney General, Department of State and State Police, whatever the number | [General Business Law 899-aa](https://www.nysenate.gov/legislation/laws/GBS/899-AA) |
| **Illinois** | As quickly as possible | Attorney General, if more than 500 residents are told | [815 ILCS 530/10](https://www.ilga.gov/legislation/ilcs/ilcs3.asp?ActID=2702&ChapterID=67) |

Student data at schools has its own rules in many states:

| State | Rule | Source |
|---|---|---|
| **New York** | A vendor tells the school within 7 calendar days, the school tells the state's Chief Privacy Officer within 10 days and the parents within 60 days | [8 NYCRR 121.10](https://www.law.cornell.edu/regulations/new-york/8-NYCRR-121.10) |
| **Illinois** | A vendor tells the school within 30 calendar days, and the school tells the parents within 30 days of hearing it | [105 ILCS 85/15 and 85/27](https://www.ilga.gov/legislation/ilcs/ilcs3.asp?ActID=3806) |

The general laws count only some kinds of data, such as a name together with health information, or
an email address together with a password. What a child writes to the tutor can be health
information. Whether encrypted data counts depends on whether the key was taken too: on a home
server the keys are on the same machine.

> Read on 2026-12-25 (Illinois 530/10 only in extracts). Other states have laws of their own. This is
> guidance for operators, not legal advice: check the current text and ask a lawyer before you send
> anything.

---

## Telling People

> **Never send a parent the records of a child who reported somebody at home.** Before you give chats,
> safety incidents or a list of children to anybody, go through them with the safety contact and a
> lawyer. A record in the wrong hands can put that child in danger. The same goes for an export to a
> school: say which children this is about, and to whom it must not be passed on.

**A school whose students are affected**: phone the person responsible the same day, then write. Name
one person who answers questions, what is known, what isn't yet, and when you write again. If the
school runs snflwr.ai itself, that is the job of whoever runs the server.

**Parents**: the state's law says whether an email is enough. New York asks for consent to electronic
notice first. Keep proof of what was sent, to whom and when. Texts in square brackets are yours to fill
in, and a lawyer should read the letter first:

```
Subject: Notice of a security incident at [school or company]

On [DATE], we discovered [SCOPE — e.g., "that an unauthorized party
accessed the account associated with your email"]. We immediately
[ACTION — e.g., "suspended the affected account and rotated all
credentials"].

Your child's [SPECIFIC DATA TYPE — e.g., "first name and chat
transcripts from [DATE RANGE]"] may have been accessed. [Only what
you have checked: what was not accessed.]

[Only if it is done: We have notified AUTHORITY on DATE.]

Steps we are taking:
- [Action 1]
- [Action 2]

Steps you can take:
- Change the password on your snflwr.ai account at [URL].
- Monitor your child's school accounts for unusual activity.
- Contact us at [PHONE / EMAIL] with any questions.

[Operator name + role + contact]
[Mailing address]
```

California wants the title "Notice of Data Breach" and the headings "What Happened?", "What
Information Was Involved?", "What We Are Doing", "What You Can Do" and "For More Information".

**Everybody else, while it isn't working**

```
snflwr.ai isn't working since [time]. We know why: [one sentence]. / We are looking for the cause.
Children can't use it until then. I will write again at [time].
```

Let a lawyer answer when somebody threatens to sue, when an authority or a reporter asks, or when more
than one state is involved.

---

## Afterwards

Within a week, write down in one page: what happened, when it began, when you noticed, who was
affected, what stopped it, and what will keep it from happening again. Note who does that and by when.
Keep the page and the saved logs as long as your lawyer says, and then delete them: they hold
children's data.

Practice once a year. Restore a backup on another computer, and phone everybody in the table at the
top.
