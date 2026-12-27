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

More children need more cards. Nobody has tested snflwr.ai with more than one card, or in a school with many students at once. [Measure your own server](#measure-your-own-server) before a class uses it.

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

The Docker Compose stack uses one card. `docker/compose/docker-compose.ollama-cluster.yml` is an
unfinished start for several cards. The API isn't connected to it, so don't use it for students.

What works today for more children:

- **Several servers**, each with one card and its own students. They share nothing, so each has its
  own accounts, alerts and backups.
- **One larger card with vLLM**, which answers several children at once instead of one after the other.
  See [Inference Engines](../architecture/inference-engines.md). The tutor has to be certified for it
  first, and until then tutoring stays off there.

On [Kubernetes](../../enterprise/k8s/README.md) the API runs on several machines, so one of them can
fail. The tutor still runs once, on one card. Don't raise the `replicas` of `ollama`: its volume
belongs to one pod.

---

## Measure Your Own Server

Do this before a class uses it, with as many people as will use it at once. Give each of them a test
student, let them open the chat, and have everybody send a question at the same moment. Note how long
each one waits and who gets "busy". Then send homework questions the same way, because they take
longer. Delete the test students afterwards.

Meanwhile look at the processor, the memory and the card with `docker stats` and `nvidia-smi`, or on
the Grafana page of the [monitoring stack](MONITORING_GUIDE.md#monitoring-stack-for-schools).
