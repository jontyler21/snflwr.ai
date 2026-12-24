"""A parent deletes their own account, on every database we deploy.

The rules for the children in it are those of "Delete All Data" (see
tests/test_routes_on_every_database.py, which also provides the set-up). New here: the
password, who may do it, the last email, and that neither the answer nor the email shows
that a report was held back.
"""

import json
import threading
from datetime import datetime

import pytest

from core.email_service import email_service
from core.study_vault import study_vault
from tests.test_routes_on_every_database import (  # noqa: F401 - fixtures
    ADMIN_EMAIL,
    CHILD,
    PARENT_EMAIL,
    PASSWORD,
    Browser,
    Caller,
    _add_child,
    _ask_for,
    _code,
    _count,
    _import,
    _lose,
    _rows_with,
    _sign_up,
    _type,
    admin,
    chat_app,
    db,
    loop,
    marigold,
    parent,
    post,
    refused,
    stranger,
)

PATH = "/api/auth/delete-account"


def _delete(caller, expect=200, password=PASSWORD):
    return caller("POST", PATH, {"password": password}, expect)


def _with_chat_login(db, chat_app, child, key="owui-marigold"):
    """The child's account on the chat page, with a chat in it."""
    chat_app.chats.add_child(key)
    chat_app.chats.add_chat(key, days_old=1)
    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?", (key, child)
    )
    return key


@pytest.fixture
def operator(monkeypatch):
    """What whoever runs snflwr.ai is told."""
    alerts = []
    monkeypatch.setattr(
        email_service,
        "send_operator_alert",
        lambda **alert: alerts.append(alert["description"]),
    )
    return alerts


# ---------------------------------------------------------------------------
# What goes and what stays
# ---------------------------------------------------------------------------


def test_the_account_leaves_its_id_in_the_audit_log_and_nothing_else(
    db, parent, marigold, chat_app, post, loop
):
    key = _with_chat_login(db, chat_app, marigold)
    _add_child(parent, datetime.now().year - 9, name="Leopold")

    answer = _delete(parent)

    assert answer == {
        "status": "success",
        "chat_account_removed": True,
        "notes_removed": True,
        "email_sent": True,
    }
    assert _rows_with(db, CHILD, PARENT_EMAIL) == {}
    assert set(_rows_with(db, parent.id, marigold)) == {"audit_log"}
    assert chat_app.chats.left_of(key) == []
    [record] = db.execute_query(
        "SELECT user_id, user_type, success, details FROM audit_log "
        "WHERE event_type = 'account_deleted_by_parent' AND details LIKE ?",
        ('%"profile_id": null%',),
    )
    assert (record["user_id"], record["user_type"]) == (parent.id, "parent")
    assert record["success"]

    parent("GET", "/api/auth/account", expect=401)
    signs_in = {"email": PARENT_EMAIL, "password": PASSWORD}
    assert Browser(loop).request("POST", "/api/auth/login", signs_in).status_code == 401
    assert _sign_up(loop, PARENT_EMAIL).id != parent.id


def test_a_parent_without_children_can_delete_the_account(db, parent):
    _delete(parent)
    assert _count(db, "accounts") == 0


def test_other_families_and_the_schools_own_students_stay(
    db, admin, parent, stranger, chat_app
):
    _add_child(parent, datetime.now().year - 14)
    hers = _add_child(stranger, datetime.now().year - 14, name="Mia")
    _import(admin, 9)

    _delete(parent)

    left = db.execute_query("SELECT profile_id, parent_id FROM child_profiles")
    assert {row["parent_id"] for row in left} == {admin.id, stranger.id}
    stranger("GET", f"/api/profiles/{hers}")
    assert "student9@school.example.com" in chat_app.roles()


# ---------------------------------------------------------------------------
# Who may do it
# ---------------------------------------------------------------------------


def test_nothing_happens_without_the_right_password(db, parent, marigold, post):
    post.clear()
    reply = _delete(parent, expect=400, password="Wrong-Pass1!")
    assert "password" in reply["detail"].lower()
    assert _count(db, "child_profiles") == 1
    assert post == []
    parent("GET", "/api/auth/account")


def test_an_administrator_is_told_why_not(db, admin, parent):
    reply = _delete(admin, expect=409)
    assert "administrator" in reply["detail"]
    assert "Delete All Data" in reply["detail"]
    assert _count(db, "accounts") == 2
    assert admin("GET", "/api/auth/account")["can_delete"] is False
    assert parent("GET", "/api/auth/account")["can_delete"] is True


def test_the_chat_pages_key_deletes_nobody(db, parent, monkeypatch):
    monkeypatch.setattr("api.middleware.auth.INTERNAL_API_KEY", "the-servers-own-key")
    parent.http.headers["Authorization"] = "Bearer the-servers-own-key"
    _delete(parent, expect=409)
    assert _count(db, "accounts") == 1


def test_passwords_cannot_be_guessed_here(db, parent, monkeypatch):
    seen = []

    def full(identifier, **_):
        seen.append(identifier)
        return False, {"retry_after": 1200}

    monkeypatch.setattr("api.routes.auth.rate_limiter.check_rate_limit", full)
    _delete(parent, expect=429)
    assert parent.id in seen[0]
    assert _count(db, "accounts") == 1


