"""0006 gives the school database what only the home one had.

A table for reports of wrongly blocked messages, and message search that works, also
for messages saved before. Schools may already hold data, so each test upgrades a
database that the version before left behind.
"""

import pytest

from database.migrations import runner
from storage.conversation_store import ConversationStore
from storage.database import DatabaseManager
from storage.encryption import encryption_manager

BATCH = "database.migrations.0006_school_reports_and_message_search._BATCH"

NOW = "2026-12-24T00:00:00+00:00"


def _fill(manager):
    """One child with one saved message."""
    manager.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at)"
        " VALUES ('p1', 'ana', 'x', 'd1', ?)",
        (NOW,),
    )
    manager.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, created_at)"
        " VALUES ('c1', 'p1', 'x', 9, '4th', ?)",
        (NOW,),
    )
    manager.execute_write(
        "INSERT INTO sessions (session_id, profile_id, started_at) VALUES ('s1', 'c1', ?)",
        (NOW,),
    )
    manager.execute_write(
        "INSERT INTO conversations (conversation_id, session_id, profile_id, created_at,"
        " updated_at) VALUES ('talk', 's1', 'c1', ?, ?)",
        (NOW, NOW),
    )
    manager.execute_write(
        "INSERT INTO messages (message_id, conversation_id, role, content, timestamp)"
        " VALUES ('m1', 'talk', 'user', 'x', ?)",
        (NOW,),
    )


@pytest.fixture
def school(postgres_database):
    """A school database as the previous version left it, with one saved message."""
    manager = DatabaseManager(db_path=postgres_database, db_type="postgresql")
    runner.upgrade("0005", manager=manager)
    _fill(manager)
    yield manager
    manager.adapter.shutdown_pool()
    DatabaseManager._instances.pop(f"postgresql:{postgres_database}", None)


def _index(db, token, row_id=None):
    if row_id is None:
        db.execute_write(
            "INSERT INTO message_search_index (message_id, conversation_id, token_hash)"
            " VALUES ('m1', 'talk', ?)",
            (token,),
        )
    else:
        db.execute_write(
            "INSERT INTO message_search_index VALUES (?, 'm1', 'talk', ?)",
            (row_id, token),
        )


def _indexed(db):
    rows = db.execute_query("SELECT id, token_hash FROM message_search_index")
    return {r["id"]: r["token_hash"] for r in rows}


def test_upgrade_keeps_existing_rows_and_numbers_after_them(school):
    _index(school, "old", row_id=1)
    _index(school, "older", row_id=7)

    assert runner.upgrade("0006", manager=school) == ["0006"]

    _index(school, "new")
    assert _indexed(school) == {1: "old", 7: "older", 8: "new"}
    assert len(school.execute_query("SELECT * FROM messages")) == 1


def test_upgrade_of_an_empty_index_starts_at_one(school):
    runner.upgrade("0006", manager=school)
    _index(school, "first")
    assert _indexed(school) == {1: "first"}


def test_running_it_again_changes_nothing(school):
    runner.upgrade("0006", manager=school)
    _index(school, "first")
    report = school.insert_false_positive("c1", "battle", "violence", "[]")

    school.execute_write("DELETE FROM schema_migrations WHERE version = '0006'")
    assert runner.upgrade("0006", manager=school) == ["0006"]

    _index(school, "second")
    assert _indexed(school) == {1: "first", 2: "second"}
    assert [r["id"] for r in school.get_false_positives()] == [report]


def test_deleting_a_child_deletes_the_reports_about_them(school):
    runner.upgrade("0006", manager=school)
    school.insert_false_positive("c1", "battle", "violence", "[]")
    school.execute_write("DELETE FROM child_profiles WHERE profile_id = 'c1'")
    assert school.get_false_positives(reviewed=True) == []


def _save(db, message_id, text):
    db.execute_write(
        "INSERT INTO messages (message_id, conversation_id, role, content, timestamp)"
        " VALUES (?, 'talk', 'user', ?, ?)",
        (message_id, encryption_manager.encrypt_string(text), NOW),
    )


def _words(db, message_id):
    return len(
        db.execute_query(
            "SELECT id FROM message_search_index WHERE message_id = ?", (message_id,)
        )
    )


def _found(db, word):
    talks = ConversationStore(db).search_conversations("c1", word)
    return [t.conversation_id for t in talks]


def test_messages_saved_before_become_searchable(school, monkeypatch):
    for number in range(5):
        _save(school, f"old-{number}", f"volcano number{number}")
    # What used to happen: the message was saved, and its words were refused.
    ConversationStore(school).add_message("talk", "user", "glacier")
    assert _found(school, "glacier") == []

    monkeypatch.setattr(BATCH, 2)
    runner.upgrade("0006", manager=school)

    for word in ("volcano", "number0", "number4", "glacier"):
        assert _found(school, word) == ["talk"]
    assert _words(school, "old-0") == 2
    assert _words(school, "m1") == 0, "unreadable text must stay out of the index"


def test_an_interrupted_upgrade_continues(school, monkeypatch):
    for number in range(5):
        _save(school, f"old-{number}", f"volcano number{number}")
    monkeypatch.setattr(BATCH, 2)
    decrypt = encryption_manager.decrypt_string
    seen = []

    def stop_at_the_fourth(content):
        seen.append(content)
        if len(seen) == 4:
            raise ConnectionError("the server was stopped")
        return decrypt(content)

    with monkeypatch.context() as patch:
        patch.setattr(encryption_manager, "decrypt_string", stop_at_the_fourth)
        with pytest.raises(ConnectionError):
            runner.upgrade("0006", manager=school)
    assert _words(school, "old-0") == 2, "the finished batch was lost"
    assert _words(school, "old-1") == 0

    assert runner.upgrade("0006", manager=school) == ["0006"]
    assert [_words(school, f"old-{n}") for n in range(5)] == [2] * 5


def test_home_database_keeps_its_data(tmp_path):
    path = tmp_path / "home.db"
    manager = DatabaseManager(db_path=path, db_type="sqlite")
    try:
        runner.upgrade("0005", manager=manager)
        _fill(manager)
        _index(manager, "word")
        report = manager.insert_false_positive("c1", "battle", "violence", "[]")

        assert runner.upgrade("0006", manager=manager) == ["0006"]

        assert _indexed(manager) == {1: "word"}
        assert [r["id"] for r in manager.get_false_positives()] == [report]
    finally:
        manager.adapter.close()
        DatabaseManager._instances.pop(f"sqlite:{path}", None)
