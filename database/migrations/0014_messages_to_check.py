"""0014 — messages from children that the full safety check has not read yet.

The check runs beside the tutor (safety/disclosure_queue.py). A row is written when it
begins and deleted when it has answered, so that a message is still checked after a model
that was too slow, or a restart (safety/unchecked.py). Every message gets a row, and
``content`` is encrypted, so a row says nothing about what a child wrote. It is deleted
with the child's profile. ``save_chat`` is false once an administrator has deleted the
chats of that time.

A report of harm can wait there for the answer to who did it. Until then its chat is kept
out of what the parent can read. ``chats_on_hold`` has a row for each message that a chat
waits for, and ``withheld_chats.for_good`` is false while they are the only reason.
Idempotent."""

revision = "0014"
name = "messages_to_check"

_TABLE = """
CREATE TABLE IF NOT EXISTS messages_to_check (
    message_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    written_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    save_chat BOOLEAN NOT NULL DEFAULT TRUE,
    content TEXT NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""

_ON_HOLD = """
CREATE TABLE IF NOT EXISTS chats_on_hold (
    message_id TEXT PRIMARY KEY,
    chat_key TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)
    cursor.execute(_ON_HOLD)
    if dialect == "postgresql":
        cursor.execute(
            "ALTER TABLE withheld_chats "
            "ADD COLUMN IF NOT EXISTS for_good BOOLEAN NOT NULL DEFAULT TRUE"
        )
    # sqlite: ADD COLUMN has no IF NOT EXISTS.
    elif "for_good" not in {
        row[1] for row in cursor.execute("PRAGMA table_info(withheld_chats)")
    }:
        cursor.execute(
            "ALTER TABLE withheld_chats "
            "ADD COLUMN for_good BOOLEAN NOT NULL DEFAULT TRUE"
        )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_to_check_due "
        "ON messages_to_check (due_at)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_chats_on_hold_chat ON chats_on_hold (chat_key)"
    )


def down(cursor, dialect):
    cursor.execute("ALTER TABLE withheld_chats DROP COLUMN for_good")
    cursor.execute("DROP TABLE IF EXISTS chats_on_hold")
    cursor.execute("DROP TABLE IF EXISTS messages_to_check")
