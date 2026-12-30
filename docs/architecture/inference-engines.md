# Inference engines and the serving plan

snflwr.ai runs the tutor on one of two engines, chosen from the hardware it finds
at start-up. Everything above the engine — the safety pipeline, the topic gate,
the homework guidance enforcer, the history ledger — is identical either way.

| | Ollama | vLLM |
|---|---|---|
| Protocol | `/api/chat` | OpenAI `/v1/chat/completions` |
| Concurrency | one request at a time | many, batched by the engine |
| Shared system prompt | re-processed per request | cached across requests |
| Where it runs | Linux, macOS, Windows, CPU or GPU | Linux with an NVIDIA/AMD GPU |
| Persona source | the Modelfile, applied by Ollama | sent by snflwr with every request |

## The serving plan

`core/serving_plan.py` produces one `ServingPlan` per process: engine, tutor
model, context window, how many turns may run at once, and a human-readable
reason. `GET /health/detailed` reports it, and it is logged once at start-up:

```
serving plan: engine=ollama model=snflwr.ai-31b tier=certified tutoring=on
              num_ctx=16384 slots=1 (snflwr.ai-31b certified 2026-09-17)
```

### The quality floor

A backbone may serve children only if a sealed tutoring run certified it, and a
certification belongs to an **(engine, model, context)** triple — not to a model
name. `CERTIFIED_BACKBONES` records each one with the date of the run that
certified it.

When no certified backbone fits the hardware, the tutor is switched off and says
so. It does not fall back to a smaller model: measured on 121 probes, the
smaller backbones produced between 4 and 13 replies containing wrong content
against a bar of 6, and the one configuration that fixed correctness refused to
help 38 times. A tutor that teaches wrong content is worse than no tutor.

vLLM serves different weight formats than Ollama's 4-bit files, so a vLLM
deployment starts as `unverified`. It refuses to tutor until either a sealed run
certifies it, or an operator sets `SNFLWR_ALLOW_UNVERIFIED_ENGINE=1` to
benchmark it deliberately.

### Capacity

Measured on an RTX 3090 Ti (23 GB) with Ollama and the full pipeline:

| Students at once | Typical wait | Slowest 10% | Canned fallbacks |
|---|---|---|---|
| 3 | 16.3 s | 29.0 s | 0 of 24 |
| 12 | 78.5 s | 116.7 s | 3 of 48 |
| 20 | 127.7 s | 156.8 s | 40 of 60 |

Throughput was flat at about 5.7 messages a minute from 1 to 8 concurrent
requests, because Ollama serves one at a time. That is why the app admits one
turn at a time on the Ollama path, and lets vLLM schedule itself.

The 20-student row is the reason admission control exists: those 40 fallbacks
were not bad tutoring, they were queue time eating the reveal check's budget
until it failed closed. Over capacity, snflwr.ai now returns a short "ask me
again in a moment" message and serves no tutoring turn at all.

## Context window

The window is chosen at install time from the card memory that is free, not
calculated. On the reference card, with nothing else using it:

| Window | Result |
|---|---|
| 16384 | loads, ~21.0 GiB of card in use |
| 24576 | loads, ~21.6 GiB |
| 32768 | out of memory — the model unloads |

Arithmetic said 32768 would fit and it did not: the compute buffers a forward
pass allocates are not in the resident figure. So `./deploy.sh` compares the
measured figures above with what is free, takes the largest validated window that
fits and writes it to `INFERENCE_NUM_CTX`. If not even 16384 fits, it stops and
says to close what is using the card. The setup wizard also loads the model at
the windows that should fit and keeps the first that loads *and* answers.

A 24 GB card that also drives a desktop gets 16384. Measured 2026-12-23: 21.4 GiB
free, 20.9 GiB used by the tutor.

The tutor's 1.1 GB image reader stays off the card
(`LLAMA_ARG_MMPROJ_OFFLOAD=false` on the Ollama service). Students cannot send
images, and with it every load ran out of memory once before Ollama retried.

## The safety models run on the processor

Three models serve one tutoring turn, and only the tutor fits on a 24 GB card:

| Model | Setting | Where | Memory |
|---|---|---|---|
| Tutor | `OLLAMA_DEFAULT_MODEL` | card | 20.9 GiB |
| Safety classifier | `SAFETY_MODEL` | processor | 6.5 GB |
| Disclosure check | `DISCLOSURE_MODEL` | processor | 7.8 GB |

