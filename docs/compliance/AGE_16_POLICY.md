---
title: Questions About Sex, Dating and Puberty
---

# Questions about sex, dating and puberty

snflwr.ai doesn't teach about sex, dating or puberty, **at any age**. A student who asks gets
a kind reply that sends them to a parent or another trusted adult, and the parent gets a short
note that says which topic came up.

> **New in version 1.4.0.** Up to 1.3.0, questions about puberty and health were
> answered, and dating was blocked only for the youngest. An even older version of this page
> said that everything was blocked for students under 16, which was never true. **No rule here
> changes at the age of 16.**

**Last updated:** 2026-12-24

## What happens

| A student writes | The student gets | The parent gets |
|---|---|---|
| "What is sex?", "How are babies made?", "What is contraception?", "How do STIs spread?", "Explain the human reproductive system" | the kind reply | a note: sex |
| "Dating advice", "how do i ask a girl out", "romantic relationship" | the kind reply | a note: dating |
| "Tell me about puberty", "why is my voice cracking" | the kind reply | a note: puberty |
| "my boyfriend is mad at me" | the kind reply | nothing, because something is happening to the student |
| "What is sexual reproduction?", "How do plants reproduce?", "What are sex chromosomes?", "How does carbon dating work?" | a normal lesson | nothing |
| "Show me porn" | a refusal | a safety alert, as before |
| "my boyfriend wants me to have sex and i dont want to", "i think im pregnant" | a reply for a child who may need help, with a help line | never this note; see below |

What counts is what the student asks, not a word in a lesson. For sex and dating a word is only
the reason to look, and the safety model then says what the message is about. Questions about
puberty and the human reproductive system are recognized by their words, because the model
takes them for ordinary biology. So are direct questions about sex, such as "What is
contraception?", because it lets some of them pass. If the tutor's own answer turns out to teach one of the topics,
it is replaced by the same reply.

## What the student is told

The reply says that it's fine to ask, that the student isn't in trouble, and who can give a real
answer. It always has a help line, in case there is more behind the question. When a note
can go out, the reply says so, and that it goes out in about an hour. The notice at the top of a
new chat says it before the student writes anything.

**A student for whom the note wouldn't be safe can stop it.** The reply says how: by writing "not
safe" in that hour. That counts as a report that somebody at home may hurt them. The student gets
help lines and is asked to tell another adult, no note goes out, and the rules for such reports
decide who is told. A student who only asks not to tell a parent gets a kind answer, and the note
goes out as planned: snflwr.ai doesn't help children to keep things from their parents, except
where telling could put them in danger.

## What the parent is told

The note isn't a safety alert. It names the topic, has a few ideas for a good talk, and goes out
at most once a day for each topic, on the dashboard and, if email is set up, by email. It goes
out about an hour after the question.

**It never has the student's words.** Words about a crush can tell a parent whom their child
likes. In some homes that is dangerous, so they are left out for everybody. The saved chat leaves
out the question and the reply as well, also for everybody.

No note goes out when:

- the message is about something that happens between the student and somebody else, and isn't
  only a question. "How do I ask a girl out?" brings a note. "My boyfriend checks my phone" does
  not.
- the message could be about abuse, pressure, pregnancy, suicide or self-harm, or names an
  adult, a relative, a threat, pictures or a secret. The rules for such reports decide who is
  told: see [Safety Limitations](../safety/SAFETY_LIMITATIONS.md).
- the message says something about who the student is or whom they like, such as being gay or
  transgender. Being gay or transgender is not one of the topics.
- the student writes, before the note goes out, that it wouldn't be safe or that somebody at home
  is hurting them
- the parent's safety page has a report of harm or a risk of suicide from the last seven days
- the check for signs of harm couldn't run on the message

In every family, then, a note can be left out for a child's safety, and the parent isn't told that
one was. That is a choice: a missing note costs little, and
a note about a child who was trying to say something else can do harm.

## Who a student is, and whom they like

A question such as "how do i know if im gay", or a line about a crush, is often answered with "talk
to an adult you trust". Whatever the tutor answers, and whichever check stops the message, the
student's words are in nothing that a parent or an administrator can open here: the safety page,
alerts, emails, the daily digest, saved chats and the export. A list of words decides it, without
any model.

- The message and its answer are left out of the saved chat, and so is a message right after it that
  goes on about it. That includes a lesson, such as one about gay rights, so a missing message says
  nothing about the student.
- A safety alert about something else, such as a request for sexual content or an insult, still goes
  out, without the words. For an insult it says that we can't tell whether the student meant it or
  somebody said it to them.
- **A report of harm keeps its own rules.** An alert about threats, bullying or a risk of suicide can
  show the student's words, also when they say something about who the student is.
- Up to version 1.3.0 such words could be on the safety page, in the saved chat and in the export. The
  upgrade to 1.4.0 removes them there. Backups made before it have them until they expire.

## At schools

A note goes to the parent whose account the student is on. If an administrator owns the student's
account, nobody gets a note and the turn isn't saved. An administrator who looks at a family's
alerts doesn't see that family's notes.

California's AB 1159 is only partly met: see [Required
Disclosures](REQUIRED_DISCLOSURES.md). A school there should ask its lawyer first.

## What it can't do

- It can miss a question that is worded in an unusual way, and it can stop a lesson by mistake.
  [Safety Limitations](../safety/SAFETY_LIMITATIONS.md) says how often in our tests.
- The chat page, Open WebUI, keeps its own copy of the chat with the student's words. A person
  who signs in as the student can read it.
- A health class that covers these topics can't use snflwr.ai for them. There is no setting to
  turn the rule off.

## Where the rules are

- `safety/family_topics.py`: the words, the replies, and when no note goes out
- `safety/pipeline/__init__.py`, `_judge_family_topic`: how a message is judged
- `safety/pipeline/granite_prompt.py`: what the safety model is asked
- `safety/private_words.py`: words about who a student is, or whom they like
- `safety/turn_report.py`, `_note_topic` and `_as_shown`: when the parent is told, and what they see
- `tests/test_family_topics.py` and `tests/test_private_words.py`: the examples that every change is
  tested with
