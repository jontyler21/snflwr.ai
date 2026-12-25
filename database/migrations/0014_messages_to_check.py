"""0014 — messages from children that the full safety check has not read yet.

The check runs beside the tutor (safety/disclosure_queue.py). A row is written when it
begins and deleted when it has answered, so that a message is still checked after a model
that was too slow, or a restart (safety/unchecked.py). Every message gets a row, and
``content`` is encrypted, so a row says nothing about what a child wrote. It is deleted
with the child's profile. ``save_chat`` is false once an administrator has deleted the
chats of that time.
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


def up(cursor, dialect):
    cursor.execute(_TABLE)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_to_check_due "
        "ON messages_to_check (due_at)"
    )


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS messages_to_check")
