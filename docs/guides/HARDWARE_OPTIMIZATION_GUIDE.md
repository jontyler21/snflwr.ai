---
---

# snflwr.ai - Hardware Guide

What a machine needs so that children can be tutored on it, and what to do when it is slow.

## What you need

| | At home | At a school |
|---|---|---|
| Graphics card | NVIDIA with 24 GB of memory | NVIDIA with 24 GB of memory |
| RAM | 24 GB | 24 GB or more |
| Free disk | 60 GB | 110 GB, because the build keeps copies of the models |
| System | Linux or Windows | Linux |

The tutor needs about 22 GB of graphics memory: 21 GB for the model and its context, and 1 GB in reserve. Cards sold with 24 GB are the smallest that have it. On a card that also drives a screen, a browser or a game can take what the tutor needs; the installer checks what is free and says so.

On a smaller machine the tutor stays off. `./deploy.sh` still installs the rest, such as accounts and dashboards. `./start_snflwr.sh` and `enterprise/build.sh` stop and say what is missing.

Ask what your machine can serve:

```bash
python3 scripts/certified_tutor.py
```

It prints the tutor, the model it is built on and the context window, or the reason why there is none. Before you install, add `--check-free` to also check that enough of the card is free.

## Which models run, and where

| What | Model | Runs on | Memory |
|---|---|---|---|
| Tutor | `snflwr.ai-31b`, built on `gemma4:31b` | graphics card | about 21 GB |
| Safety check of every message and answer | `granite4.1-guardian:8b-q4_K_M` | processor | about 6.5 GB of RAM |
| Notices a child who reports abuse, grooming or self-harm | `gemma4:e4b` | processor | about 7.8 GB of RAM |

**There is one tutor, and you do not choose it.** Only a model that passed a sealed tutoring test may tutor a child. The list is in `core/serving_plan.py`, every installer asks it, and the app refuses to tutor with any other model. Smaller models were tested and gave children wrong content more often. The tutor passed that test with older instructions. In a test on 2026-12-27 it stayed within the limit for wrong content, but too often left the student only a very easy step of the homework. Its instructions were changed after that, and the test hasn't been repeated yet: see [the measured results](../safety/SAFETY_LIMITATIONS.md#10-the-tutor-sometimes-gives-a-homework-answer-away).

**The safety models stay on the processor.** Only the tutor fits on a 24 GB card. A second model there would push it out, and the next child would wait until it is loaded again. A server with more graphics memory can change this, see [Speed and graphics memory](../../enterprise/README.md#2-build-docker-images).

**With less RAM** a school can build with a smaller safety model, `granite3-guardian:2b`. Prefer more RAM.

## The context window

The tutor was tested with a window of 16384 tokens, and later with 24576. The installer picks the larger one if the card has room for it, and writes it to `INFERENCE_NUM_CTX`. The app never goes above the largest tested window, also on a card that could hold more.

## How many children at once

One card answers one question at a time. Measured on a 24 GB card on 2026-09-17, it gave about 6 answers a minute, no matter how many children asked. With three children asking at the same moment, nine of ten answers came within 29 seconds. With more, they wait longer, and some are told to try again in a moment: 4 of 9 with four messages at the same moment, and 15 of 21 with eight. The check for homework answers given away uses the card too, so a class that does homework gets fewer answers a minute.

More children at once need more cards, not a faster processor. Read [How Many Children at Once](../deployment/SCALING_GUIDE.md#how-many-children-at-once) before you choose hardware for a class.

To measure your own machine, run `tests/load/gpu_load_test.py` against it. Its first lines explain how.

## When answers are slow

1. Look at where the tutor runs. On the graphics card, `PROCESSOR` says `100% GPU`.

   ```bash
   docker exec snflwr-ollama ollama ps     # without Docker: ollama ps
   ```

2. If the tutor runs on the CPU, the container has lost the card, for example after a driver update. Restart it with `docker restart snflwr-ollama`. The first question after that takes about a minute, because the model is loaded again. `scripts/install_gpu_watchdog.sh` adds a check every two minutes that restarts it for you; `./deploy.sh` does that by itself.
3. If the card is full, `nvidia-smi` lists what uses it. Close games, other AI models and browser windows.
4. The check for homework answers given away adds a wait to every answer. In our test it was about 4 seconds, and about 10 for homework. `GUIDANCE_ENFORCEMENT_ENABLED=false` in the settings file turns it off, and then the tutor [gives more answers away](../safety/SAFETY_LIMITATIONS.md#10-the-tutor-sometimes-gives-a-homework-answer-away).

The two safety models show `100% CPU`. That is how it should be.

## Changing models

The tutor changes only with a new version of snflwr.ai. After you [upgrade](UPGRADING.md), `./deploy.sh` or `enterprise/build.sh` builds the tutor that belongs to that version. Accounts, profiles and chats stay as they are.

A school picks its safety models when it builds its images. See [enterprise/README.md](../../enterprise/README.md#2-build-docker-images).
