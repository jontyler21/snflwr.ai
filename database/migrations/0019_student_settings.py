"""0019 — what a student has set for themselves (core/student_settings.py).

No row, or NULL in a column, means that the student changed nothing. The row is deleted
with the child's profile. Idempotent."""

revision = "0019"
name = "student_settings"

_TABLE = """
CREATE TABLE IF NOT EXISTS student_settings (
    profile_id TEXT PRIMARY KEY,
    daily_limit_minutes INTEGER CHECK (daily_limit_minutes BETWEEN 1 AND 1440),
    break_minutes INTEGER CHECK (break_minutes BETWEEN 1 AND 1440),
    remembers BOOLEAN NOT NULL DEFAULT TRUE,
    fresh_since TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS student_settings")
