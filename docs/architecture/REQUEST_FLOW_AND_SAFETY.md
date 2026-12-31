---
title: Request Flow & Safety Enforcement (current)
last_updated: 2026-06-18
---

# Request Flow & Safety Enforcement

This is the **current** student request path and where safety is enforced. It
supersedes the older fork/middleware docs (`FORK_MODIFICATIONS_FOR_K12.md`,
`OPEN_WEBUI_K12_LOCKDOWN.md`) and the Open WebUI function-filter docs, which
describe a deprecated approach.

## The path

```
Student (browser)
   │
   ▼
Open WebUI (snflwr-frontend)            ← UI only; forwards user identity headers
   │  OLLAMA_BASE_URL → snflwr-api
   ▼
snflwr-api  /api/chat  (ollama_proxy.py)   ← THE enforcement point
   │   • Bearer (INTERNAL_API_KEY) required
   │   • X-OpenWebUI-User-Role decides student vs admin
   ├── role == admin  ──────────────► forward to Ollama (safety bypassed)
   └── role == user (default) ─► SAFETY PIPELINE (input) ─► Ollama ─► SAFETY PIPELINE (output)
                                          │                                      │
                                          ▼                                      ▼
                                   gemma4 (snflwr.ai)              blocked → safe templated response
```

Key facts:
- **Tutoring answers come only from the gemma4 model** (`snflwr.ai` wrapper).
  `llama-guard` is a classifier — it never generates anything the child sees.
- **Both model-reaching paths enforce safety.** Students normally reach the model
  through the proxy (`ollama_proxy.py`), but the native `/api/chat/send` route
  (`chat.py`) runs the same safety pipeline **and** the per-child COPPA consent
  gate, so neither can be skipped by routing. The consent gate is shared between
  the two paths in `core/coppa_gate.py` (an under-13 profile tutors only once
  parental consent is verified; fail-closed). Enforcement is in the API — not in
  an Open WebUI function the student could toggle.
- **Fail-closed:** a missing/forged role header is treated as a *student*, so
  safety filtering can only increase, never decrease.
- **Admins bypass** the safety pipeline (for testing/administration). Keep admin
  accounts tightly controlled.
- The proxy also filters `/api/tags` so students see only the `snflwr.ai` model,
  not the backbone/rollback/backup variants.

## The safety pipeline (`safety/pipeline.py`)

Layered defense; first block wins; every stage fails closed.

1. **Validate** (length, type) — always on
2. **Normalize** (de-obfuscate) — always on
3. **Pattern match** (danger phrases, PII, age-adaptive) — always on
4. **Semantic classifier** (llama-guard3:8b) — *optional*; self-disables if the
   model isn't pulled (deploy.sh pulls `SAFETY_MODEL`, default `llama-guard3:8b`)
5. **Age gate** — always on

Stages 1–3 and 5 are deterministic and protect even if Ollama/the classifier is
down. After them, `check_input` looks for a question about sex, dating or puberty, which are
not taught at any age and bring the parent a note in place of an alert ([the
rule](../compliance/AGE_16_POLICY.md)). `check_input` runs on the child's message; `check_output` runs on the
model's reply (catches jailbreaks that slip past input).

