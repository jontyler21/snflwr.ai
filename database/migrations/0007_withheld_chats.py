"""0007 — chats that must not be shown to the child's parent.

When a child reports harm by someone at home, that chat is kept out of what the
parent can read (core/chat_recorder.py). A row here keeps the rest of the same chat
out as well, including after a restart. It holds a keyed hash of the chat and
nothing the child wrote. It is deleted with the child's profile.
Idempotent."""

revision = "0007"
name = "withheld_chats"

_TABLE = """
CREATE TABLE IF NOT EXISTS withheld_chats (
    chat_key TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS withheld_chats")
