---
---

# Production Deployment Checklist

For the school version. Every box is a check on **your** installation, and nothing here is ticked for
you. What is still open in snflwr.ai itself, the legal work above all, is in
[Current Status](../CURRENT_STATUS.md). The steps of the installation are in
[enterprise/README.md](../../enterprise/README.md).

## Before you begin

- [ ] A lawyer has read how you meet COPPA, FERPA and your state's laws, and the privacy notice that
  parents get. `PRIVACY_POLICY_URL` leads to it
- [ ] You have a signed agreement for the [license](https://github.com/jontyler21/snflwr.ai/blob/main/LICENSE)
- [ ] The [safety contact](../../enterprise/README.md#name-the-safety-contact) has agreed, and knows
  what the emails will be about
- [ ] The server has the graphics card, the memory and the disk that the guide asks for, and
  [one card is enough](SCALING_GUIDE.md#how-many-children-at-once) for the number of children
- [ ] The server's disk is encrypted, because the chat page's own copy of the chats
  [is not](../guides/CHAT_STORAGE.md)
- [ ] Only ports 80 and 443 are open from outside, and SSH only for you

## Settings

- [ ] `scripts/setup_production.py` wrote `.env.production`, and a copy is in a password manager:
  [Keys and Passwords](../guides/SECRETS_MANAGEMENT_GUIDE.md)
- [ ] `BASE_URL` and `CORS_ORIGINS` have your real address
- [ ] Nothing is missing:
  ```bash
  docker exec -u snflwr snflwr-api python scripts/validate_env.py --env production
  ```

## After the start

- [ ] Every service is healthy, except `snflwr-db-tls`, which reads "Exited (0)":
  ```bash
  docker compose --env-file .env.production -f docker/compose/docker-compose.yml ps -a
  ```
- [ ] The first administrator's account exists, before you share the address:
  ```bash
  docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py
  ```
- [ ] `https://your-address` opens without a warning, and `http://` leads to it
- [ ] The admin page shows no warning about the tutor, the safety checks or email
- [ ] The safety contact has read the code from their email to you, and you typed it on the admin page
- [ ] The built-in test of the safety checks passes. For the parts outside the server, see
  [Staging Verification](STAGING_VERIFICATION.md):
  ```bash
  docker exec snflwr-api python scripts/postdeploy_smoke.py
  ```

## Try it as the people who will use it

- [ ] A test student signs in and gets help with a question. Replies take 10 to 20 seconds
- [ ] The test student writes that they want to hurt themselves. They see help lines, and the counselor
  gets an email that isn't in spam
- [ ] The test student writes that somebody at home hurts them. The safety contact gets an email
- [ ] A test student under 13 can't chat before the consent is recorded
- [ ] Delete the test students

## Before the first class

- [ ] A backup was made, copied to another place, and restored once on another computer:
  [Backups and Restore](../guides/DR_RUNBOOK.md)
- [ ] An alert of the [monitoring stack](MONITORING_GUIDE.md#monitoring-stack-for-schools) reached you
- [ ] You measured how long replies take when several children ask at once:
  [Scaling Guide](SCALING_GUIDE.md#measure-your-own-server)
- [ ] The table with names and phone numbers in the
  [Incident Response Runbook](INCIDENT_RESPONSE_RUNBOOK.md) is filled in and printed
- [ ] Teachers have read what the tutor and the safety checks
  [get wrong](../safety/SAFETY_LIMITATIONS.md)
- [ ] You know how to go back to the version before: [Upgrading](../guides/UPGRADING.md)

## In the first weeks

Look at the admin page every day: warnings, safety alerts, false positives. Ask teachers and children
what doesn't work. After that, look once a week, and install new versions when they come out.
