#!/usr/bin/env python3
"""Bring children's logins and chats from Open WebUI to our own student page.

What it does, and what it leaves, is in core/chats_to_student_page.py. Run it where
snflwr-api runs, while Open WebUI and the student page both run:

    STUDENT_PAGE_URL=http://127.0.0.1:3100 python scripts/chats_to_student_page.py

The student page needs STUDENT_PAGE_OPEN_WEBUI_URL for it, so that children can sign in
there with the password that they have. This prints the sign-in name of each child who is
done.

Exit codes:
    0  everything is there
    1  something is missing. The output says what. It can be run again
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# pylint: disable=wrong-import-position
from core.chat_page_copy import ChatPageUnavailable  # noqa: E402
from core.chats_to_student_page import (  # noqa: E402
    StudentPage,
    StudentPageUnavailable,
    move_children,
)
from storage.database import DatabaseManager  # noqa: E402


def main() -> int:
    url = os.getenv("STUDENT_PAGE_URL", "").strip()
    key = os.getenv("INTERNAL_API_KEY", "").strip()
    if not url or not key:
        print("Set STUDENT_PAGE_URL and INTERNAL_API_KEY first.", file=sys.stderr)
        return 1
    failed = 0
    try:
        with StudentPage(url, key) as student_page:
            for moved in move_children(DatabaseManager(), student_page):
                if moved.problem is None:
                    print(moved.name, flush=True)
                else:
                    failed += 1
                    who = moved.name or moved.user_id
                    print(f"NOT COMPLETE: {who}: {moved.problem}", file=sys.stderr)
    except (ChatPageUnavailable, StudentPageUnavailable) as exc:
        print(f"Stopped: {exc} Run this again.", file=sys.stderr)
        return 1
    if failed:
        print(f"{failed} logins are not complete. Run this again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
