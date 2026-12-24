"""Search over encrypted messages, run for real on every database.

The index behind it used to be tested only against mocks. That hid that
PostgreSQL rejected every row, because nothing gave the row an id: the app logged
a warning, and search in the school version never found a message.

Each test runs on every database in conftest.py's ``each_database``.
"""

import pytest

from storage.conversation_store import ConversationStore
from tests.test_scheduled_jobs_databases import _ago, _chat, _family


@pytest.fixture
def db(each_database):
    return each_database


def _found(store, profile, text):
    return {c.conversation_id for c in store.search_conversations(profile, text)}


def _entries(database, message_id):
    (row,) = database.execute_query(
        "SELECT COUNT(*) AS n FROM message_search_index WHERE message_id = ?",
        (message_id,),
    )
    return row["n"]


def test_a_saved_message_can_be_found(db):
    ana, ben = _family(db, "ana"), _family(db, "ben")
    _chat(db, ana, "plants", _ago(hours=1))
    _chat(db, ben, "stars", _ago(hours=1))
    store = ConversationStore(db)

    store.add_message("plants", "user", "Why is photosynthesis green, green?")
    store.add_message("stars", "user", "Why are stars bright?")

    assert _found(store, ana, "Photosynthesis") == {"plants"}
    assert _found(store, ana, "bright") == set(), "found another child's conversation"
    assert _found(store, ben, "bright") == {"stars"}


def test_deleting_a_message_removes_it_from_search(db):
    child = _family(db, "ana")
    _chat(db, child, "plants", _ago(hours=1))
    store = ConversationStore(db)
    message = store.add_message("plants", "user", "photosynthesis")
    assert _entries(db, message.message_id) == 1

    db.execute_write("DELETE FROM messages WHERE message_id = ?", (message.message_id,))

    assert _entries(db, message.message_id) == 0
    assert _found(store, child, "photosynthesis") == set()


def test_a_message_without_words_is_saved(db):
    child = _family(db, "ana")
    _chat(db, child, "maths", _ago(hours=1))
    message = ConversationStore(db).add_message("maths", "user", "2 + 2")
    assert _entries(db, message.message_id) == 0
