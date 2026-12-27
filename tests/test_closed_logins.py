"""A child who still needs a parent's consent can't write in the chat page.

Open WebUI is replaced by a small server that keeps its rules (fake_chat_page.py). The
database is real, one of each kind that is deployed.
"""

from datetime import datetime, timedelta, timezone

import pytest

from api import closed_logins_worker as worker
from core import chat_page_copy, child_deletion, closed_logins
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from tests.fake_chat_page import FakeChatPage
from utils import once

OWNER = "owner-id"


@pytest.fixture
def chat_page(monkeypatch):
    fake = FakeChatPage({OWNER: "admin"})
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def db(each_database, chat_page):
    for account, role in ((OWNER, "admin"), ("ana", "parent")):
        each_database.execute_write(
            "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
            "created_at, role, name, encrypted_email) "
            "VALUES (?, ?, 'x', ?, ?, ?, 'N', ?)",
            (
                account,
                account,
                account,
                _ago(days=900),
                role,
                get_email_crypto().encrypt_email(chat_page.email_of(account)),
            ),
        )
    return each_database


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(
        email_service,
        "send_operator_alert",
        lambda subject, description: (sent.append(description) or True, None),
    )
    keys = (worker._TURN, worker._CHECK_ALL, worker._ALERT)
    for key in keys:
        once.release(key)
    yield sent
    for key in keys:
        once.release(key)


def _ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def _child(db, chat_page, key="mia", age=9, consent=False, given=None, account=None):
    """A child with a chat page account of the same id, and one chat, folder and file."""
    if account is None:
        account = chat_page.add_child(key)
        chat_page.add_chat(key, days_old=0, tag="my address")
        chat_page.add_file(key, days_old=0)
        chat_page.folders[f"folder-{key}"] = key
    db.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, "
        "created_at, owui_user_id, coppa_verified, parental_consent_given) "
        "VALUES (?, 'ana', 'child', ?, '4th', ?, ?, ?, ?)",
        (
            key,
            age,
            _ago(days=9),
            account,
            consent,
            consent if given is None else given,
        ),
    )
    return key


def _consent(db, key):
    db.execute_write(
        "UPDATE child_profiles SET coppa_verified = TRUE, parental_consent_given = TRUE "
        "WHERE profile_id = ?",
        (key,),
    )


def _answered(db, key):
    """The tutor once answered this child."""
    db.execute_write(
        "INSERT INTO sessions (session_id, profile_id, started_at) VALUES (?, ?, ?)",
        (f"s-{key}", key, _ago(days=3)),
    )
    db.execute_write(
        "INSERT INTO conversations (conversation_id, session_id, profile_id, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (f"c-{key}", f"s-{key}", key, _ago(days=3), _ago(days=3)),
    )


def _states(db):
    return {
        row["owui_user_id"]: row["state"]
        for row in db.execute_query(
            "SELECT owui_user_id, state FROM closed_chat_logins"
        )
    }


def _own_things(chat_page, key):
    return [item for item in chat_page.left_of(key) if item != key]


# -- closing -------------------------------------------------------------------


def test_closes_the_login_and_removes_what_was_written_without_consent(db, chat_page):
    mia = _child(db, chat_page)

    closed_logins.update(db)

    assert chat_page.users[mia] == "pending"
    assert _own_things(chat_page, mia) == []
    assert _states(db) == {mia: "closed"}


@pytest.mark.parametrize(
    "child",
    [
        {"age": 9, "consent": True},  # by a parent, or by the school
        {"age": 13},
        {"age": 17},
    ],
)
def test_leaves_every_other_child_alone(db, chat_page, child):
    ben = _child(db, chat_page, "ben", **child)
    before = _own_things(chat_page, ben)

    closed_logins.update(db, check_all=True)

    assert chat_page.users[ben] == "user"
    assert _own_things(chat_page, ben) == before != []
    assert _states(db) == {}


def test_leaves_an_adults_own_account_alone(db, chat_page):
    chat_page.users["ana"] = "user"
    _child(db, chat_page, "anas-test", account="ana")

    closed_logins.update(db)

    assert chat_page.users["ana"] == "user"


@pytest.mark.parametrize("was", ["answered", "reported", "consent on record"])
def test_keeps_chats_from_a_time_when_the_child_could_chat(db, chat_page, was):
    """For example a 13-year-old whose age is corrected to 12."""
    mia = _child(db, chat_page, age=12, given=was == "consent on record")
    if was == "answered":
        _answered(db, mia)
    elif was == "reported":
        db.execute_write(
            "INSERT INTO safety_incidents (profile_id, incident_type, severity, "
            "timestamp) VALUES (?, 'x', 'minor', ?)",
            (mia, _ago(days=3)),
        )
    before = _own_things(chat_page, mia)

    closed_logins.update(db)

    assert chat_page.users[mia] == "pending"
    assert _own_things(chat_page, mia) == before != []


def test_consent_that_arrives_while_closing_keeps_the_login_open(
    db, chat_page, monkeypatch
):
    mia = _child(db, chat_page)
    monkeypatch.setattr(
        chat_page_copy.ChatPage,
        "empty_account",
        lambda self, user_id: _consent(db, user_id),
    )

    closed_logins.update(db)
    assert chat_page.users[mia] == "user"

    closed_logins.update(db)
    assert (chat_page.users[mia], _states(db)) == ("user", {})


