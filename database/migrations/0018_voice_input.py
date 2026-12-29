"""0018 — which children may speak to the tutor instead of typing (core/voice_input.py).

No row means no: nobody has a microphone until a parent or the school allows it. ``method``
says how that was done. The row is deleted when it is taken back, and with the child's
profile. Idempotent."""

revision = "0018"
name = "voice_input"

_TABLE = """
CREATE TABLE IF NOT EXISTS voice_permissions (
    profile_id TEXT PRIMARY KEY,
    allowed_by TEXT NOT NULL,
    allowed_at TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN ('email_plus', 'institutional', 'dashboard')),
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS voice_permissions")
