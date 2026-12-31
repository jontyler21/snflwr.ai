---
title: Telling parents that the privacy policy changes
---

# Telling parents that the privacy policy changes

Parents should hear of a change before it takes effect. snflwr.ai can tell them on their dashboard
and by email. This guide is for whoever runs snflwr.ai. It is no legal advice.

1. Sign in to the admin dashboard and open **Privacy Policy**.
2. Write what changes, in plain words. Everybody reads the same text, so write no names.
3. Choose the day on which it takes effect. The page suggests 30 days from now.
4. Press **Tell parents** and confirm.

Everybody who has a parent account at that moment then sees the notice on their Overview until they
press **I have read this**. If email is on, each of them also gets one email. That includes parents
who want no alerts by email. An email that can't be sent is tried again every day.

The page shows how many were told, emailed and have confirmed. **Take back** removes a notice from
the dashboards. Emails that went out stay where they are.

## Who is not told

- **Families of students who have no parent account here.** In a school, students from the class
  list belong to an administrator. The page says how many there are. Tell their families yourself.
- Students. Tell those who may decide for themselves in another way.
- Parents who make an account later. They read the policy as it is then.

## Children under 13

A notice is not consent. If something changes in what is collected, how it is used or who receives
it, the law can require the consent of the parents again. snflwr.ai asks them again by itself only
when a new version changes the consent email ([how consent works](../compliance/COPPA_CONSENT_MECHANISM.md)).
Ask a lawyer before you change a policy.

## The address of the policy

The notice links to `PRIVACY_POLICY_URL` from the settings file. Without it, there is no link.

## A change that comes with a new version

When the policy of the software itself changes, the version brings the notice along. It then shows
up within a day after the update, and the change takes effect 30 days later. Whoever prepares such
a version adds it to `SHIPPED` in `core/policy_notice.py`, which says how.