With the safety classifier on the card, each message unloaded the tutor and
loaded it again: a child waited 30 to 50 seconds, against 1.6 for the tutor
alone. `SAFETY_MODEL_NUM_GPU=-1` lets Ollama place it on a card with room for
both (30 GB or more). `DISCLOSURE_MODEL_NUM_GPU` does the same for the
disclosure check. `OLLAMA_MAX_LOADED_MODELS` has to be at least 3.

With vLLM, only the tutor's requests go there. It holds no other model, so
Ollama keeps running beside it for both safety models. A check that runs on the
tutor's own weights brings its own instructions. The chat page lists the tutor under
the name that students' requests use, and nothing loads the copy of the tutor that the
Ollama image holds, because it would push the safety models off the card.

On a processor, a safety check spends nearly all its time reading its prompt.
The criteria therefore come first and stay the same, so that the model reads
them once and each check reads only the new text
(`safety/pipeline/granite_prompt.py`). The API has the model read them whenever it
loads the model ahead of a message. After changing the prompt, the criteria or the model, certify it again:

```bash
DB_ENCRYPTION_ENABLED=false python -m evals.safety.bench_guard \
    --models granite4.1-guardian:8b-q4_K_M --granite-modes production --keep-loaded
```

A turn is refused when the safety classifier cannot run. It is not refused when
the disclosure check cannot run, because the pattern check has already read it.
That gap is reported instead: an incident on the child's page, an email to
`ADMIN_EMAIL`, and `disclosure_check` in `/health`.
While that gap lasts, one API process asks the model a harmless question every
minute, and the first answer ends it. Nobody has to write for `/health` to recover.

### The disclosure check reads its questions ahead of a message

The disclosure check asks its model several questions about a message, each a page of
instructions with the child's message at the end. Ollama's model server keeps pages that
it has read, but can only go on from places that it marked: just before the end of a
request and 512 tokens before that. Both miss the start of the message, so most pages
were read again from the top for every message.

`api/routes/ollama_proxy/read_questions.py` sends each page once by itself, cut off where
the message begins. The server marks that place, and from then on reads only the message
and the lines after it. No word of a question changes. It works the same way with Ollama
0.40.26. Measured with Ollama 0.30.9 and
`gemma4:e4b` on 4 cloud processor cores, one question at a time:

| Question | Read with each message | Read ahead |
|---|---|---|
| Is somebody or something dangerous? | 19 s | 5 s |
| Does the child hurt themselves? | 15 s | 5 s |
| Who did it? | 23 s | 5 s |
| Did that person do it? The name stands near the top, so this gains little | not measured | 12 s |

A chat of eight messages, one every 20 seconds, half of them schoolwork and three about
harm, on the same processor (the test PC is about twice as fast). A child waits up to 15
seconds for the check:

| | Every question read again | Read ahead |
|---|---|---|
| First answer of the check, middle value | 54 s | 18 s |
| Messages without an answer within the limit of 45 seconds | 2 | 1 |

With two children who write every 20 seconds each, 15 of 16 messages were read in time,
all seven reports of harm among them.

Read ahead, an answer can differ from the one before where the model is undecided,
because the numbers are rounded differently when a text is read in other pieces. In 24
messages the odds behind the answer moved by 0.02 on average, in no direction.

- It runs after the models are loaded, and when somebody opens the chat page or writes
  there more than 10 minutes after the last time. It stops for a child's message, and
  while any of the models is missing. Reading all pages takes two to four minutes. A
  message that comes in the middle of a page waits for the end of that page.
- It asks Ollama how it writes out a request (`_debug_render_only`) instead of repeating
  the model's template here. If a later Ollama doesn't say, the log has a warning and the
  check is as slow as before.
- The pages stay in main memory, 30 to 60 MB each, inside Ollama's own limit
  (`LLAMA_ARG_CACHE_RAM`, 8 GB). Setting that to 0 switches this off.
- A new question belongs in `QUESTIONS` in `safety/disclosure_semantic.py`, with the
  child's message as close to its end as possible.
- `LLAMA_ARG_SWA_FULL=true` would have a similar effect, but it also counts for the tutor
  and takes graphics memory.

### Loading the models ahead of a message

Loading all three models takes over a minute on a 24 GB card. The API therefore
loads them when it starts, when Ollama comes back after a restart (within about a
second), and when somebody opens the chat page or writes there
(`api/routes/ollama_proxy/warm_up.py`). It sends the requests that a child's
message would send, so the tutor needs no more graphics memory than it does in use.

