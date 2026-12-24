---
title: What Changes With a Child's Age
---

# What changes with a child's age

Most safety rules are the same for every student. A few depend on the **age** in the child's
profile, which the parent or school enters. The grade is stored too, but no safety rule
uses it.

**The age goes up by itself, a whole year after somebody entered it.** snflwr.ai doesn't ask a
parent for the birthday, so it waits until the child is certainly older: up to a year late, and
never early. Change the age on the birthday to keep it exact. The grade doesn't go up by itself.

> **Corrected on 2026-12-24.** This page used to describe a filter for Open WebUI that works by
> grade. snflwr.ai doesn't install that filter.

**Last updated:** 2026-12-24

## Rules that depend on the age

| Age | Also blocked, by fixed word rules |
|---|---|
| Under 10 | horror and scary stories, films or games; anything "for adults"; asking about alcohol, tobacco, vaping or marijuana |
| 10 and over | nothing more than for every student |

If the age isn't known, only the rules for every student apply.

A child **under 13** can't use the tutor before a parent consents: see [Parental
Consent](../compliance/COPPA_CONSENT_MECHANISM.md).

## Rules for every student

Violence, weapons, drugs, self-harm, sexual content, hate, personal details and attempts to
trick the tutor are checked at every age, by word rules and by a safety model. Politics
and religion are sent back to schoolwork unless the message is clearly about a school
subject. Sex, dating and puberty aren't taught at any age, and the parent gets a short note
when a student asks. [Request Flow and Safety
Pipeline](../architecture/REQUEST_FLOW_AND_SAFETY.md) describes the steps, [Questions About
Sex, Dating and Puberty](../compliance/AGE_16_POLICY.md) those topics, and [Safety
Limitations](SAFETY_LIMITATIONS.md) what gets through or is blocked by mistake.

## If the age is wrong

The rules follow the age that was entered, and nothing checks it. A parent can correct it
under **Children** in the parent dashboard, and a school in the admin dashboard. From then on
the corrected age counts, also if a stored date of birth says something else.

The form in the parent dashboard asks for the age. A school's import of families asks for the
date of birth and stores it encrypted. Such a child's age goes up the day after the birthday.

## Turning 13

From 13, the consent rule for younger children no longer applies. The age gets there by
itself only if the consent was given before. A child whose parent hasn't consented stays 12 until
a parent or the school changes the age.

After an update from a version that didn't raise ages, the year counts from the first day of the new
version. Check the ages once after the update.

## The filter for Open WebUI

`openwebui_safety_filter_age_adaptive.py` is an extra filter that an administrator can add
to Open WebUI by hand. It works by word lists only. snflwr.ai doesn't need it: every message
goes through the checks above first.
