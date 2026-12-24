"""Short codes that prove that somebody reads the mailbox an email was sent to.

A code and not a link: a home server is often reached only from inside the home, while
the email may be opened on a phone or by somebody who lives elsewhere.
"""

from __future__ import annotations

import hmac
import secrets

# Without 0, 1, I, L, O and U, which are misread or misheard over the phone.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_LENGTH = 8


def new_code() -> str:
    """Eight random characters, written as ``ABCD-2345``."""
    code = "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))
    return f"{code[:4]}-{code[4:]}"


def as_typed(code: str) -> str:
    """The code without the hyphen, spaces and small letters that people type."""
    return "".join(c for c in (code or "").upper() if c.isalnum())


def same_code(typed: str, sent: str) -> bool:
    wanted = as_typed(sent)
    return bool(wanted) and hmac.compare_digest(
        as_typed(typed).encode(), wanted.encode()
    )
