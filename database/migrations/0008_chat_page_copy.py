"""0008 — follow the chat page's own copy of children's chats.

Open WebUI keeps every chat in its own database (core/chat_page_copy.py).

* chat_page_deletions: accounts there that must go because the child's profile was
  deleted. A row stays until Open WebUI confirms that the account is gone. An adult
  who made a profile for their own account keeps it and loses the chats (chats_only).
* chat_page_checks: when an account may next hold a chat past its retention period,
  so that the nightly cleanup asks only about those.

Both hold Open WebUI's id of the account and nothing the child wrote. They have no
foreign key: a deletion has to outlive the profile it came from.
Idempotent."""

revision = "0008"
name = "chat_page_copy"

_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS chat_page_deletions (
        owui_user_id TEXT PRIMARY KEY,
        requested_at TEXT NOT NULL,
        chats_only BOOLEAN NOT NULL DEFAULT FALSE,
        attempts INTEGER NOT NULL DEFAULT 0,
        last_attempt_at TEXT,
        last_error TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_page_checks (
        owui_user_id TEXT PRIMARY KEY,
        due_at TEXT NOT NULL
    )
    """,
)


def up(cursor, dialect):
    for table in _TABLES:
        cursor.execute(table)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS chat_page_checks")
    cursor.execute("DROP TABLE IF EXISTS chat_page_deletions")
