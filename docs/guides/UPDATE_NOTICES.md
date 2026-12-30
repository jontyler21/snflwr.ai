---
title: Hearing about new versions
---

# Hearing about new versions

Once a day, snflwr.ai looks whether a newer version is out. When there is one,

- administrators see a note on the first page of the admin dashboard, and on the Overview of the
  parent dashboard when they sign in there,
- one email goes to `ADMIN_EMAIL`, if email is on.

A version that fixes a security problem is marked **Security update**. That also counts when you
skipped it and a later version came out. Other parents, staff and students see nothing. Nothing is
updated by itself: the note links to what is new and to the [upgrade guide](UPGRADING.md).

## What goes over the internet

snflwr.ai reads the public list of its releases on GitHub:

```
https://api.github.com/repos/jontyler21/snflwr.ai/releases?per_page=50
```

- **Nothing about you, your school or a child is sent**, and neither is the version that you
  have. The request is the same for everybody.
- GitHub sees the internet address that it comes from, as every website does. We run no server
  for this and don't see who asks.
- Without the internet nothing happens, and tutoring works as before.

## Switch it off

On the **Updates** page of the admin dashboard, clear **Look once a day**. Opening that page then
looks nothing up either. Only the button **Check for Updates** does, when you press it.

Or set this in `.env.home`, `.env.production`, `.env` or `enterprise/k8s/configmap.yaml`, and
start snflwr.ai again. Then the page can't switch it back on.

```
UPDATE_CHECK_ENABLED=false
```

Without it, look yourself now and then:
[github.com/jontyler21/snflwr.ai/releases](https://github.com/jontyler21/snflwr.ai/releases).

## When it looks

| Install | When |
|---|---|
| Home, with `deploy.sh` | every night, after the backup |
| School and Kubernetes | every day at 15:00 UTC, by the Celery worker |
| `start_snflwr.sh`, `start_snflwr.ps1`, `START_SNFLWR.bat` | while snflwr.ai is running: five minutes after the start, and once a day from then on |

## For those who publish a release

- The tag has the form `v1.8.0`. Drafts and pre-releases are not announced.
- **A release that fixes a security problem needs a heading that begins with "Security"** in its
  notes on GitHub, such as `### Security`. A heading decides, not a word in the text.
- If that was forgotten, add the heading to the published notes. Installs that have already told
  about the version then send a second email that says so.
