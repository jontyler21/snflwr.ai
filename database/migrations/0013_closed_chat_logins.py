"""0013 — which chat page accounts are closed until a parent consents.

core/closed_logins.py keeps a child under 13 out of the chat page while consent is
missing, and lets them in once it is given. The table says which accounts it closed, so
that it never opens one that an administrator closed by hand.

It holds Open WebUI's id of the account and nothing about the child. No foreign key, as
for the tables of 0008. Idempotent."""

revision = "0013"
name = "closed_chat_logins"


def up(cursor, dialect):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS closed_chat_logins (
            owui_user_id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            since TEXT NOT NULL,
            last_error TEXT
        )
        """)


def down(cursor, dialect):
    cursor.execute("DROP TABLE IF EXISTS closed_chat_logins")
