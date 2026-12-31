"""0020 — changes of the privacy policy, and which adults were told (core/policy_notice.py).

A row in ``policy_notices`` for each adult who had an account when the change was announced.
It is deleted with the account, or with the announcement. Idempotent."""

revision = "0020"
name = "policy_changes"

_CHANGES = """
CREATE TABLE IF NOT EXISTS policy_changes (
    change_id TEXT PRIMARY KEY,
    what TEXT NOT NULL,
    takes_effect TEXT NOT NULL,
    announced_at TEXT NOT NULL
)
"""
_NOTICES = """
CREATE TABLE IF NOT EXISTS policy_notices (
    change_id TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    emailed_at TEXT,
    read_at TEXT,
    PRIMARY KEY (change_id, parent_id),
    FOREIGN KEY (change_id) REFERENCES policy_changes(change_id) ON DELETE CASCADE,
    FOREIGN KEY (parent_id) REFERENCES accounts(parent_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_CHANGES)
    cursor.execute(_NOTICES)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS policy_notices")
    cursor.execute("DROP TABLE IF EXISTS policy_changes")
