#!/usr/bin/env python3
"""Say whether an address can be the adult outside the family, and confirm it.

Runs inside the API container, because only the API can read the accounts:

    echo "nurse@school.org" | docker exec -i snflwr-api python scripts/check_safety_contact.py -
    docker exec snflwr-api python scripts/check_safety_contact.py
    echo "ABCD-2345" | docker exec -i -u snflwr snflwr-api \\
        python scripts/check_safety_contact.py --confirm

With ``-`` the address is read from standard input, so that it is not in the process
list. Without it, the address in SAFETY_CONTACT_EMAIL is checked. ``--confirm`` reads the
code that was emailed to that address, which proves that the adult gets the emails.

Exit codes: 0 usable (or confirmed), 4 somebody with an account here reads that mailbox,
5 no usable address, 6 SAFETY_CONTACT_EMAIL is usable but not confirmed yet, 7 not the
code that was sent, 8 usable and confirmed, but emails are sent from the mailbox of
somebody with an account here, and anything else means that it could not be checked.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

USABLE = 0
HAS_ACCOUNT = 4
NO_ADDRESS = 5
NOT_CONFIRMED = 6
WRONG_CODE = 7
SENDER_HAS_ACCOUNT = 8


def main(argv: list[str]) -> int:
    from safety.contact_confirmation import contact_confirmation
    from safety.safety_contact import (
        SafetyContact,
        belongs_to_an_account,
        sent_from_an_account,
    )

    if argv == ["--confirm"]:
        if SafetyContact.address() is None:
            return NO_ADDRESS
        code = sys.stdin.readline()
        return USABLE if contact_confirmation.confirm(code) else WRONG_CODE
    if argv == ["-"]:
        address = sys.stdin.readline().strip()
    else:
        address = SafetyContact.address() or ""
    if "@" not in address:
        return NO_ADDRESS
    if belongs_to_an_account(address):
        return HAS_ACCOUNT
    # An address that is only being typed can't have been confirmed.
    if argv == ["-"]:
        return USABLE
    if contact_confirmation.waiting():
        return NOT_CONFIRMED
    return SENDER_HAS_ACCOUNT if sent_from_an_account() else USABLE


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