def test_a_child_who_runs_the_chat_page_has_to_be_replaced_first(
    db, parent, marigold, chat_app, admin
):
    """The chat page may keep such an account, as for an administrator's deletion."""
    key = _with_chat_login(db, chat_app, marigold)
    chat_app.chats.users[key] = "admin"
    reply = _delete(parent, expect=409)
    assert "Nothing was deleted" in reply["detail"]
    assert _count(db, "child_profiles") == 1


# ---------------------------------------------------------------------------
# When something can't be reached
# ---------------------------------------------------------------------------


def test_the_chat_page_is_finished_later(
    db, admin, parent, marigold, chat_app, post, operator
):
    key = _with_chat_login(db, chat_app, marigold)
    chat_app.chats.stop()
    post.clear()

    answer = _delete(parent)

    assert answer["chat_account_removed"] is False
    assert _count(db, "child_profiles") == 0
    [(to, _, text)] = post
    assert to == PARENT_EMAIL
    assert "chat page still has a copy" in text
    [told] = operator
    assert key in told

    chat_app.chats.start(chat_app.chats.port)
    assert admin("POST", "/api/admin/chat-deletions/retry")["unfinished"] == 0
    assert chat_app.chats.left_of(key) == []


def test_a_child_whose_login_is_still_there_gets_no_rights(
    db, loop, admin, parent, marigold, chat_app, operator
):
    """Without the profile, only the unfinished deletion shows whose login it is."""
    user = chat_app.add("maya@school.example.com", "admin", PASSWORD)
    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?",
        (user["id"], marigold),
    )
    chat_app.chats.stop()
    _delete(parent)

    reply = Browser(loop).request(
        "POST",
        "/api/admin/login",
        {"email": "maya@school.example.com", "password": PASSWORD},
    )
    assert reply.status_code == 403
    Caller(loop, "/api/admin/login", ADMIN_EMAIL)


def test_study_notes_that_stay_are_not_called_deleted(
    parent, marigold, post, operator, monkeypatch
):
    def locked(profile_id):
        raise PermissionError("in use")

    monkeypatch.setattr(study_vault, "wipe_profile_vault", locked)
    post.clear()
    assert _delete(parent)["notes_removed"] is False
    assert "study notes could not be deleted yet" in post[0][2]
    assert len(operator) == 1


def test_a_failure_deletes_nothing_and_says_so(
    db, parent, marigold, post, refused, monkeypatch
):
    post.clear()
    _lose(db, "audit_log", monkeypatch)
    _delete(parent, expect=503)
    assert _count(db, "child_profiles") == _count(db, "accounts") - 1 == 1
    assert _count(db, "messages") == 1
    assert post == []
    parent("GET", "/api/auth/account")
    refused.clear()


# ---------------------------------------------------------------------------
# The last email, and what neither it nor the answer may show
# ---------------------------------------------------------------------------


def test_the_last_email_goes_to_the_address_of_the_account(parent, marigold, post):
    new = "ana.new@family.example.com"
    _ask_for(parent, new)
    _type(parent, new, _code(post[-1]))
    post.clear()

    _delete(parent)

    [(to, subject, text)] = post
    assert to == new
    assert "deleted" in subject
    assert "can't be undone" in text
    assert "did not" in text  # what to do if it was somebody else
    assert CHILD not in text


def test_a_slow_mail_server_does_not_make_the_deletion_look_failed(
    db, parent, monkeypatch
):
    answered = threading.Event()

    def slow(**_):
        answered.wait(10)
        return True, None

    monkeypatch.setattr(email_service, "enabled", True)
    monkeypatch.setattr(email_service, "_send_email", slow)
    monkeypatch.setattr("api.routes.account_deletion._EMAIL_SECONDS", 0.1)
    assert _delete(parent)["email_sent"] is False
    answered.set()
    assert _count(db, "accounts") == 0


@pytest.mark.parametrize("mail", ["off", "broken"])
def test_an_email_that_cannot_be_sent_stops_nothing(db, parent, monkeypatch, mail):
    monkeypatch.setattr(email_service, "enabled", mail != "off")
    monkeypatch.setattr(email_service, "_send_email", lambda **_: (False, "refused"))
    assert _delete(parent)["email_sent"] is False
    assert _count(db, "accounts") == 0


def test_nothing_shows_that_a_report_was_held_back(
    db, admin, parent, stranger, chat_app, post, tmp_path
):
    """A parent may be the person that a child reported."""
    seen = []
    for number, family in enumerate((parent, stranger)):
        child = _add_child(family, datetime.now().year - 14, name=CHILD)
        key = _with_chat_login(db, chat_app, child, key=f"chat-{number}")
        if family is parent:
            db.execute_write(
                "INSERT INTO withheld_chats (chat_key, profile_id) VALUES (?, ?)",
                ("held-back", child),
            )
        account = family("GET", "/api/auth/account")
        for own in ("sign_in_email", "notification_email", "created_at"):
            account.pop(own)
        post.clear()
        answer = _delete(family)
        [(_, subject, text)] = post
        assert chat_app.chats.left_of(key) == []
        seen.append(json.dumps([account, answer, subject, text]))

    assert seen[0] == seen[1]
    assert _count(db, "withheld_chats") == 0
