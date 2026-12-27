#!/usr/bin/env python3
"""Can snflwr.ai sign in to the chat page (Open WebUI)?

Deleting a child's chats, the retention period, closing a login until a parent consents
and making logins all need that (core/chat_page_access.py). The guarded upgrade asks this
before it keeps another version of the chat page. Run it in the API's container:

    docker exec -u snflwr snflwr-api python scripts/check_chat_page_access.py

Exit codes:
    0  yes
    3  not known: no administrator of snflwr.ai is one of the chat page yet
    1  no
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# pylint: disable=wrong-import-position
from core.chat_page_access import (  # noqa: E402
    ChatPageUnavailable,
    sign_in_administrator,
    sign_out,
)
from storage.database import DatabaseManager  # noqa: E402


def main() -> int:
    try:
        administrator = sign_in_administrator(DatabaseManager())
    except ChatPageUnavailable as exc:
        print(f"snflwr.ai cannot sign in to the chat page: {exc}", file=sys.stderr)
        return 1
    if administrator is None:
        print("No administrator of snflwr.ai is one of the chat page yet.")
        return 3
    sign_out(administrator)
    print("snflwr.ai can sign in to the chat page.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
