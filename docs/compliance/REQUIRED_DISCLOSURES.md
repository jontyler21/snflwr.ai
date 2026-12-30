---
title: Required User-Facing Disclosures
status: DRAFT — pending counsel review
last_reviewed: 2026-12-24
---

# Required User-Facing Disclosures

> **This document is not legal advice.** It consolidates the disclosures that
> should be surfaced to users (children, parents, educators) and where each
> belongs. The entity-dependent items cannot be finalized until a business
> entity is registered (see `legal/LAWYER_REVIEW_CHECKLIST.md` →
> "Pre-publication blockers"). Have counsel review before relying on any of it.

The legal documents in `legal/` (Terms of Service, Privacy Policy, Data
Processing Agreement) remain **DRAFT**. The disclosures below are the
short, plain-language notices that belong **in the product UI and onboarding**,
linking back to those full documents.

---

## 1. AI-generated content notice  *(ready — surface in chat UI + onboarding)*

> **snflwr.ai is an AI tutor.** It is a computer program, not a human. Its answers
> are artificially generated and may be incomplete or incorrect. It is a study aid, not a replacement for a teacher,
> textbook, or a parent/guardian. Please double-check important facts.

## 2. Not professional advice / crisis resources  *(ready — surface in chat UI)*

> snflwr.ai does **not** provide medical, mental-health, legal, or emergency
> advice. If you or someone you know is struggling or in danger, talk to a
> trusted adult, teacher, or counselor, or call or text the **988 Suicide &
> Crisis Lifeline**. In an emergency, call 911.

*(This mirrors the in-conversation self-harm response already enforced by the
safety pipeline — see `safety/pipeline.py` `get_safe_response`.)*

## 3. Adult supervision / intended use  *(ready — onboarding)*

> snflwr.ai is intended for K-12 learners used **with parental or school
> supervision**. A parent, guardian, or school must set up the account and
> provide the consent described in the Privacy Policy.

## 4. Privacy & parental consent (COPPA)  *(ready — link; consent flow exists)*

> We collect limited information to operate the tutor. Children under 13 require
> verifiable parental consent before use, and parents can review or delete their
> child's data at any time. See our **Privacy Policy** (kept local until published)
> and **[parental consent process](./COPPA_CONSENT_MECHANISM.md)**.

## 5. No warranty / limitation of liability  *(covered in ToS — link only)*

> The service is provided "as is." See the **Terms of Service** (kept local until published).

## 6. Terms acceptance  *(ready — onboarding)*

> By creating an account you agree to the **Terms of Service** (kept local until published)
> and **Privacy Policy** (kept local until published).

## 7. State chatbot-law notices  *(live — chat banner, notice in the chat, break reminder)*

Every student is a known minor, so the product follows the strictest version of each
rule for everyone instead of trying to work out which state a student is in. Whether
snflwr is a "companion chatbot" under some of these laws is arguable; the posture is
to meet them regardless.

| Law | In force | What it asks for |
|---|---|---|
| New York S9051-B (Ch. 368, Laws of 2026; Gen. Bus. Law art. 48) | 2027-01-01 | No "unsafe AI companion features" for minors: flattery, claimed feelings or relationships, unprompted questions about emotions, recall of personal matters from earlier sessions, encouraging secrecy or isolation. No tutoring exemption. |
| Washington HB 2225 (Ch. 168, Laws of 2026) | 2027-01-01 | Notice that the chatbot is "artificially generated and not human" at the start and at least every hour; no claim to be human when asked. Crisis protocol and last year's number of crisis referrals on the website and in the app. |
| Connecticut PA 26-15 §§4–6 | 2027-01-01 | The same notice, shown throughout or hourly for users under 18. Crisis protocol on the website. |
| Colorado HB 26-1263 | 2027-01-01 | The same notice, shown throughout, or at the start and every three hours; also when the user asks. |
| Oregon SB 1546 (Ch. 85, Laws of 2026) | 2027-01-01 | Break reminder every three hours; crisis protocol on the website; yearly report. |
| California SB 243 (Bus. & Prof. Code §§22601–22606) | 2026-01-01 | Break prompt and not-human notice at least every three hours; suitability notice (§22604). |

> AI chatbots may not be suitable for some minors; a parent can see and manage
> this account from the parent dashboard.

*(California §22604. Part of the chat banner and the dashboard supervision notice.)*

> To see or change your own settings, write: my settings.

*(The end of the chat banner. What a student can set: `docs/guides/STUDENT_SETTINGS.md`.)*

> Sex, dating and puberty are topics for a parent or another adult you trust: the tutor
> doesn't teach them, and your parent may get a short note that the topic came up, without
> what you wrote. If someone hurts or pressures you, you can write it here or tell an adult
> you trust.

*(No law asks for this one. It is in the chat banner, so that students know it before they
write. The reply to such a question says it again whenever a note can go out. What the note
is: `AGE_16_POLICY.md`.)*

> This is an AI tutor. It is a computer program, not a human, and its answers are
> artificially generated.

*(At the top of the first reply of every stretch of chat, in a new chat or a reopened
one, and whenever the student asks whether the tutor is a person. The text is fixed, so
it does not depend on the model. The banner alone is not enough: Open WebUI draws it only
on a new, empty chat.)*

