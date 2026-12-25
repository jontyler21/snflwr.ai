"""0012 — the notes to parents about sex, dating and puberty that still wait.

Such a note goes out an hour after the child asked, so that a child for whom it wouldn't
be safe can say so first (safety/topic_notes.py). A row holds the topic and the time, and
nothing the child wrote. It is deleted when the note goes out or is stopped, and with the
child's profile. Idempotent."""

revision = "0012"
name = "planned_topic_notes"

_TABLE = """
CREATE TABLE IF NOT EXISTS planned_topic_notes (
    profile_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    due_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, topic),
    FOREIGN KEY (profile_id) REFERENCES child_profiles(profile_id) ON DELETE CASCADE
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS planned_topic_notes")
