"""Search over encrypted messages, run for real on every database.

The index behind it used to be tested only against mocks. That hid that
PostgreSQL rejected every row, because nothing gave the row an id: the app logged
a warning, and search in the school version never found a message.

The fixtures come from tests/test_scheduled_jobs_databases.py: a throwaway
SQLite, SQLCipher and PostgreSQL database (the last needs POSTGRES_HOST).
"""

import pytest

from database.migrations import runner
from storage.conversation_store import ConversationStore
from storage.encryption import encryption_manager
from tests.test_scheduled_jobs_databases import (  # noqa: F401 - fixtures
    _ago,
    _chat,
    _family,
    _insert,
    db,
    postgres_database,
)


def _found(store, profile, text):
    return {c.conversation_id for c in store.search_conversations(profile, text)}


def _entries(database, message_id):
    (row,) = database.execute_query(
        "SELECT COUNT(*) AS n FROM message_search_index WHERE message_id = ?", (message_id,)
    )
    return row["n"]


def test_a_saved_message_can_be_found(db):  # noqa: F811
    ana, ben = _family(db, "ana"), _family(db, "ben")
    _chat(db, ana, "plants", _ago(hours=1))
    _chat(db, ben, "stars", _ago(hours=1))
    store = ConversationStore(db)

    store.add_message("plants", "user", "Why is photosynthesis green, green?")
    store.add_message("stars", "user", "Why are stars bright?")

    assert _found(store, ana, "Photosynthesis") == {"plants"}
    assert _found(store, ana, "bright") == set(), "found another child's conversation"
    assert _found(store, ben, "bright") == {"stars"}


def test_deleting_a_message_removes_it_from_search(db):  # noqa: F811
    # Migration 0002 leaves foreign keys off on the connection that ran it. The
    # app closes that connection after an upgrade, so do the same here.
    db.adapter.close()
    child = _family(db, "ana")
    _chat(db, child, "plants", _ago(hours=1))
    store = ConversationStore(db)
    message = store.add_message("plants", "user", "photosynthesis")
    assert _entries(db, message.message_id) == 1

    db.execute_write("DELETE FROM messages WHERE message_id = ?", (message.message_id,))

    assert _entries(db, message.message_id) == 0
    assert _found(store, child, "photosynthesis") == set()


def test_a_message_without_words_is_saved(db):  # noqa: F811
    child = _family(db, "ana")
    _chat(db, child, "maths", _ago(hours=1))
    message = ConversationStore(db).add_message("maths", "user", "2 + 2")
    assert _entries(db, message.message_id) == 0


@pytest.fixture
def before_0006(db):  # noqa: F811
    """A PostgreSQL database as it was before this fix, holding saved messages."""
    if db.db_type != "postgresql":
        pytest.skip("only PostgreSQL failed to index messages")
    db.execute_write("DROP TABLE message_search_index")
    db.execute_write("""
        CREATE TABLE message_search_index (
            id INTEGER PRIMARY KEY,
            message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
            conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL
        )
        """)
    db.execute_write("DELETE FROM schema_migrations WHERE version = '0006'")

    child = _family(db, "ana")
    _chat(db, child, "old", _ago(days=3))  # its own message "hi" is not encrypted
    for number in range(5):
        _insert(
            db,
            "messages",
            message_id=f"old-{number}",
            conversation_id="old",
            role="user",
            content=encryption_manager.encrypt_string(f"volcano number{number}"),
            timestamp=_ago(days=3),
        )
    return db, child


def test_messages_saved_before_the_fix_become_searchable(before_0006, monkeypatch):
    database, child = before_0006
    store = ConversationStore(database)
    store.add_message("old", "user", "glacier")  # what used to happen: saved, not indexed
    assert _found(store, child, "glacier") == set()

    monkeypatch.setattr("database.migrations.0006_message_search_index._BATCH", 2)
    assert runner.upgrade("head", manager=database) == ["0006"]
    database.adapter.close()

    for word in ("volcano", "number0", "number4", "glacier"):
        assert _found(store, child, word) == {"old"}
    assert _entries(database, "old-0") == 2
    assert _entries(database, "old") == 0, "unreadable text must stay out of the index"

    # New messages are numbered by the database from here on.
    store.add_message("old", "user", "tsunami")
    assert _found(store, child, "tsunami") == {"old"}


def test_an_interrupted_upgrade_continues(before_0006, monkeypatch):
    database, child = before_0006
    monkeypatch.setattr("database.migrations.0006_message_search_index._BATCH", 2)
    decrypt = encryption_manager.decrypt_string
    seen = []

    def stop_at_the_fourth(content):
        seen.append(content)
        if len(seen) == 4:
            raise KeyboardInterrupt
        return decrypt(content)

    with monkeypatch.context() as patch:
        patch.setattr(encryption_manager, "decrypt_string", stop_at_the_fourth)
        with pytest.raises(KeyboardInterrupt):
            runner.upgrade("head", manager=database)
    database.adapter.close()
    assert _entries(database, "old-0") == 2, "the finished batch was lost"
    assert _entries(database, "old-1") == 0

    assert runner.upgrade("head", manager=database) == ["0006"]
    database.adapter.close()

    for number in range(5):
        assert _entries(database, f"old-{number}") == 2
    assert _found(ConversationStore(database), child, "number4") == {"old"}
