"""0016 — forget the administrators' sign-ins to the chat page.

snflwr.ai signs in to the chat page anew each time now (core/chat_page_access.py), so
nothing reads the stored ones any more. The column stays, because an older release still
writes to it after going back. Idempotent."""

revision = "0016"
name = "no_stored_chat_page_tokens"


def up(cursor, dialect):
    cursor.execute("UPDATE accounts SET owui_token = NULL WHERE owui_token IS NOT NULL")


def down(cursor, dialect):
    # An older release stores a new one when an administrator signs in to /admin.
    pass
