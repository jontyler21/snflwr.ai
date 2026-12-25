"""Deleting the chat page's own copy of children's chats.

Open WebUI is replaced by a small server that keeps its rules (fake_chat_page.py). The
database is real, one of each kind that is deployed.
"""

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

import tasks.background_tasks as jobs
from api.routes.admin import _common
from core import chat_page_copy
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from core.profile_manager import ProfileManager
from tests.fake_chat_page import PAGE, FakeChatPage
from utils import once

OWNER = "owner-id"


# ---------------------------------------------------------------------------
# Set-up
# ---------------------------------------------------------------------------


@pytest.fixture
def chat_page(monkeypatch):
    fake = FakeChatPage({OWNER: "admin"})
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def db(each_database, chat_page, monkeypatch):
    """A migrated, throwaway database with the owner's account in it."""
    monkeypatch.setattr(jobs, "db_manager", each_database)
    _account(each_database, OWNER, "admin")
    _account(each_database, "ana", "parent")
    return each_database


@pytest.fixture
def alerts(monkeypatch):
    sent = []

    def send(subject, description):
        sent.append(description)
        return True, None

    monkeypatch.setattr(email_service, "send_operator_alert", send)
    once.release("chat-page-deletions-unfinished")
    yield sent
    once.release("chat-page-deletions-unfinished")


def _ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def _account(db, account_id, role):
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
        "created_at, role, name, encrypted_email) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            account_id,
            account_id,
            "x",
            account_id,
            _ago(days=900),
            role,
            "N",
            get_email_crypto().encrypt_email(f"{account_id}@school.example.com"),
        ),
    )


def _child(db, chat_page, key, linked_to=None):
    """A child's profile and their chat page account, both with the id ``key``.

    ``linked_to`` makes it an adult's profile for the account they sign in with."""
    parent = linked_to or "ana"
    linked_to = linked_to or chat_page.add_child(key)
    db.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, "
        "created_at, owui_user_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (key, parent, "child", 10, "5th", _ago(days=900), linked_to),
    )
    return key


def _forget_profile(db, key):
    db.execute_write("DELETE FROM child_profiles WHERE profile_id = ?", (key,))


def _waiting(db):
    return [
        row["owui_user_id"]
        for row in db.execute_query("SELECT owui_user_id FROM chat_page_deletions")
    ]


def _delete_child(db, key):
    chat_page_copy.request_deletion(db, [key])
    _forget_profile(db, key)
    return chat_page_copy.finish_deletions(db)


# ---------------------------------------------------------------------------
# Deleting a child
# ---------------------------------------------------------------------------


def test_deleting_a_child_leaves_nothing_in_the_chat_page(db, chat_page):
    maya, ben = _child(db, chat_page, "maya"), _child(db, chat_page, "ben")
    for child in (maya, ben):
        for n in range(PAGE + 5):
            chat_page.add_chat(child, days_old=n)
        chat_page.add_chat(child, days_old=400, archived=True, tag="sad")
        chat_page.folders[f"folder-{child}"] = child
        for _ in range(PAGE + 1):
            chat_page.add_file(child, days_old=1)
    before = chat_page.left_of(ben)

    assert _delete_child(db, maya) == []

    assert chat_page.left_of(maya) == []
    assert chat_page.left_of(ben) == before
    assert _waiting(db) == []


def test_a_deletion_waits_until_the_chat_page_is_back(db, chat_page):
    _child(db, chat_page, "maya")
    _child(db, chat_page, "ben")
    chat_page.add_chat("maya", days_old=1)
    chat_page_copy.request_deletion(db, ["maya", "ben"])
    _forget_profile(db, "maya")
    _forget_profile(db, "ben")
    chat_page.stop()

    unfinished = chat_page_copy.finish_deletions(db)
    chat_page_copy.finish_deletions(db)

    assert {row["owui_user_id"] for row in unfinished} == {"maya", "ben"}
    for row in chat_page_copy.unfinished_deletions(db):
        assert row["attempts"] == 2
        assert row["last_error"] == "The chat page did not answer."

    chat_page.start(chat_page.port)
    assert chat_page_copy.finish_deletions(db) == []
    assert chat_page.left_of("maya") == chat_page.left_of("ben") == []


