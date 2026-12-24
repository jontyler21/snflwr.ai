#!/usr/bin/env python3
"""Say whether an address can be the adult outside the family.

Runs inside the API container, because only the API can read the accounts:

    echo "nurse@school.org" | docker exec -i snflwr-api python scripts/check_safety_contact.py -
    docker exec snflwr-api python scripts/check_safety_contact.py

With ``-`` the address is read from standard input, so that it is not in the process
list. Without it, the address in SAFETY_CONTACT_EMAIL is checked.

Exit codes: 0 usable, 4 somebody with an account here reads that mailbox, 5 no usable
address, and anything else means that it could not be checked.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

USABLE = 0
HAS_ACCOUNT = 4
NO_ADDRESS = 5


def main(argv: list[str]) -> int:
    from safety.safety_contact import SafetyContact, belongs_to_an_account

    if argv == ["-"]:
        address = sys.stdin.readline().strip()
    else:
        address = SafetyContact.address() or ""
    if "@" not in address:
        return NO_ADDRESS
    return HAS_ACCOUNT if belongs_to_an_account(address) else USABLE


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
