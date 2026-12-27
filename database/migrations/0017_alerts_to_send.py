"""0017 — emails to parents and safety contacts that the mail server has not taken yet.

A row is written when such an email is queued and deleted when it was sent, so that it
still goes out after the mail server was away for hours, or a restart
(safety/alerts_to_send.py). ``content`` is encrypted, so a row doesn't say whom the email is
for. It is deleted with the child's profile. Idempotent."""

revision = "0017"
name = "alerts_to_send"

_TABLE = """
CREATE TABLE IF NOT EXISTS alerts_to_send (
    alert_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    written_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_alerts_to_send_due ON alerts_to_send (due_at)"
    )


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS alerts_to_send")