def test_a_deletion_the_chat_page_only_claims_is_not_finished(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.stuck = True
    (row,) = _delete_child(db, "maya")
    assert row["last_error"] == "The chat page still has the account."


def test_one_account_that_fails_does_not_stop_the_others(db, chat_page):
    _child(db, chat_page, "maya")
    _child(db, chat_page, "ben")
    chat_page.broken["/api/v1/users/ben"] = 500
    chat_page_copy.request_deletion(db, ["ben", "maya"])
    _forget_profile(db, "maya")
    _forget_profile(db, "ben")

    (row,) = chat_page_copy.finish_deletions(db)

    assert row["owui_user_id"] == "ben"
    assert "500" in row["last_error"]
    assert chat_page.left_of("maya") == []


def test_the_account_of_an_existing_child_is_never_deleted(db, chat_page):
    """The profile's own deletion can fail after the account was written down."""
    _child(db, chat_page, "maya")
    chat_page.add_chat("maya", days_old=1)
    chat_page_copy.request_deletion(db, ["maya"])

    assert chat_page_copy.finish_deletions(db) == []
    assert chat_page_copy.finish_deletions(db, only=["maya"]) == []
    assert chat_page_copy.unfinished_deletions(db) == []
    assert len(chat_page.left_of("maya")) == 2

    assert _waiting(db) == ["maya"]  # the profile's deletion may be under way
    db.execute_write(
        "UPDATE chat_page_deletions SET requested_at = ?", (_ago(hours=2),)
    )
    chat_page_copy.finish_deletions(db)
    assert _waiting(db) == []


def test_an_administrator_keeps_the_account_and_loses_the_chats(db, chat_page):
    _child(db, chat_page, "own", linked_to=OWNER)
    chat_page.add_chat(OWNER, days_old=1)
    chat_page_copy.request_deletion(db, [OWNER])
    _forget_profile(db, "own")

    assert chat_page_copy.finish_deletions(db) == []
    assert chat_page.left_of(OWNER) == [OWNER]


def test_a_parent_keeps_the_account_and_loses_the_chats(db, chat_page):
    """Unlike an administrator, a parent may not delete chats in the chat page."""
    chat_page.add_child("ana")
    _child(db, chat_page, "own", linked_to="ana")
    chat_page.add_chat("ana", days_old=1)
    chat_page_copy.request_deletion(db, ["ana"])
    _forget_profile(db, "own")

    assert chat_page_copy.finish_deletions(db) == []
    assert chat_page.left_of("ana") == ["ana"]
    assert chat_page.groups == {}


def test_a_child_who_became_an_administrator_stays_on_the_list(db, chat_page):
    """Open WebUI may refuse to delete that account, and an adult has to know."""
    _child(db, chat_page, "maya")
    chat_page.users["maya"] = "admin"
    # What an earlier version stored when the child signed in to /admin. Their rights
    # must not be used, not even once the profile no longer shows whose account it is.
    _account(db, "maya", "admin")
    db.execute_write(
        "UPDATE accounts SET last_login = ? WHERE parent_id = 'maya'", (_ago(hours=1),)
    )
    (row,) = _delete_child(db, "maya")
    assert "If a student became an administrator" in row["last_error"]
    assert "maya" in chat_page.users
    assert chat_page.administrators_used == {OWNER}

    chat_page.users["maya"] = "user"
    assert chat_page_copy.finish_deletions(db) == []
    assert chat_page.left_of("maya") == []


def test_an_account_that_is_already_gone_is_finished(db, chat_page):
    _child(db, chat_page, "maya")
    del chat_page.users["maya"]
    assert _delete_child(db, "maya") == []


def test_a_suspended_child_can_be_deleted(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.users["maya"] = "pending"
    chat_page.add_chat("maya", days_old=1)
    assert _delete_child(db, "maya") == []
    assert chat_page.left_of("maya") == []


def test_every_sign_in_is_ended_afterwards(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.add_chat("maya", days_old=1)
    assert _delete_child(db, "maya") == []
    assert sorted(chat_page.signed_out) == ["maya", OWNER]


def test_a_long_cleanup_signs_in_again_before_a_sign_in_ends(db, chat_page):
    chat_page.sign_in_seconds = 30  # less than what is kept to spare
    _child(db, chat_page, "maya")
    chat_page.add_chat("maya", days_old=1)
    assert _delete_child(db, "maya") == []
    assert chat_page.left_of("maya") == []


def test_no_administrator_of_ours_is_one_in_the_chat_page(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.users[OWNER] = "user"
    (row,) = _delete_child(db, "maya")
    assert "Sign in to the admin page once" in row["last_error"]
    assert "maya" in chat_page.users


def test_a_chat_page_with_other_settings_is_reported(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.broken["/api/v1/auths/oauth/"] = 404
    (row,) = _delete_child(db, "maya")
    assert "OPENID_PROVIDER_URL" in row["last_error"]


def test_nothing_is_deleted_when_another_account_is_signed_in(db, chat_page):
    """Somebody gave the child's address in the chat page to another account."""
    _child(db, chat_page, "maya")
    _child(db, chat_page, "ben")
    chat_page.linked["maya"] = "ben"
    chat = chat_page.add_chat("ben", days_old=500)
    with pytest.raises(chat_page_copy.ChatPageError, match="different account"):
        with chat_page_copy.ChatPage(db) as page:
            page.delete_chats_before("maya", time.time())
    assert chat in chat_page.chats


def test_children_without_a_chat_login_need_no_chat_page(db, chat_page):
    chat_page.stop()
    assert chat_page_copy.request_deletion(db, [None, ""]) == []
    assert chat_page_copy.finish_deletions(db) == []


def test_deleting_a_profile_in_the_program_writes_the_account_down(db, chat_page):
    _child(db, chat_page, "maya")
    ProfileManager(db).delete_profile_permanently("maya")
    assert [r["owui_user_id"] for r in chat_page_copy.unfinished_deletions(db)] == [
        "maya"
    ]


def test_deleting_a_family_after_its_grace_period_writes_the_accounts_down(
    db, chat_page
):
    _child(db, chat_page, "maya")
    db.execute_write(
        "UPDATE accounts SET deletion_requested_at = ? WHERE parent_id = 'ana'",
        (_ago(days=31),),
    )
    assert jobs.delete_user_data.apply(args=("ana",)).result is True
    assert jobs.finish_chat_page_deletions.apply().result == 0
    assert chat_page.left_of("maya") == []


# ---------------------------------------------------------------------------
# While a person waits
# ---------------------------------------------------------------------------


def test_a_request_does_not_wait_for_a_slow_chat_page(db, chat_page, monkeypatch):
    finished = threading.Event()

    def slow(*args):
        finished.wait(10)
        return []

    monkeypatch.setattr(chat_page_copy, "finish_deletions", slow)
    monkeypatch.setattr(_common, "_CHAT_DELETION_SECONDS", 0.05)

    async def request():
        started = time.monotonic()
        answer = await _common._delete_chat_accounts(db, ["maya"])
        waited = time.monotonic() - started
        finished.set()
        return answer, waited

    answer, waited = asyncio.run(request())
    assert answer is False
    assert waited < 5


# ---------------------------------------------------------------------------
# Old chats
# ---------------------------------------------------------------------------


def test_only_chats_past_the_limit_are_deleted(db, chat_page):
    maya = _child(db, chat_page, "maya")
    for n in range(PAGE + 10):
        chat_page.add_chat(maya, days_old=181 + n)
    chat_page.add_chat(maya, days_old=300, archived=True, tag="old")
    recent = [
        chat_page.add_chat(maya, days_old=179, tag="new"),
        chat_page.add_chat(maya, days_old=0),
        chat_page.add_chat(maya, days_old=100, archived=True),
    ]
    chat_page.add_file(maya, days_old=200)
    new_file = chat_page.add_file(maya, days_old=10)

    assert jobs.cleanup_chat_page.apply().result == PAGE + 11

    assert set(chat_page.chats) == set(recent)
    assert set(chat_page.files) == {new_file}
    assert chat_page.tags == {(maya, "new")}
    assert maya in chat_page.users


def test_a_child_is_asked_about_only_when_a_chat_expires(db, chat_page):
    """Each question makes the child look active in the chat page's user list."""
    _child(db, chat_page, "soon")
    _child(db, chat_page, "later")
    chat_page.add_chat("soon", days_old=179)
    chat_page.add_chat("later", days_old=1)
    chat_page_copy.delete_expired(db, 180)
    due = {
        row["owui_user_id"]: datetime.fromisoformat(row["due_at"])
        for row in db.execute_query("SELECT * FROM chat_page_checks")
    }
    now = datetime.now(timezone.utc)
    assert timedelta(hours=23) < due["soon"] - now < timedelta(hours=25)
    assert timedelta(days=29) < due["later"] - now < timedelta(days=31)

    chat_page.listed.clear()
    assert chat_page_copy.delete_expired(db, 180) == 0
    assert chat_page.listed == []

    db.execute_write(
        "UPDATE chat_page_checks SET due_at = ? WHERE owui_user_id = 'soon'",
        (_ago(minutes=1),),
    )
    chat_page_copy.delete_expired(db, 180)
    assert set(chat_page.listed) == {"soon"}


def test_an_administrators_own_chats_are_kept(db, chat_page):
    _child(db, chat_page, "own", linked_to=OWNER)
    old = chat_page.add_chat(OWNER, days_old=900)
    assert chat_page_copy.delete_expired(db, 180) == 0
    assert old in chat_page.chats


def test_a_child_who_cannot_be_checked_fails_the_job_but_not_the_others(db, chat_page):
    for child in ("ben", "maya", "zoe"):
        _child(db, chat_page, child)
        chat_page.add_chat(child, days_old=200)
    chat_page.users["maya"] = "pending"
    chat_page.oldest = "maya"  # so it can't be opened to look at its chats

    result = jobs.cleanup_chat_page.apply()

    assert result.failed()
    assert "could not be checked for 1 of" in str(result.result)
    assert {chat.owner for chat in chat_page.chats.values()} == {"maya"}


def test_the_job_fails_while_the_chat_page_is_down(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.stop()
    assert jobs.cleanup_chat_page.apply().failed()
    assert db.execute_query("SELECT * FROM chat_page_checks") == []


@pytest.mark.parametrize("unit", [1000, 1 / 1000])
def test_nothing_is_deleted_when_the_dates_make_no_sense(db, chat_page, unit):
    """Should Open WebUI start to count in another unit."""
    _child(db, chat_page, "maya")
    chat_id = chat_page.add_chat("maya", days_old=200)
    chat_page.chats[chat_id].used_at *= unit
    with pytest.raises(chat_page_copy.ChatPageError, match="date"):
        chat_page_copy.delete_expired(db, 180)
    assert chat_id in chat_page.chats


def test_a_chat_that_will_not_go_does_not_loop_for_ever(db, chat_page):
    _child(db, chat_page, "maya")
    chat_page.add_chat("maya", days_old=200)
    chat_page.stuck = True
    with pytest.raises(chat_page_copy.ChatPageError, match="still has a chat"):
        chat_page_copy.delete_expired(db, 180)


def test_the_right_to_delete_chats_ends_with_the_deleting(db, chat_page):
    """A child can't delete chats, and the administrator can't read or delete them."""
    maya = _child(db, chat_page, "maya")
    chat_page.add_chat(maya, days_old=200)
    others = chat_page.add_group("Class 5b", seconds_old=90000, members={maya})
    left = chat_page.add_group(
        "snflwr.ai deletes chats 1a2b", seconds_old=90000, members={maya}
    )
    # Of another program that is deleting right now.
    busy = chat_page.add_group("snflwr.ai deletes chats 3c4d", seconds_old=5)
    chat_page.groups[others].may_delete_chats = False

    assert chat_page_copy.delete_expired(db, 180) == 1

    assert left not in chat_page.groups
    assert set(chat_page.groups) == {others, busy}
    assert not chat_page.may_delete_chats(maya)


def test_the_right_to_delete_chats_ends_when_a_deletion_fails(db, chat_page):
    maya = _child(db, chat_page, "maya")
    chat_id = chat_page.add_chat(maya, days_old=200)
    chat_page.broken[f"/api/v1/chats/{chat_id}"] = 500
    with pytest.raises(chat_page_copy.ChatPageError, match="refused a deletion"):
        chat_page_copy.delete_expired(db, 180)
    assert chat_page.groups == {}
    assert chat_id in chat_page.chats


def test_a_child_with_nothing_to_delete_never_gets_the_right(db, chat_page):
    maya = _child(db, chat_page, "maya")
    chat_page.add_chat(maya, days_old=1)
    assert chat_page_copy.delete_expired(db, 180) == 0
    assert chat_page.groups_made == 0


def test_a_negative_limit_is_refused(db):
    with pytest.raises(ValueError):
        chat_page_copy.delete_expired(db, -1)


# ---------------------------------------------------------------------------
# Telling the operator
# ---------------------------------------------------------------------------


def test_the_operator_hears_once_a_day_about_an_old_unfinished_deletion(
    db, chat_page, alerts
):
    _child(db, chat_page, "maya")
    chat_page.stop()
    _delete_child(db, "maya")

    assert jobs.finish_chat_page_deletions.apply().result == 1
    assert alerts == []  # the next run may well succeed

    db.execute_write(
        "UPDATE chat_page_deletions SET requested_at = ?", (_ago(hours=2),)
    )
    for _ in range(2):
        result = jobs.finish_chat_page_deletions.apply()
        assert (result.state, result.result) == ("SUCCESS", 1)
    (text,) = alerts
    assert "still has the chats of 1." in text
    assert "The chat page did not answer." in text


# ---------------------------------------------------------------------------
# Deployment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "compose_file, runs_the_jobs",
    [
        ("docker-compose.home.yml", "backup-cron"),
        ("docker-compose.yml", "celery-worker"),
    ],
)
def test_compose_lets_both_programs_that_delete_reach_the_chat_page(
    compose_file, runs_the_jobs
):
    path = Path(__file__).parent.parent / "docker" / "compose" / compose_file
    services = yaml.safe_load(path.read_text())["services"]

    def settings(service):
        return dict(line.split("=", 1) for line in services[service]["environment"])

    chat_page = services["open-webui"]
    # The jobs sign a grant that the API reads.
    assert (
        settings(runs_the_jobs)["WEBUI_SECRET_KEY"]
        == settings("snflwr-api")["WEBUI_SECRET_KEY"]
    )
    for service in ("snflwr-api", runs_the_jobs):
        address = settings(service)["OPEN_WEBUI_INTERNAL_URL"]
        assert f"http://{chat_page['container_name']}:8080" in address
        assert set(services[service]["networks"]) & set(chat_page["networks"])
