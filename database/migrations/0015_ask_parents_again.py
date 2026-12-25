"""0015 — asks the parents of children under 13 again, because the consent email changed.

Each record of a consent now says which version of the email it is about. Consents so far
are for version 1, and version 2 names people who can receive data and that version 1 left
out. So the chat of a child under 13 is closed until a parent or the school consents to
version 2 (core/consent_notice.py). Nothing is deleted, and children of 13 or older are not
affected: the consent rule doesn't look at them.

``coppa_verified`` was also set for a child who was 13 or older when the profile was made.
That is no consent, and it would have counted as one after a correction of the age.
Idempotent, and run once."""

from core.consent_notice import ask_again

revision = "0015"
name = "ask_parents_again"


def up(cursor, dialect):
    if dialect == "postgresql":
        cursor.execute(
            "ALTER TABLE parental_consent_log "
            "ADD COLUMN IF NOT EXISTS notice_version INTEGER"
        )
    else:
        # sqlite: ADD COLUMN has no IF NOT EXISTS.
        there = {
            row[1] for row in cursor.execute("PRAGMA table_info(parental_consent_log)")
        }
        if "notice_version" not in there:
            cursor.execute(
                "ALTER TABLE parental_consent_log ADD COLUMN notice_version INTEGER"
            )
    ask_again(cursor)


def down(cursor, dialect):
    cursor.execute(
        "UPDATE child_profiles "
        "SET coppa_verified = COALESCE(parental_consent_given, FALSE)"
    )
    cursor.execute("ALTER TABLE parental_consent_log DROP COLUMN notice_version")
