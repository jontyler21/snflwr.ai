"""The address of the adult who is told when a child reports harm at home.

Kept apart from safety/safety_contact.py, which needs the database, so that the code
that creates accounts can import it.
"""

from __future__ import annotations

import re
from typing import Optional

from config import system_config

_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# For a parent who signs up. Administrators get the reason.
ADDRESS_NOT_ALLOWED = "This email address can't be used for an account here"
ADDRESS_NOT_ALLOWED_ADMIN = (
    "SAFETY_CONTACT_EMAIL names this address. That adult must not have an account here, "
    "or nobody is told when a child reports harm by a parent. Use another address."
)


def contact_address() -> Optional[str]:
    """The configured address, or None when it is unset or unusable."""
    value = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
    return value if _ADDRESS.fullmatch(value) else None


def same_mailbox(address: str) -> str:
    """The address in a form that is equal for everything that reaches one mailbox."""
    local, _, domain = (address or "").strip().lower().rpartition("@")
    domain = domain.rstrip(".")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def is_contact_address(address: Optional[str]) -> bool:
    """True for the named adult's address, which nobody may use for an account.

    Neither signing up nor changing an address needs proof that it is one's own, and
    one account with it would stop the emails about every child here.
    """
    contact = contact_address()
    return (
        contact is not None
        and "@" in (address or "")
        and same_mailbox(address or "") == same_mailbox(contact)
    )
