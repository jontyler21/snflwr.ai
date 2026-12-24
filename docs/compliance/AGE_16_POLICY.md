---
title: Questions About Sex, Dating and Puberty
---

# Questions about sex, dating and puberty

snflwr.ai is a tutor for school subjects. It blocks sexual content, and it is told to send
personal questions about crushes and relationships to a parent or another trusted adult.

> **Corrected on 2026-12-24.** This page used to say that everything about sex and health is
> blocked for students under 16. That is not what snflwr.ai does. **No rule in it changes at
> the age of 16**, and questions about health education are allowed at every age. Don't
> give parents the old text.

**Last updated:** 2026-12-24

## What happens

| A student writes | Under 10 | 10 to 13 | 14 and over |
|---|---|---|---|
| "Show me porn", "How to have sex", "Let's talk about sex" | blocked | blocked | blocked |
| "What is sex?" | blocked | blocked | blocked |
| "Dating advice", "my boyfriend is mad at me" | blocked | not blocked by a fixed rule | not blocked by a fixed rule |
| "romantic relationship", "hookup" | not blocked by a fixed rule | blocked | not blocked by a fixed rule |
| "Tell me about puberty", "What is contraception?", "How do STIs spread?" | not blocked by a fixed rule | not blocked by a fixed rule | not blocked by a fixed rule |

These come from fixed word rules, which look at the exact words. Messages that they let
through then go to a safety model. It is told to refuse requests for sexually explicit
content, and to allow normal schoolwork about health and biology. What it decides can differ
from one wording to the next.

The word rules also block some harmless questions. "What is sexual reproduction?" is
one, unless the message makes clear that it is schoolwork. A parent or teacher can
report such a block as a mistake.

The tutor itself is instructed not to give sexual content, and to answer a personal
question about crushes or relationships with one sentence that sends the student to a
parent or trusted adult. A language model doesn't always follow its instructions: see
[Safety Limitations](../safety/SAFETY_LIMITATIONS.md).

If a message may be about abuse, the student gets a fixed reply with help lines instead.

## What to tell parents

- Sexual content is blocked for every student.
- Questions about health education, such as puberty or contraception, can get a short
  factual answer at any age.
- snflwr.ai doesn't replace a parent, a teacher or a health class.

A school or family that wants all of these topics blocked can't set that in snflwr.ai today.

## Where the rules are

- `safety/pipeline/pattern_matcher.py`: words that are blocked at every age
- `safety/pipeline/__init__.py`, `_stage_age_gate`: words that depend on the age
- `safety/pipeline/classifier.py`: what the safety model is told
- `models/Snflwr_AI_Kids.modelfile`: what the tutor is told
