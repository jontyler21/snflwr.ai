---
---

# Who Can See a Child's Data

**Last updated:** 2026-12-24

How the server decides whose data an account may open. This describes the code. It is not
a legal statement: see [Current Status](../CURRENT_STATUS.md).

## The rule

Every request needs a signed-in session. The server then looks up who owns the profile,
chat, alert or note that was asked for, and compares that with the account of the session.
The dashboard's own checks are only for display: an account that calls the API directly is
refused in the same way.

| Account | Own children | Other families' children |
|---|---|---|
| Parent | Yes | No |
| Administrator | Yes | Yes |
| Child's chat login | No dashboard | No |

The checks are in `api/middleware/auth.py` (`VerifyParentAccess`, `VerifyProfileAccess`,
`VerifySessionAccess`, `VerifyAlertAccess`).

## How it is tested

`tests/test_routes_on_every_database.py` calls each route that opens a family's data from
another parent's account, on SQLite, SQLCipher and PostgreSQL. A new route that takes a
profile, chat or alert fails that test until it is listed there and refuses strangers.

## What this does not cover

- Some reports of harm are left out of what the parent sees. See
  [Safety Limitations](../safety/SAFETY_LIMITATIONS.md), section 6.
- The chat page (Open WebUI) keeps its own copy of the messages, with its own accounts.
  See [Chat Storage](../guides/CHAT_STORAGE.md).
- Whoever runs the server can reach its files and encryption keys.
- A parent who knows a child's chat password can sign in as that child.