> This is an AI tutor, not a human, and its answers are artificially generated.

*(The same notice below a fixed text that names a help line, such as the reply to a child
who reports abuse or writes about suicide. That child reads where help is first, and gets
no break reminder with it. The laws above want the notice at the beginning of the
interaction. This is the last paragraph of the first reply, and none of them says that it
must come before the rest of that reply; no lawyer has confirmed this reading. Other fixed
texts, such as a refusal, carry the notice at the top. Without a parent's consent or a
profile, and while a student sends messages too fast, every fixed text carries it, because
the app doesn't keep or look up when that student was last told.)*

> ⏰ Break reminder: you've been chatting for a while, so this is a good time to
> stand up, stretch, or get a drink of water. Remember, this is an AI tutor. It is a
> computer program, not a human, and its answers are artificially generated.

*(On the first reply after 50 minutes of continuing chat, so that it lands within
the hour. Enforced per child on both chat routes by
`api/routes/ollama_proxy/break_reminder.py`, at the top of the reply.
`BREAK_REMINDER_INTERVAL_S` can shorten the interval; it cannot go past an hour.)*

The crisis protocol is published at <https://snflwr.ai/crisis-protocol/> and in every install
at `/dashboard/crisis-protocol`, linked from the dashboard. A school's page shows last
year's number of referrals to 988 ("fewer than 10" for small numbers). A home's page does
not, because the number could tell a parent about a report that was held back for the
child's safety. Whether Washington accepts that is a question for counsel.

The New York features are kept out by the persona and by a check on every student
reply, streamed or not (`core/pedagogy/sycophancy_check.py`, on by default). It
matches known phrasings; it is not a guarantee that no reply ever contains one. What it
misses is in `docs/safety/SAFETY_LIMITATIONS.md` §8. A reply that asks for secrecy or
talks a child out of getting help is refused by the safety pipeline.

**Not covered by the product, for schools in California:** AB 1159 (in force 2027-01-01)
bars keeping what a pupil writes about reproductive or sexual health, immigration status,
sexual orientation or gender identity. snflwr.ai leaves the student's words out of the
saved chat only when it recognizes a question about sex, dating or puberty, or words about
sexual orientation or gender identity. Words about immigration status are kept, and so is
everything it doesn't recognize, and a report of harm. Open WebUI keeps its own copy of
every chat whole.

---

## ⛔ Entity-dependent disclosures — REQUIRED by COPPA § 312.4(d)(1), BLOCKED

These are **legally required** in the privacy policy but **cannot be written
until the operating entity exists.** Do not invent them. Fill once registered
(blockers #1–#3 in `legal/LAWYER_REVIEW_CHECKLIST.md`):

| Field | Required by | Status |
|---|---|---|
| Legal entity name (LLC/Corp) | COPPA § 312.4(d)(1) | ❌ no entity registered |
| Operator mailing address (PO box) | COPPA § 312.4(d)(1) | ❌ pending |
| COPPA contact phone number | COPPA § 312.4(d)(1) | ❌ pending |
| Named subprocessors (e.g. SendGrid, host) | Privacy Policy § 7.2 / DPA § 3.3 | ❌ placeholders `[Email Provider]`, `[Hosting Provider]` |
| Governing-law state | ToS § 13.1 / DPA § 13 | ❌ pending entity |

## Where each disclosure must appear

- **Chat UI (persistent footer / first message):** #1 AI-generated, #2 crisis.
- **Onboarding / account creation:** #3 supervision, #4 consent, #6 terms acceptance.
- **Privacy Policy body:** the entity-dependent block above (once unblocked).
- **Settings / About page:** links to ToS, Privacy Policy, DPA.

> **Status:** the **parent/admin dashboard** now surfaces the accurate-now notices
> — #1 (AI-generated) and #2 (crisis/988) in a persistent page footer, and #1/#2/#3
> (supervision) in **Settings → Safety & Disclosures**
> (`api/static/dashboard/components/disclosures.js`). #4/#6 ("agree to the ToS /
> Privacy Policy") are intentionally **not** shown yet because those documents are
> still DRAFT / not-in-effect, and the entity-dependent operator disclosures are
> blocked until a business entity is registered.
>
> **Chat-UI disclosure — DONE (auto-seeded):** the kids' chat is stock Open WebUI,
> which has no built-in disclosure. `scripts/owui_connect.py` (run at deploy by
> `deploy.sh` and by the k8s `open-webui-config-seed` Job) now seeds a
> **non-dismissible** Open WebUI banner, shown on every new, empty chat, combining #1 (AI-generated content) + #2
> (crisis/988), reusing the vetted dashboard wording
> (`api/static/dashboard/components/disclosures.js`). It writes `ui.banners` in
> OWUI's DB (sqlite home / Postgres k8s) idempotently; OWUI must be restarted after
> seeding to load it (the seed step already restarts OWUI). The native launchers
> (`start_snflwr.sh` and the Windows scripts) and the school stack do not run the
> seeder; they get the same banner from `WEBUI_BANNERS` in
> `frontend/open-webui/docker-compose.yaml` and `docker/compose/docker-compose.yml`.
> Verified live: OWUI's
> running config loads the banner and serves it via `/api/v1/configs/banners`.
