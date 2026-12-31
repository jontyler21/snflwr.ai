---
---

# Scaling Guide

How much one server can carry, and what helps when that isn't enough.

## How Many Children at Once

**The graphics card sets the limit.** With Ollama, one card answers one child at a time. More API servers, a bigger database or a faster processor don't change that.

Measured with the full tutor on one 24 GB card (RTX 3090 Ti, 2026-12-25). All messages were sent at the same moment. "Busy" is a short reply that asks the child to try again in a moment.

| Messages at the same moment | Typical wait | Longest wait | Schoolwork answered with "busy" |
|---|---|---|---|
| 1 | about 10 to 20 s | 34 s | none |
| 4 | 29 s | 40 s | 4 of 9 |
| 8 | 38 s | 71 s | 15 of 21 |

These are small tests of three rounds each, with the check for homework answers given away switched on, as in a new install. With it off, 2 of 9 and 13 of 21 were answered with "busy".

**For planning:** one card gives about 6 answers a minute, and fewer when the children do homework, because that check uses the card too. In a class of 30 in which each child asks once every three minutes, the card would have to give 10 answers a minute. One card can't do that. A home with a few children is fine, and so is a small group that takes turns.

**With 8 messages at the same moment,** the check for a child reporting harm also comes close to its time limit, because its model answers one message at a time, on the processor. A message that wasn't checked in time is checked again, so an adult may hear later. Don't plan for more than that on one server.

More children need a larger card, or more of them. Nobody has used snflwr.ai in a school with many students at once. [Measure your own server](#measure-your-own-server) before a class uses it.

---

## What Helps, and What Doesn't

| Part | Does more of it help? |
|---|---|
| Graphics card | **Yes, this is the limit.** See [More graphics cards](#more-graphics-cards) |
| Memory (RAM) | Up to the 24 GB that are required, plus what else runs on the server. With less, the safety models are pushed out and every message gets slow |
| Processor | A little. The two safety models run on it, so a fast one shortens the time before and after each reply |
| API processes | Only when many adults use the pages at once. Set `API_WORKERS` in `.env.production` (4 by default). Each one opens up to 8 database connections, and the stack's PostgreSQL has room for 16 processes |
| PostgreSQL, Redis, background jobs | No. One of each carries far more than one graphics card can answer |

`docker compose up --scale` doesn't work for the API or the worker, because both have a fixed name.

---

## More Graphics Cards

What works today for more children: **several servers**, each with one card and its own students.
They share nothing, so each has its own accounts, alerts and backups.

### Larger cards that share the students

> **Not ready for students.** This setup runs the tutor with vLLM, and the tutor has to be certified
> for it first. Until then snflwr.ai keeps tutoring switched off there.

A 96 GB card with vLLM answers many children at the same time instead of one after the other. One
server can have several, and they share its students:

```bash
python3 scripts/several_cards.py --cards 2
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/cards/docker-compose.cards.yml up -d
```

Use both files in every later command, and leave out `docker-compose.gpu.yml`. To change the number
of cards, run the script again and then the second command with `--remove-orphans`.

- **What each card runs:** a tutor of its own and both safety models. All of it is on the card, so
  the processor only has to carry the web pages and the API. The first start downloads the tutor,
  about 31 GB.
- **Who gets which card:** `cards`, a small HAProxy, gives each message to the card with the least to do.
- **When a card fails:** the others go on. Every 10 seconds `cards` has each card write one word, and
  it leaves out a card that doesn't. A hung card is found within about 40 seconds. Until then some
  students are told to try again, and a safety check that hangs is asked again at another card after
  20 seconds. `ADMIN_EMAIL` gets an email when a card has been away for 10 minutes, and another when
  it is back.
- **How many turns at once:** 64 for each card. Beyond that, students are told to try again in a moment.
- **The chat page and the API** get more processes with each card. One process of the chat page is at its
  limit with 240 students. Plan about 650 MB of memory for each process of the chat page (4 with one
  card, 6 with two, 8 from three on) and 150 MB for each of the API (16, 24, 32), on top of what the rest needs.

**What was measured, on one rented 96 GB card** (RTX PRO 6000, December 2026), with made-up students
who each asked something every 70 to 80 seconds, and without the chat page:

| Students | Half of the answers were complete after |
|---|---|
| 60 | 5.8 s |
| 120 | 8.9 s |
| 240 | 18.1 s |

**On two of these cards** (rented, December 2026), each time with 48 reports of harm among the questions
and without the chat page. Every report got the reply with help lines, and every email went to the right adult:

| Students | Half of the answers were complete after | 19 of 20 | Slowest email to an adult |
|---|---|---|---|
| 120 | 4.3 s | 9.7 s | 3.6 s |
| 240 | 5.9 s | 12.9 s | 4.6 s |
| 240, one card hangs in the middle of it | 7.8 s | 35.5 s | 14.4 s |
| 240, one card fails in the middle of it | 7.9 s | 17.6 s | 8.4 s |

In the last two, 29 and 10 of about 290 questions were answered with "try again in a moment". The chat page
with many students has only been tried with programs that stand in for the models.

An RTX PRO 6000 needs Ollama 0.40.26 or later, the version that `docker/Dockerfile.ollama` has from
snflwr.ai 1.7.0 on. With 0.30.10 the model that looks for reports of harm doesn't load on that card.

On [Kubernetes](../../enterprise/k8s/README.md) the API runs on several machines, so one of them can
fail. The tutor still runs once, on one card. Don't raise the `replicas` of `ollama`: its volume
belongs to one pod.

### A rented card

A school's own server can also use such a card in the school's own Microsoft Azure account, only while
students use the tutor. That isn't ready for students either, for the same reason. See
[A Rented Graphics Card](RENTED_CARD.md).

---

## Measure Your Own Server

Do this before a class uses it, with as many people as will use it at once. Give each of them a test
student, let them open the chat, and have everybody send a question at the same moment. Note how long
each one waits and who gets "busy". Then send homework questions the same way, because they take
longer. Delete the test students afterwards.

Meanwhile look at the processor, the memory and the card with `docker stats` and `nvidia-smi`, or on
the Grafana page of the [monitoring stack](MONITORING_GUIDE.md#monitoring-stack-for-schools).
