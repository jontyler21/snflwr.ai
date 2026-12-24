"""0010 — from which age and day a child's age is counted.

core/child_age.py raises child_profiles.age a whole year after it was entered. Both
columns stay empty until its first run, which starts the count: nobody wrote down when
the ages of older profiles were entered, and starting late is the safe side.
Idempotent."""

revision = "0010"
name = "childs_age"

_COLUMNS = (("age_counted", "INTEGER"), ("age_counted_since", "TEXT"))


def up(cursor, dialect):
    if dialect == "postgresql":
        for column, kind in _COLUMNS:
            cursor.execute(
                f"ALTER TABLE child_profiles ADD COLUMN IF NOT EXISTS {column} {kind}"
            )
        return
    # sqlite: ADD COLUMN has no IF NOT EXISTS.
    there = {row[1] for row in cursor.execute("PRAGMA table_info(child_profiles)")}
    for column, kind in _COLUMNS:
        if column not in there:
            cursor.execute(f"ALTER TABLE child_profiles ADD COLUMN {column} {kind}")


def down(cursor, dialect):
    for column, _ in _COLUMNS:
        cursor.execute(f"ALTER TABLE child_profiles DROP COLUMN {column}")