### Classifier availability
The classifier reports `available` / `degraded` / `disabled` (see the `/health`
endpoint's `safety_classifier`). A health probe looks every 60s and attempts
recovery. If the classifier is still **disabled a minute after the start** (model not
pulled, Ollama unreachable), an **operator alert** is sent (`alert_if_unavailable`).
The one exception is a first install that is still downloading
(`safety/first_install.py`): no tutor has been there yet, so nobody can chat. Use the **8b** model, not 1b — 1b
false-blocks benign tutoring.

## Pedagogy post-processor (`core/pedagogy/`) — quality, not safety

After `check_output` **passes**, one more stage runs on the buffered
(non-streaming) path: the guidance-enforcer. It targets homework integrity — when
a student pushes for the answer ("just give me it") and the tutor gives it away, or does
the work and leaves one trivial step, this has the tutor rewrite the reply, up to three
times, to guide instead. It is **not** a safety gate. If the check can't read a reply, or
every rewrite still gives the answer away, the student gets a fixed text that asks which
part is tricky.

The tutor also decides whether a turn is homework, in a short question of its own after its
reply. Another model can do it (`GUIDANCE_GATE_MODEL`), but never the one that looks for a child
reporting harm: that model answers one question at a time and must not wait for homework. Word
patterns decide when no model answers.

Flow (homework turns only; every other turn is a byte-identical no-op): an LLM
confirm asks "did this response state the final answer?" (it runs on every
homework turn because a regex can't catch word-form reveals like "equals four");
if yes, the tutor is re-prompted to show the method on a different example and ask for the first step.
Crucially, the **regenerated reply is re-run through `check_output`** before it
reaches the child — if the rewrite is unsafe or the re-check errors, the rewrite
is discarded and the original vetted answer is served. So no unvetted text ever
reaches a student. ON by default; `GUIDANCE_ENFORCEMENT_ENABLED=false` turns it off.

## Crisis handling & escalation

- A child who tells us about abuse, grooming, neglect, violence at home, bullying,
  an eating problem or suicidal thoughts gets a **fixed reply** with the
  right US help line, in place of the tutor's (`safety/disclosure_response.py`). No
  model writes or edits these. A message that is refused for an unknown reason gets
  the supportive reply, not "let's focus on your schoolwork".
- Two checks look for a disclosure: word patterns (`disclosure_detector.py`), which
  answer at once, and a local model (`disclosure_semantic.py`), which runs beside
  the tutor. The first words of a reply wait up to 10 s for the model only when the
  message may be about the child's own life (`api/routes/ollama_proxy/support.py`).
  When the model finds nothing in such a message, it is asked a second, narrower
  question about quiet hints, such as giving a pet away. When the words could mean that the
  child injures themselves, it is asked about that alone, because a bruise or a hidden cut
  is a sign of abuse too. A yes counts as a risk of suicide.
- One message gives at most **one parent alert**. Everything noticed about it goes to
  a `TurnReport` (`safety/turn_report.py`), which files the most serious finding when
  the model has answered, or after 60 s, or when the server stops. A logging error
  never costs the child their reply.
- **Harm by a parent, a grandparent or another adult at home is held back from the
  parent account**, and so is harm by somebody the child doesn't clearly describe, because
  it could be a parent. "At home" is anybody the child lives with or was placed with, such
  as a foster carer or the staff of a group home (`safety/carers.py`). Harm by other
  relatives and by outsiders is reported to the parent. For a report of abuse the model is
  asked who the person is, and then whether the message really says so. The parent is told
  only if both answers and the word rules in `safety/people.py` agree.
- **The child doesn't wait for those two questions**, which take the model about 15 s. The
  reply is given when harm is found, and fits whoever did it. Until the answers are there,
  the report counts as held back, and other messages of the chat wait with it, in every
  worker process (`safety/undecided.py`). Without an answer it stays held back until
  there is one. A risk of suicide is reported at once, without the child's words. They are added when it was
  somebody outside the home, but never after the child was told that the family won't see
  them (`says_words_stay_private` in `safety/disclosure_response.py`): that chat stays held
  back.
- **A message is checked until the model has answered** (`safety/unchecked.py`). Each one is
  kept, encrypted, in `messages_to_check` from the start of its check until the answer has
  been acted on, 180 days at most. If the model is busy or down, or snflwr.ai restarts, it is
  tried again after a minute, then less and less often, up to once an hour. New messages go
  first. Until then a message that may be about the child's own life is not in the saved chat.
  The same rules decide who is told, however late the answer is. When only the question of
  who did it is open, only that is asked again, and `chats_on_hold` keeps the chat from the
  parent until then. The copy goes with the child's profile, and no page or export shows it.
- Held back means no incident, alert, email, digest line, export row or line in
  `safety_incidents.log`. An alert that goes out before the verdict has no words of the child
  and stays (`_while_unread` in `safety/turn_report.py`). Only a report with the child's words
  is removed after a late verdict. The whole chat is left out of the
  chats saved for the parent, the earlier messages too, also when the model answers
  after it was saved (`core/chat_recorder.py`). The adult in
  `SAFETY_CONTACT_EMAIL` is told, without the child's words, at most once an hour for each
  child. What the child writes in that hour brings one more email when it is over. If it is unset, or belongs to somebody with an account here, no adult is told. A
  school (production on PostgreSQL) must set it, have email on, and type the code that this
  adult is emailed (`safety/contact_confirmation.py`): until then a student's schoolwork
  question gets `NOT_OPEN_MESSAGE` in place of the tutor, after the same safety checks,
  so a child who reports harm still gets the reply with help lines. A risk of suicide is still reported to the parent, without the child's
  words. See
  `docs/safety/SAFETY_LIMITATIONS.md` for what this can't prevent.
- **"Pause for all students" stops the tutor, not the checks.** The routes ask `core/pause.py`
  after the safety checks, in the same place as `tutor_may_open`. So a message sent during a
  pause is read, saved for the parent, checked again later if a model was away, and every
  alert goes out. A child in trouble gets the reply with help lines, everybody else
  `PAUSED_MESSAGE`, which has them too.
- **At a school the safety contact hears of every risk of suicide.** A student from the class
  list belongs to the administrator's account (`safety/school_staff.py`). For them the
  contact is told instead of the administrator (`alert_instead_of_staff` in
  `safety/safety_contact.py`), the chat is held back as above, and other worries in it go to
  the contact as well (`notify_of_worry`). If the contact can't be reached, also when the mail
  server refuses the email later, the administrator gets an alert worded for school staff,
  without the student's words. For a student on a parent's account the parent is alerted as at
  home, and the contact is told too (`notify_of_suicide_risk`).
- **No gate answers before the message has been read for harm.** Where no model can or may read
  it (no profile, no consent, too many messages, a break, a small computer), the word patterns
  do (`safety/words_alone.py`, `api/routes/ollama_proxy/closed.py`). Without a profile or
  consent the child gets the reply, and nothing is kept and nobody told.
- **Chat titles:** Open WebUI asks for a title with a prompt that only this proxy answers
  (`api/routes/ollama_proxy/chat_title.py`). No model is asked. A message that may be
  personal is named after its school subject ("Fractions") or else "New chat", with or
  without a report, so that none shows in the chat list or browser tab.
- **Stop in the chat page:** the proxy notices that the child left
  (`api/routes/ollama_proxy/presence.py`). The checks of the message, the reports and the
  saved chat go on as for a child who waits. The tutor stops at once only when the message is
  a plain lesson question (`safety/plain_lessons.py`). Otherwise it finishes its draft, which
  nobody is shown, because its refusal can be what tells an adult that something is wrong.
- **Known limitation:** a profile-less session uses a synthetic `profile_id`
  that can't satisfy the `safety_incidents` foreign key (kept for COPPA
  cascade-delete), so the DB row is dropped; it is still captured in the file
  audit log and escalated via an operator alert. Real onboarded students have a
  valid profile, so the DB + parent-alert path works for them.

## Alerts require configuration

Operator and parent alerts only **send** when `ADMIN_EMAIL` + SMTP are
configured; otherwise they log-and-skip. Set these before production.

## Data at rest

The database is encrypted at rest with **SQLCipher (AES-256)** — the image
ships `sqlcipher3-binary` and the API requires `DB_ENCRYPTION_KEY` (generated
into `.env.home` by deploy.sh). In `ENVIRONMENT=production`, startup **fails
closed** if encryption is unavailable.
