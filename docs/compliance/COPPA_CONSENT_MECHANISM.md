---
---

# Parental Consent for Children Under 13

> ## What this document is
> A description of how the consent flow works in the code. It is **not** a statement
> that snflwr.ai is legally compliant. The documents in `legal/` are drafts, no
> operator is registered, and no lawyer has reviewed this flow. See
> [`../CURRENT_STATUS.md`](../CURRENT_STATUS.md).

**Last updated:** 2026-12-25
**Rule:** 16 CFR 312.4 (notice) and 312.5 (consent)
**Method:** "email plus", 16 CFR 312.5(b)(2)(viii)

## The flow

1. **The parent creates a profile.** An under-13 profile starts closed
   (`coppa_verified = 0`). The parent enters the child's details; the child enters
   nothing.
2. **The parent asks for the consent email** (`POST /api/parental-consent/request`).
   It goes only to the email address on the parent's own account. A request naming any
   other address is refused, because otherwise anyone signed in could approve the
   profile from an inbox of their own. To use a different address, the parent changes
   it in Settings first, and types the code that is sent to the new address.
3. **The email is the direct notice.** It lists what is collected and why, who else
   receives it, what the parent dashboard leaves out, how long chats are kept and how to
   withdraw. The child's name and age come from the profile. It links the online
   privacy notice when `PRIVACY_POLICY_URL` is set. The link works for 7 days, once,
   and only for that child.
4. **The parent consents** on the linked page by typing their full name and confirming
   that they are the parent or guardian (`POST /api/parental-consent/verify`).
5. **A confirmation email goes to the same address.** It says which child consent was
   given for, when, and in whose name, how to withdraw it, and what to do if the parent
   did not give it. This second message is the "plus": the rule does not treat a single
   email as enough.
6. **Only then does the profile open.** If the confirmation cannot be handed to the
   mail server, nothing is recorded, the profile stays closed, and the parent can submit
   the page again.

7. **Then the child gets a chat login.** The chat page (Open WebUI) saves a message before
   the tutor answers, so no login is made before consent (`api/routes/chat_login.py`). A
   login that exists already, because the age was corrected or an earlier version made it,
   is closed until consent and opened again after it. Chats of a child whom the tutor never
   answered are deleted when the login is closed (`core/closed_logins.py`).

Every path to the tutor checks `coppa_verified` and blocks an under-13 profile without
it, including when the lookup fails (`core/coppa_gate.py`).

A child who writes without consent is told to ask a parent. The message is first compared with
the word patterns for harm, in memory (`reply_nobody_hears_of` in `safety/words_alone.py`). If
the child may be in danger, they get the help lines and are told that nobody else was told.
No model reads the message, and snflwr.ai does not store, log or pass it on. Between a
corrected age and the closing of the login, up to a minute, the chat page can still save one. The only trace is one more in the
yearly count of replies that name 988, which holds no child, message or date.

## What is recorded

`parental_consent_log` keeps the date and time, the method (`email_plus`), the name the
parent typed, the IP address and browser used, and which version of the notice it is about
(`notice_version`; empty for records from before version 2). The consent email tells the
parent this.

## Asking again when the notice changes

Consent covers what the email said. When what is collected, its use or its recipients change
in a way that matters, the parents are asked again (16 CFR 312.5(a)(1)).
`core/consent_notice.py` says how: change the email, raise the version, and add a migration
that closes the chat of every child under 13 until there is a new consent. Nothing is
deleted meanwhile, and the 30 days for profiles without consent don't start. The email then
begins with what is new, followed by the whole notice. For students with a school's consent,
an administrator consents for the school on the Students page.

## Speaking to the tutor

A recording of a child's voice is personal information (16 CFR 312.2, definition 8). The rule has an
exception for sound that is only turned into text and deleted at once (312.5(c)(9)). snflwr.ai does that,
but the exception is written for services that collect nothing else about the child, so we don't rely on it.

- A parent of a child under 13 consents to it separately, by the same steps as above: an email with the
  notice and a link, a signature, and a confirmation email (`/api/parental-consent/voice/`). The form for
  the profile has a box for it, which is empty at first. The tutor can be used without it.
- The record in `parental_consent_log` has the type `voice_input`.
- **Turn Off Speaking** withdraws only this. There is no recording to delete.
- A school can consent for the students whose profiles it consented for. From 13 on, the parent or the
  school switches it on without a form.
- Parents who consented before this existed are not asked again: speaking stays off for their children
  until they allow it.

The text is in `core/voice_input.py`. What it can do and what it needs: [guide](../guides/VOICE_INPUT.md).

## Withdrawing consent

In the parent dashboard, **Children > Delete All Data** withdraws consent and permanently
deletes the profile, chats, safety records, learning history, study notes and consent
records, together with the child's Open WebUI account. If that account cannot be removed
automatically, the operator is emailed to finish the job.

**Settings > Delete Account** does the same for all the children in the account, and deletes
the parent's account with them. An administrator's account can't be deleted that way.

## Email must be working

Without `SMTP_ENABLED=true` and a working mail provider, no under-13 profile can be
opened. This is deliberate. The parent dashboard says so when a parent reaches the
consent step.

Home installs start with email off. To turn it on, run `./deploy.sh --setup-email` on the
computer that runs snflwr.ai, or `./start_snflwr.sh --setup-email` for the install on one
computer. It sends a test email before saving the settings.
[`SMTP_SETUP_GUIDE.md`](../guides/SMTP_SETUP_GUIDE.md) explains the values for common mail
providers. Children aged 13 and over, and children whose parents have already
consented, can chat without it.

## School imports

Students a school administrator imports are recorded with the method `institutional`:
the school is consenting for the parents. The import asks for the school's name and for the
name and job title of whoever consents for it. Both are saved with each student under 13, with the
date and time and the IP address and browser used. The administrator also confirms that the
school may consent, uses the tutor for schoolwork only and has told the parents. Whether that is
enough depends on the agreement between the operator and the school.

## Questions for a lawyer

- May the app compare a message with the word patterns before there is consent, if it keeps
  nothing? And may it tell the parent or the safety contact that a child without consent may be
  in danger (16 CFR 312.5(c)(5))? Today it tells nobody.
- Email plus is only available if a child's information is used internally and not
  disclosed to others. Alert emails carry the child's name through a mail provider. Is
  that provider acting only as support for internal operations here?
- Who is the "operator" of an installation a family runs on its own computer?
- An address that the parent changes in Settings is confirmed with a code. One given at
  sign-up or set by an administrator can still be unconfirmed when consent is asked for.
  Should consent require a confirmed address?

- Is the exception for sound that becomes text (312.5(c)(9)) enough by itself here? And is "email plus"
  right for a recording that is deleted at once?
- May a school consent to speaking in the parents' place?

## Code

| Part | Location |
|---|---|
| Request, verify, withdraw, status | `api/routes/parental_consent.py` |
| Both emails | `core/email_service.py` |
| Token, log, deletion | `core/age_verification.py` |
| The gate | `core/coppa_gate.py` |
| Version of the notice, asking again | `core/consent_notice.py` |
| Speaking to the tutor | `core/voice_input.py`, `api/routes/voice_input.py`, `docker/open-webui/voice_input.py` |
| Chat logins before and after consent | `core/closed_logins.py`, `api/closed_logins_worker.py` |
| Consent page | `api/static/dashboard/action-pages.js` |
| Tests | `tests/test_parental_consent_routes.py`, `tests/test_consent_direct_notice.py` |