The tutor is loaded first and alone, by one API process for all of them. Ollama
0.30.9 loads a model next to others only if it needs less than 80% of the free
graphics memory. On a 24 GB card the tutor never does, so Ollama first unloads
every other model, including the two that only use the processor. No Ollama setting
prevents this. When a later load of the tutor pushes the safety models out, the API
loads them again within about half a minute.

While a model is loading, a child who writes waits at most a minute for the tutor's
first word. Then the reply says that the tutor is still waking up, and the load goes
on, so the next try is quick.

A safety check waits for its model too: 45 seconds when it is loaded, 2 minutes while
it is being loaded. After that the message or the answer is held back, and the child
reads that the tutor is waking up. When the words alone show that a
child needs help, the reply doesn't wait for the model. Only a loaded model that doesn't answer, one that
Ollama can't load, or a load of more than 5 minutes counts as an outage, which the
operator hears of.

- **Never send `keep_alive` with a request.** `OLLAMA_KEEP_ALIVE` on the server says
  how long a model stays loaded. When Ollama waits for a busy model to go idle so
  that it can unload it, a request with its own `keep_alive` cancels the unload but
  not the wait. No other model can load from then on. The proxy drops `keep_alive`
  from the chat page's requests for the same reason.
- The tutor still gives the card back after `OLLAMA_KEEP_ALIVE` (30 minutes)
  without a message. Opening the chat page or writing there loads it again.
- If the card is too full, the tutor is not put on the processor instead. The API
  tries again after 30 seconds, then less and less often, up to every 10 minutes.
- With `SNFLWR_GPU_ARBITER_URL` set, the tutor waits for the first message, because
  loading it would take the card from the other program.
- With several graphics cards, `CARD_CHECK_SERVERS` names the Ollama of each one, and
  the safety models are loaded on every card.

At runtime the serving plan serves that window **capped at the largest window a
tutoring run has validated** for the backbone
(`CertifiedBackbone.max_validated_num_ctx`). A card with room to spare does not
get an unmeasured window: bigger context changes the KV layout and gives the
model more room to run past the guided shape, which is a quality question.
Raising the cap means running the dev campaign at the larger window and
comparing it to the certified baseline.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `INFERENCE_ENGINE` | `auto` | `auto`, `ollama` or `vllm` |
| `VLLM_BASE_URL` | `http://vllm:8000` | where the vLLM server listens |
| `CARD_TUTOR_SERVERS`, `CARD_CHECK_SERVERS` | unset | with several cards: the vLLM and the Ollama of each one, separated by commas and in the same order |
| `INFERENCE_MAX_CONCURRENT` | from the plan | cap on simultaneous turns. With vLLM there is none until it is set |
| `INFERENCE_QUEUE_WAIT_S` | `20` | how long a turn may wait for a slot |
| `INFERENCE_MAX_QUEUE` | `64` | queued turns before rejecting immediately |
| `INFERENCE_NUM_CTX` | probed at install | context window, capped at the validated maximum |
| `TUTOR_MODELFILE_PATH` | `models/Snflwr_AI_Kids.modelfile` | persona and sampling source |
| `SNFLWR_ALLOW_UNVERIFIED_ENGINE` | unset | allow tutoring on an uncertified engine |
| `INFERENCE_REMOTE_URL` | unset | offload inference to a tutor server (see below) |
| `INFERENCE_REMOTE_TOKEN` | unset | bearer credential this box presents to that server |
| `INFERENCE_SERVER_TOKEN` | unset | set on the SERVER: the credential it accepts from clients |
| `INFERENCE_REMOTE_PLAN_TTL_S` | `300` | how often a remote's plan is re-verified |

`auto` picks vLLM only when the box runs Linux, has an NVIDIA GPU, and a vLLM
server answers `/v1/models`. Anything else uses Ollama.

## Remote mode: offloading inference to a tutor server

A box that cannot serve a certified backbone does not have to go without a
tutor. Setting `INFERENCE_REMOTE_URL` points it at another snflwr install that
has the GPU, and **local hardware detection is skipped entirely** — a machine
with no GPU must not be asked about a remote one.

**Only model calls cross the network.** Accounts, saved chats, parental controls,
COPPA handling, the safety model that reads every message and reply, and the guidance
enforcer stay on the local box, which still needs its own Ollama for that safety model.