def test_chats_that_cannot_be_deleted_dont_keep_the_login_open(db, chat_page):
    mia = _child(db, chat_page)
    chat_page.broken["/api/v1/folders/"] = 500

    closed_logins.update(db)

    assert chat_page.users[mia] == "pending"


def test_goes_on_after_a_stop_between_closing_and_writing_it_down(db, chat_page):
    mia = _child(db, chat_page)
    closed_logins.update(db)
    db.execute_write("UPDATE closed_chat_logins SET state = 'closing'")

    closed_logins.update(db)
    assert _states(db) == {mia: "closed"}
    _consent(db, mia)
    closed_logins.update(db)
    assert chat_page.users[mia] == "user"


def test_does_nothing_twice(db, chat_page):
    _child(db, chat_page)
    closed_logins.update(db)
    chat_page.stop()

    closed_logins.update(db)  # would raise if it asked the chat page


def test_closes_again_what_somebody_opened(db, chat_page):
    mia = _child(db, chat_page)
    closed_logins.update(db)
    chat_page.users[mia] = "user"

    closed_logins.update(db, check_all=True)

    assert chat_page.users[mia] == "pending"


# -- opening -------------------------------------------------------------------


@pytest.mark.parametrize("change", ["consent", "age"])
def test_opens_it_again_once_the_child_may_chat(db, chat_page, change):
    mia = _child(db, chat_page)
    closed_logins.update(db)
    if change == "consent":
        _consent(db, mia)
    else:
        db.execute_write("UPDATE child_profiles SET age = 13")

    closed_logins.update(db)

    assert (chat_page.users[mia], _states(db)) == ("user", {})


def test_never_opens_what_an_administrator_closed(db, chat_page):
    mia = _child(db, chat_page)
    chat_page.users[mia] = "pending"
    closed_logins.update(db)
    assert _states(db) == {mia: "not_ours"}
    _consent(db, mia)

    closed_logins.update(db)

    assert (chat_page.users[mia], _states(db)) == ("pending", {})


# -- when it doesn't work ------------------------------------------------------


def test_tries_again_when_the_chat_page_is_away(db, chat_page):
    mia = _child(db, chat_page)
    port = chat_page.port
    chat_page.stop()
    with pytest.raises(chat_page_copy.ChatPageUnavailable):
        closed_logins.update(db)
    assert _states(db) == {mia: "found"}

    chat_page.start(port)
    closed_logins.update(db)
    assert chat_page.users[mia] == "pending"


def test_one_account_that_cannot_be_closed_doesnt_stop_the_others(db, chat_page):
    first = _child(db, chat_page, "first")
    boss = _child(db, chat_page, "boss")
    mia = _child(db, chat_page, "mia")
    chat_page.oldest = first
    chat_page.users[boss] = "admin"

    closed_logins.update(db)

    assert chat_page.users[mia] == "pending"
    late = closed_logins.overdue(db, timedelta(seconds=-1))
    assert {row["owui_user_id"] for row in late} == {first, boss}
    assert all("ADMIN_BOOTSTRAP.md" in row["last_error"] for row in late)


def test_operator_hears_of_it_once_a_day(db, chat_page, alerts):
    first = _child(db, chat_page, "first")
    chat_page.oldest = first
    worker.tick(db)
    assert alerts == []

    db.execute_write("UPDATE closed_chat_logins SET since = ?", (_ago(hours=2),))
    for _ in range(2):
        once.release(worker._TURN)
        worker.tick(db)

    assert len(alerts) == 1
    assert "ADMIN_BOOTSTRAP.md" in alerts[0]


def test_one_process_works_at_a_time(db, chat_page, alerts):
    mia = _child(db, chat_page)
    assert once.claim(worker._TURN, 60)
    worker.tick(db)
    assert chat_page.users[mia] == "user"

    once.release(worker._TURN)
    worker.tick(db)
    assert chat_page.users[mia] == "pending"


def test_the_next_look_is_half_a_minute_away_after_work_too(
    db, chat_page, alerts, monkeypatch
):
    """The time for one long account must not hold up a child who may now chat."""
    held = []
    monkeypatch.setattr(once, "renew", lambda key, seconds: held.append(seconds))
    _child(db, chat_page)

    worker.tick(db)

    assert held == [worker._ACCOUNT_SECONDS, worker._TURN_SECONDS]


def test_a_broken_database_doesnt_end_the_thread(alerts):
    worker.tick(object())


# -- the other jobs ------------------------------------------------------------


def test_deleting_a_child_empties_a_closed_account(db, chat_page):
    mia = _child(db, chat_page, age=12)
    _answered(db, mia)
    closed_logins.update(db)
    assert _own_things(chat_page, mia)

    deletion = child_deletion.delete_children(db, [mia])

    assert chat_page_copy.finish_deletions(db, deletion.chat_accounts) == []
    assert chat_page.left_of(mia) == []
    closed_logins.update(db)
    assert _states(db) == {}


def test_old_chats_go_from_a_closed_account_too(db, chat_page):
    mia = _child(db, chat_page, age=12)
    _answered(db, mia)
    old = chat_page.add_chat(mia, days_old=200)
    closed_logins.update(db)

    assert chat_page_copy.delete_expired(db, 180) == 1

    assert old not in chat_page.chats
    assert _own_things(chat_page, mia)
    assert chat_page.users[mia] == "pending"
