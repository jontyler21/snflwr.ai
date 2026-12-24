"""0009 — what is about to be deleted, and since when that is known.

Some records only go after the parent had 30 days to react, and a deletion that
could not be finished has to be tried again (core/retention.py, core/child_deletion.py).
One row per item:

* incident: a safety record that nobody marked as reviewed.
* note: a study note that has not changed for almost a year.
* consent: the profile of a child under 13 that waits for a parent's consent.
* deleted_folder: the study notes of a deleted child that are still on disk.
* stray_folder: a folder of study notes that belongs to no profile.

``since`` is when the parent was first told, or when the deletion was asked for.
``item`` is a number, an id or a hash of a file name, never what a child
wrote. There is no foreign key: a deletion has to outlive the profile it came from.
Idempotent."""

revision = "0009"
name = "deletion_notices"

_TABLE = """
CREATE TABLE IF NOT EXISTS deletion_notices (
    kind TEXT NOT NULL,
    item TEXT NOT NULL,
    profile_id TEXT,
    since TEXT NOT NULL,
    emailed_at TEXT,
    PRIMARY KEY (kind, item)
)
"""


def up(cursor, dialect):
    cursor.execute(_TABLE)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS deletion_notices")