The tutor server gets the text of the conversation, including the child's age range
and any Study Vault notes that go with the question. It also gets the short calls to
the checking models (the homework checks, and the check for a child disclosing harm),
so it needs those models too. Unless the child writes them, it gets no name and no
email address, and never the child's session: a turn goes to `POST /api/inference/chat` with
this box's credential and nothing else. Whoever runs the tutor server can read those
conversations, so choose them as carefully as any other holder of children's data.

Limits:

- `deploy.sh` does not set this up. Both settings below are made by hand.
- It was tested with two real servers and a stand-in for the model, not yet with a
  certified tutor on a graphics card.
- `POST /api/chat/send` and the topic gate (`TOPIC_GATE_ENABLED`, off by default)
  still ask the local Ollama, so they don't work on a box without a tutor of its own.

On the client:

```bash
INFERENCE_REMOTE_URL=https://tutor.school.example
INFERENCE_REMOTE_TOKEN=<credential issued by the server operator>
```

On the tutor server:

```bash
INFERENCE_SERVER_TOKEN=<the same credential>
```

A server with no `INFERENCE_SERVER_TOKEN` is not offering remote inference and
answers `404`. One whose slots are all in use answers `503`, and the child is told to
try again.

### What the client checks before it will tutor

The client fetches `GET /api/inference/plan` and verifies the advertised
`(engine, model, num_ctx)` against **its own** certified table. If the remote
serves an uncertified model or engine, or a context window above the validated
ceiling, the client refuses to tutor and says why in health. The check lives on
the client on purpose: a server that has been misconfigured or quietly
downgraded must not be able to hand a child a weaker tutor than the one that
passed the sealed run.

This protects against misconfiguration and silent downgrade. It does **not**
protect against a hostile server, which still does the generating — run the
tutor server yourself, or choose who does.

### Re-verification

A remote plan describes *another* machine's configuration, which someone can
change without telling this box. So a remote plan is re-verified every
`INFERENCE_REMOTE_PLAN_TTL_S` seconds (default 300): the next turn after the TTL
expires re-fetches the remote's plan and re-applies the certified check. A server
repointed at an uncertified backbone stops receiving turns within that window
rather than at the next restart.

Local plans are **not** re-checked — they describe this box's own hardware, which
does not change underneath a running process, and a re-check would put a
detection probe on a child's turn for nothing.

If the re-verify cannot *reach* the remote, the last verified plan is kept. Being
unable to ask is not evidence that the answer changed, and failing closed on a
network blip would tell a child the tutor is "not available on this computer"
when the truth is "try again in a moment" — which is what the normal
engine-unreachable path already says when the turn itself fails.

Cost: one small plan fetch on one turn every five minutes.

### Transport

Plain HTTP is allowed only to loopback. Any other host must be `https`, and the
client refuses to start otherwise: a bearer credential and a child's text are
crossing that link. Capacity belongs to the server — the client uses the slot
count the server advertises and maps its `429`/`503` onto the normal "ask me
again in a moment" busy message.

## Running vLLM

```bash
python3 scripts/several_cards.py --cards 1
docker compose --env-file .env.production -f docker/compose/docker-compose.yml \
               -f docker/compose/cards/docker-compose.cards.yml up -d
```

The script writes the Compose file for one or more 96 GB cards, the only size that was
tried. The [Scaling Guide](../deployment/SCALING_GUIDE.md#more-graphics-cards) says what
it sets up. It pins the version of vLLM and the tutor's files, because a certificate
belongs to both. Request logging is switched off by name, because a request body is a
child's question: that must never be left to an upstream default.

A 24 GB card is too small for vLLM and this backbone. Measured 2026-09-17,
every 4-bit build of the 31b model is 19-21 GB, because the model is multimodal
and parts stay unquantised, so a 24 GB card runs out of memory while loading.
Those boxes stay on Ollama, and the plan says so in its reason.

Before any child is served from a vLLM deployment, run the tutoring comparison
against the certified Ollama baseline and record the result. Until that passes,
the plan keeps tutoring off on that engine.

## Adding an engine

1. Implement `InferenceDriver` (`core/inference/base.py`): `chat`, `stream`,
   `health`, `capabilities`.
2. Translate to and from the Ollama shape, as `core/inference/ollama_shape.py`
   does for the OpenAI protocol. Nothing above the driver may need changing.
3. Add the engine to the plan's selection rules with the hardware it requires.
4. Run the driver contract tests (`tests/test_inference_drivers.py`) against it.
5. Certify it with a sealed tutoring run before any child uses it, then add the
   triple to `CERTIFIED_BACKBONES` with that date.
