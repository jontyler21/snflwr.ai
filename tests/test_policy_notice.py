"""Every parent hears that the privacy policy changes, before it does."""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from config import system_config
from core import policy_notice
from core.authentication import AuthenticationManager, AuthSession
from core.email_service import email_service
from core.policy_notice import Shipped
from core.profile_manager import ProfileManager

WHAT = "We keep chats for 90 days.\nBefore, it was <b>180</b>."
SOON = datetime.now(timezone.utc).date() + timedelta(days=30)


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    monkeypatch.setattr(email_service, "enabled", True)
    send = MagicMock(return_value=(True, None))
    monkeypatch.setattr(email_service, "_send_email", send)
    return send


@pytest.fixture
def db(each_database):
    each_database.close()  # as after a start, so that foreign keys are on
    return each_database


def _account(db, name, role="parent", age=None):
    ok, parent = AuthenticationManager(db).create_parent_account(
        username=f"{name}@example.com",
        password="Str0ng!Passw0rd",
        email=f"{name}@example.com",
    )
    assert ok, parent
    db.execute_write("UPDATE accounts SET role = ? WHERE parent_id = ?", (role, parent))
    if age:
        ProfileManager(db).create_profile(
            parent_id=parent, name="Maya", age=age, grade="8th"
        )
    return parent


def _told(mail):
    return sorted(call.kwargs["to_email"] for call in mail.call_args_list)


# --- who is told -----------------------------------------------------------------------------


def test_everybody_with_a_parent_account_is_told_whatever_the_childs_age(db, mail):
    old, young = _account(db, "old", age=15), _account(db, "young", age=9)
    none = _account(db, "none")
    owner = _account(db, "owner", role="admin", age=14)
    staff = _account(db, "staff", role="admin")
    policy_notice.announce(db, WHAT, SOON)
    for parent in (old, young, none, owner):
        (change,) = policy_notice.unread(db, parent)
        assert change["what"] == WHAT
        assert change["takes_effect"] == SOON.isoformat()
    assert not policy_notice.unread(db, staff)
    assert policy_notice.send_emails(db) == 4
    assert _told(mail) == [
        f"{name}@example.com" for name in ("none", "old", "owner", "young")
    ]


@pytest.mark.parametrize("school", [True, False])
def test_a_school_hears_whose_families_it_has_to_tell_itself(db, monkeypatch, school):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    _account(db, "staff", role="admin", age=14)
    _account(db, "parent", age=9)
    assert policy_notice.reach(db) == {
        "parents": 2,
        "students_of_the_school": int(school),
    }


def test_a_parent_who_wants_no_alerts_by_email_gets_this_one(db, mail):
    parent = _account(db, "quiet", age=15)
    db.execute_write(
        "UPDATE accounts SET email_notifications_enabled = ? WHERE parent_id = ?",
        (False, parent),
    )
    policy_notice.announce(db, WHAT, SOON)
    assert policy_notice.send_emails(db) == 1


def test_whoever_comes_later_has_read_the_new_policy(db, mail):
    _account(db, "first")
    policy_notice.announce(db, WHAT, SOON)
    later = _account(db, "later")
    assert not policy_notice.unread(db, later)
    assert policy_notice.send_emails(db) == 1


# --- the dashboard ---------------------------------------------------------------------------


def test_it_stays_until_this_parent_has_read_it(db):
    one, two = _account(db, "one"), _account(db, "two")
    change = policy_notice.announce(db, WHAT, SOON)
    assert policy_notice.confirm(db, one, change)
    assert not policy_notice.confirm(db, one, change)
    assert not policy_notice.unread(db, one)
    assert len(policy_notice.unread(db, two)) == 1
    (state,) = policy_notice.announced(db)
    assert (state["parents"], state["emailed"], state["confirmed"]) == (2, 0, 1)


def test_the_oldest_change_comes_first(db):
    parent = _account(db, "one")
    ids = [policy_notice.announce(db, what, SOON) for what in ("first", "second")]
    assert [c["change_id"] for c in policy_notice.unread(db, parent)] == ids
    assert [c["change_id"] for c in policy_notice.announced(db)] == ids[::-1]


def test_taken_back_it_is_gone_everywhere(db, mail):
    parent = _account(db, "one")
    change = policy_notice.announce(db, WHAT, SOON)
    assert policy_notice.take_back(db, change)
    assert not policy_notice.take_back(db, change)
    assert not policy_notice.unread(db, parent) and not policy_notice.announced(db)
    assert policy_notice.send_emails(db) == 0


def test_a_deleted_account_leaves_no_row(db):
    parent = _account(db, "one")
    policy_notice.announce(db, WHAT, SOON)
    db.execute_write("DELETE FROM accounts WHERE parent_id = ?", (parent,))
    assert not db.execute_query("SELECT * FROM policy_notices")


# --- the email -------------------------------------------------------------------------------


def test_the_email_says_what_when_and_where(db, mail, monkeypatch):
    monkeypatch.setattr(system_config, "PRIVACY_POLICY_URL", "https://school.test/p")
    _account(db, "one", age=15)
    policy_notice.announce(db, WHAT, date(2099, 1, 5))
    policy_notice.send_emails(db)
    sent = mail.call_args.kwargs
    assert sent["subject"] == "The privacy policy changes on January 5, 2099"
    html = sent["html_body"]
    assert "We keep chats for 90 days.<br>" in html
    assert "&lt;b&gt;180&lt;/b&gt;" in html and "<b>180" not in html
    assert 'href="https://school.test/p"' in html
    assert "Maya" not in html


