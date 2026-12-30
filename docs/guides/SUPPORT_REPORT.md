---
title: Making a support report
---

# Making a support report

When something doesn't work and you ask for help, a report saves many questions. You read it, you
can change it, and you send it yourself. **snflwr.ai sends it nowhere.**

1. Sign in to the admin dashboard.
2. On the **Overview**, press **Make a Support Report**.
3. Write at the top what you did, what you saw, and when. No names, and nothing that a child
   wrote.
4. Read the rest. Change or delete anything you like.
5. Press **Copy** or **Save as a file**, and send it to whoever helps you.

## When the dashboard doesn't open

These print the same report. Run them in the folder of snflwr.ai.

| Install | Command |
|---|---|
| Home server or school server | `docker exec -u snflwr snflwr-api python -m core.support_report` |
| Kubernetes | `kubectl -n snflwr-ai exec deploy/snflwr-api -- python -m core.support_report` |
| One computer, Linux and Mac | `venv/bin/python -m core.support_report` |
| One computer, Windows | `venv\Scripts\python -m core.support_report` |

If Docker says that `snflwr-api` is not running, use this at home:

```
docker compose --env-file .env.home -f docker/compose/docker-compose.home.yml \
  run --rm --no-deps snflwr-api python -m core.support_report
```

At a school, write `.env.production` and `docker/compose/docker-compose.yml` in it.

## What is in it

- The version of snflwr.ai, how it is installed, and whether a newer version is known.
- The system, the memory, the free disk space and the size of the graphics card.
- Whether the database, Redis, the models, the check for harm and email work, and when the last
  backup was made.
- A few settings that are on or off.
- Errors of the last seven days: where in our code each happened, its kind and how often.

## What is never in it

- Names, email addresses, passwords, keys, internet addresses, or the names of files and folders
  on your computer. The text of an error is left out, because it can hold any of these.
- Anything a child wrote, and how many children, chats or alerts there are.
- Errors from the parts that read, check or report what children write. The report says that it
  leaves them out, and it says so on every install, whether there were any or not. If you think
  that alerts don't arrive, write that at the top.

The log of administrators' actions keeps who made a report on the dashboard, and when. The report
itself is not kept.
