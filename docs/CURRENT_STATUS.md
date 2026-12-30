---
title: Current Status (canonical)
last_updated: 2026-12-27
---

# snflwr.ai: current status

This page says how far snflwr.ai is, and is the one to trust if another page differs. We
wrote it ourselves. Nobody outside the project has audited, graded or certified snflwr.ai.

## In short

snflwr.ai can be installed at home and at a school. The newest version is on the
[releases](https://github.com/jontyler21/snflwr.ai/releases) page.
**It is not ready to be offered to families or schools**, for legal and business reasons:

- Its privacy policy, terms of service and school agreement are **drafts and not in effect**.
- No lawyer has reviewed the software or these documents.
- No business is registered. COPPA requires the notice to parents to name an operator with an
  address and telephone number.
- The [license](https://github.com/jontyler21/snflwr.ai/blob/main/LICENSE) lets nobody use the
  software without a signed agreement.
- No child-safeguarding professional has reviewed what a child in distress is told, or
  who hears about it.

The software has features that support COPPA and FERPA, such as parental consent, export,
deletion on a schedule and encryption. That is **not the same as complying with these
laws**.

## What has been tested

| What | How |
|---|---|
| Code | More than 5,650 automated tests, with 85% of the code covered, on SQLite and PostgreSQL |
| Install and upgrade | Home and school (Docker Compose), each version from the one before it |
| Install for one computer | From nothing to a child's first answers on Linux, with consent by email. On Windows also the whole home guide: setup, start, chats, an alert by email, stop, update, backup and restore, with a stand-in for the tutor and the graphics card, and with Docker in WSL 2 but without Docker Desktop. A Mac is only told that the tutor can't run there |
| Email | Through a mail server of our own (Postfix) with encrypted connections on ports 587 and 465 |
| Monitoring of the school version | With real Prometheus, Alertmanager and Grafana, up to the email about a fault |
| Tutor and safety models | On one computer with a 24 GB NVIDIA card. What they get wrong is in [Safety Limitations](safety/SAFETY_LIMITATIONS.md) |
| Kubernetes | The files in a small test cluster, without a graphics card |

## What has not been tested

- The install for one computer with the full-size tutor on a graphics card, and with
  Docker Desktop on Windows
- Email through a real mail provider such as Gmail
- Real iPhones, iPads and Android devices
- A real Kubernetes cluster, or more than one graphics card
- A school with many students at once
- Use by real children over a longer time

## Before the first family or school

1. Settle the license and register a business.
2. Have a lawyer finish the legal documents and review how consent works.
3. Have a child-safeguarding professional review the replies and alerts.
4. Set up email, name the safety contact, and test both.

More: [Parental Consent](compliance/COPPA_CONSENT_MECHANISM.md) and [Required
Disclosures](compliance/REQUIRED_DISCLOSURES.md) for the questions that are open,
[Security Controls](compliance/SECURITY_COMPLIANCE.md) for what is protected, and the
[releases](https://github.com/jontyler21/snflwr.ai/releases) for what changed.