def test_an_email_that_comes_late_says_so(db, mail):
    _account(db, "one")
    policy_notice.announce(db, WHAT, date(2026, 1, 5))
    policy_notice.send_emails(db)
    assert "policy changed on January 5, 2026" in mail.call_args.kwargs["subject"]


def test_each_parent_is_emailed_once_and_a_failure_is_tried_again(db, mail):
    for name in ("a", "b", "c"):
        _account(db, name)
    policy_notice.announce(db, WHAT, SOON)
    mail.side_effect = lambda to_email, **_more: (to_email[0] != "b", "refused")
    with pytest.raises(RuntimeError, match="1 notices"):
        policy_notice.send_emails(db)
    mail.reset_mock(side_effect=True)
    assert policy_notice.send_emails(db) == 1
    assert _told(mail) == ["b@example.com"]
    assert policy_notice.send_emails(db) == 0


def test_without_email_the_dashboard_says_it_and_email_follows(db, mail, monkeypatch):
    parent = _account(db, "one")
    policy_notice.announce(db, WHAT, SOON)
    monkeypatch.setattr(email_service, "enabled", False)
    assert policy_notice.send_emails(db) == 0
    assert policy_notice.unread(db, parent)
    monkeypatch.setattr(email_service, "enabled", True)
    assert policy_notice.send_emails(db) == 1


# --- a change that comes with a version ------------------------------------------------------


def test_a_version_brings_its_notice_along_once(db, mail, monkeypatch):
    from tasks import background_tasks
    from utils.celery_config import celery_app

    today = datetime.now(timezone.utc).date()
    before = _account(db, "before")
    after = _account(db, "after")
    db.execute_write(
        "UPDATE accounts SET created_at = ? WHERE parent_id = ?",
        ("2026-05-01T10:00:00+00:00", before),
    )
    shipped = Shipped("2026-06-01", date(2026, 6, 1), WHAT)
    monkeypatch.setattr(policy_notice, "SHIPPED", (shipped,))
    monkeypatch.setattr(background_tasks, "db_manager", db)
    entry = celery_app.conf.beat_schedule["tell-about-the-privacy-policy"]
    job = celery_app.tasks[entry["task"]]
    assert job.apply().get() == 1 and job.apply().get() == 0
    (change,) = policy_notice.unread(db, before)
    assert change["takes_effect"] == (today + timedelta(days=30)).isoformat()
    assert not policy_notice.unread(db, after)
    assert policy_notice.announced(db)[0]["from_a_version"]


def test_what_ships_can_be_shown():
    ids = [change.change_id for change in policy_notice.SHIPPED]
    assert len(ids) == len(set(ids))
    for change in policy_notice.SHIPPED:
        assert 0 < len(change.what) <= policy_notice.LONGEST


# --- the pages -------------------------------------------------------------------------------


@pytest.fixture
def client(db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import get_current_session
    from api.routes import admin as admin_routes, auth
    from api.routes.admin import policy_notice as route

    monkeypatch.setattr(route, "db_manager", db)
    monkeypatch.setattr(auth, "db_manager", db)
    monkeypatch.setattr(admin_routes, "audit_log", MagicMock())
    app = FastAPI()
    app.include_router(admin_routes.router)
    app.include_router(auth.router, prefix="/api/auth")
    who = AuthSession(user_id="a", role="admin", session_token="t", email="a@b.c")
    app.dependency_overrides[get_current_session] = lambda: who
    client = TestClient(app)
    client.who = who
    return client


ADMIN = "/api/admin/policy-changes"


def test_from_the_button_to_the_parent(client, db, mail):
    parent = _account(db, "one", age=15)
    asked = {"what": f"  {WHAT} ", "takes_effect": SOON.isoformat()}
    state = client.post(ADMIN, json=asked).json()
    assert state["changes"][0]["parents"] == 1 and state["email_on"]
    assert _told(mail) == ["one@example.com"]
    (change,) = client.get(ADMIN).json()["changes"]
    assert change["emailed"] == 1 and change["what"] == WHAT
    client.who.user_id, client.who.role = parent, "parent"
    path = f"/api/auth/policy-changes/{change['change_id']}/read"
    assert client.post(path).json() == {"policy_changes": []}
    assert not policy_notice.unread(db, parent)


@pytest.mark.parametrize(
    "what, days, status",
    [("", 30, 422), (" \n", 30, 400), ("x" * 2001, 30, 422), ("x", 0, 400)],
)
def test_what_cannot_be_announced(client, db, mail, what, days, status):
    _account(db, "one")
    day = datetime.now(timezone.utc).date() + timedelta(days=days)
    asked = {"what": what, "takes_effect": day.isoformat()}
    assert client.post(ADMIN, json=asked).status_code == status
    assert not policy_notice.announced(db) and not mail.called


def test_an_administrator_takes_a_notice_back(client, db, monkeypatch):
    change = policy_notice.announce(db, WHAT, SOON)
    assert client.delete(f"{ADMIN}/{change}").json()["changes"] == []
    assert client.delete(f"{ADMIN}/{change}").status_code == 404
    shipped = Shipped("s", date(2026, 6, 1), WHAT)
    monkeypatch.setattr(policy_notice, "SHIPPED", (shipped,))
    assert client.delete(f"{ADMIN}/s").status_code == 409


def test_a_parent_cannot_write_to_the_others(client, db, mail):
    client.who.role = "parent"
    asked = {"what": WHAT, "takes_effect": SOON.isoformat()}
    assert client.get(ADMIN).status_code == 403
    assert client.post(ADMIN, json=asked).status_code == 403
    assert client.delete(f"{ADMIN}/x").status_code == 403
    assert not mail.called
