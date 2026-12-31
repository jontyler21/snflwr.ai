"""The admin, profile, consent and safety routes, on every database we deploy.

Most route tests replace the database with a mock, and the rest use SQLite. That
hid a class of fault that made the school version unusable: PostgreSQL refuses the
numbers 1 and 0 in a true/false column, which SQLite accepts. Nobody could import
a student, and consent for children under 13 was never saved.

Nothing here is mocked except Open WebUI and the mail server. A route may catch a
database error and carry on, so each test also fails if any statement was refused.
"""

import asyncio
import json
import re
import threading
from collections.abc import MutableMapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
import requests

httpx = pytest.importorskip("httpx")
pytest.importorskip("email_validator")

import core.authentication as authentication
import core.retention as retention
from api.routes import auth as auth_routes
from api.routes.admin.auth import sign_in_owner
from api.routes.metrics import PrometheusMetrics
from api.server import app
from config import system_config
from core.consent_notice import NOTICE_VERSION
from core.coppa_gate import coppa_consent_block_reason
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from core.session_manager import session_manager
from core.study_vault import study_vault
from core.system_setup import SetupAlreadyCompletedError, execute_first_run_setup
from database.migrations import runner
from safety.incident_logger import incident_logger
from safety.safety_monitor import safety_monitor
from scripts import bootstrap_admin
from storage.conversation_store import conversation_store
from storage.database import DatabaseManager, db_manager
from tests.fake_chat_page import FakeChatPage
from tests.fake_open_webui import FakeOpenWebUI
from utils.cache import cache
from utils.rate_limiter import RateLimiter

ADMIN_EMAIL = "admin@school.example.com"
PARENT_EMAIL = "ana@family.example.com"
STRANGER_EMAIL = "ben@family.example.com"
PASSWORD = "SecureP@ss123!"


# ---------------------------------------------------------------------------
# The app, on a real database
# ---------------------------------------------------------------------------


@pytest.fixture
def db(each_database, monkeypatch):
    """The app's own database object, pointed at a throwaway database.

    Every module holds a reference to this one object, so moving the object moves
    them all, and code added later is covered without being listed here.
    """
    for attribute in ("db_type", "adapter", "db_path"):
        monkeypatch.setattr(
            db_manager,
            attribute,
            getattr(each_database, attribute, None),
            raising=False,
        )
    monkeypatch.setattr(db_manager, "_local", threading.local())
    monkeypatch.setitem(DatabaseManager._instances, "default", db_manager)
    for holder in (
        authentication.auth_manager,
        conversation_store,
        email_service,
        incident_logger,
        safety_monitor,
        session_manager,
    ):
        monkeypatch.setattr(holder, "db", db_manager)
    return db_manager


@pytest.fixture(autouse=True)
def refused(db, monkeypatch):
    """Statements the database refused. A test that expects one clears the list."""
    statements = []

    def watch(name):
        run = getattr(db.adapter, name)

        def wrapper(query, *args, **kwargs):
            try:
                return run(query, *args, **kwargs)
            except Exception as exc:
                statements.append(f"{exc} | {' '.join(query.split())}")
                raise

        monkeypatch.setattr(db.adapter, name, wrapper)

    for name in ("execute_query", "execute_write", "execute_many"):
        watch(name)
    yield statements
    assert statements == []


@pytest.fixture(autouse=True)
def reset_mail_goes_out_first(monkeypatch):
    """Links for a new password are sent after the answer. Here, before it."""
    monkeypatch.setattr(auth_routes._reset_mail, "submit", lambda work, *a: work(*a))


@pytest.fixture
def chat_app(monkeypatch):
    """Open WebUI, with the school's administrator. ``chats`` is what it holds."""
    fake = FakeOpenWebUI(monkeypatch)
    fake.add(ADMIN_EMAIL, "admin", PASSWORD, "Head Teacher")
    fake.chats = FakeChatPage(_Roles(fake))
    fake.chats.email_of = lambda user_id: next(
        user["email"] for user in fake.users if user["id"] == user_id
    )
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", fake.chats.url)
    yield fake
    fake.chats.stop()


class _Roles(MutableMapping):
    """The accounts of ``FakeOpenWebUI`` as ``FakeChatPage`` wants them: id -> role."""

    def __init__(self, chat_app):
        self._app = chat_app

    def __getitem__(self, user_id):
        return {u["id"]: u["role"] for u in self._app.users}[user_id]

    def __setitem__(self, user_id, role):
        self._app.add(f"{user_id}@school.example.com", role)["id"] = user_id

    def __delitem__(self, user_id):
        self._app.users.remove(next(u for u in self._app.users if u["id"] == user_id))

    def __iter__(self):
        return iter([u["id"] for u in self._app.users])

    def __len__(self):
        return len(self._app.users)


@pytest.fixture
def mailbox(monkeypatch):
    """Consent emails, as the arguments they were sent with."""
    sent = []

    async def record(**message):
        sent.append(message)
        return True

    monkeypatch.setattr(email_service, "enabled", True)
    for name in (
        "send_parental_consent_request",
        "send_parental_consent_confirmation",
        "send_voice_consent_request",
        "send_voice_consent_confirmation",
    ):
        monkeypatch.setattr(email_service, name, record)
    return sent


class Browser:
    """One visitor. Like a server process, it answers every request on one thread."""

    def __init__(self, loop):
        self.loop = loop
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://testserver"
        )

    def request(self, method, path, json=None):
        return self.loop.run(self.http.request(method, path, json=json))


class Caller(Browser):
    """Someone signed in."""

    def __init__(self, loop, login_path, email):
        super().__init__(loop)
        reply = self.request("POST", login_path, {"email": email, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        body = reply.json()
        self.id = body["session"]["parent_id"]
        self.http.headers["Authorization"] = f"Bearer {body['token']}"
        self.http.headers["X-CSRF-Token"] = body["csrf_token"]

    def __call__(self, method, path, json=None, expect=200):
        reply = self.request(method, path, json)
        assert reply.status_code == expect, f"{method} {path}: {reply.text}"
        return reply.json()


@pytest.fixture
def loop(db, monkeypatch):
    monkeypatch.setattr(
        RateLimiter, "check_rate_limit", lambda self, *a, **k: (True, {})
    )
    with asyncio.Runner() as runner:
        yield runner


@pytest.fixture
def admin(loop, chat_app):
    return Caller(loop, "/api/admin/login", ADMIN_EMAIL)


def _sign_up(loop, email):
    reply = Browser(loop).request(
        "POST",
        "/api/auth/register",
        {"email": email, "password": PASSWORD, "verify_password": PASSWORD},
    )
    assert reply.status_code == 200, reply.text
    return Caller(loop, "/api/auth/login", email)


@pytest.fixture
def parent(loop):
    return _sign_up(loop, PARENT_EMAIL)


@pytest.fixture
def stranger(loop):
    """A parent of another family."""
    return _sign_up(loop, STRANGER_EMAIL)


def _roster(*ages):
    return [
        {
            "name": f"Student {age}",
            "email": f"student{age}@school.example.com",
            "age": age,
            "grade_level": "4th",
        }
        for age in ages
    ]


SCHOOL_CONSENTS = {
    "accept_institutional_coppa": True,
    "school_name": "Lincoln School",
    "consent_given_by": "Pat Doe, principal",
}


def _import(admin, *ages, consent=True):
    return admin(
        "POST",
        "/api/admin/students/import",
        {
            "students": _roster(*ages),
            **(SCHOOL_CONSENTS if consent else {}),
        },
    )


def _imported(admin, *ages):
    result = _import(admin, *ages)
    return result["imported"], result["failed"]


def _new_passwords(admin, *profiles, expect=200):
    return admin(
        "POST", "/api/admin/students/passwords", {"profile_ids": profiles}, expect
    )


def _can_sign_in(email, password):
    reply = requests.post(
        "http://chat/api/v1/auths/signin",
        json={"email": email, "password": password},
        timeout=10,
    )
    return reply.status_code == 200


def _profile_of(db, age):
    (row,) = db.execute_query(
        "SELECT profile_id FROM child_profiles WHERE age = ?", (age,)
    )
    return row["profile_id"]


def _count(db, table):
    return db.execute_query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


# ---------------------------------------------------------------------------
# A new email address has to be confirmed
# ---------------------------------------------------------------------------

NEW_EMAIL = "ana.new@family.example.com"


@pytest.fixture
def post(monkeypatch):
    """Every rendered email, as ``(address, subject, text)``."""
    sent = []

    def deliver(to_email, subject, html_body, text_body=None):
        sent.append((to_email, subject, html_body))
        return True, None

    monkeypatch.setattr(email_service, "enabled", True)
    monkeypatch.setattr(email_service, "_send_email", deliver)
    return sent


def _code(message):
    (code,) = set(re.findall(r"\b[A-Z2-9]{4}-[A-Z2-9]{4}\b", message[2]))
    return code


def _address(caller):
    return caller("GET", "/api/auth/account")["notification_email"]


def _ask_for(caller, address, expect=200, password=PASSWORD):
    asked = {"new_email": address, "password": password}
    return caller("POST", "/api/auth/change-email", asked, expect)


def _type(caller, address, code, expect=200):
    return caller(
        "POST",
        "/api/auth/change-email/confirm",
        {"new_email": address, "code": code},
        expect,
    )


def test_an_address_changes_only_with_the_code_that_was_sent_there(parent, post, db):
    post.clear()
    _ask_for(parent, NEW_EMAIL)
    [message] = post
    assert message[0] == NEW_EMAIL
    assert _address(parent) == PARENT_EMAIL

    _type(parent, NEW_EMAIL, "ABCD-2345", expect=400)
    assert _address(parent) == PARENT_EMAIL

    # As people type it on a phone.
    typed = _code(message).replace("-", " ").lower()
    assert _type(parent, NEW_EMAIL.upper(), typed)["email"] == NEW_EMAIL
    assert _address(parent) == NEW_EMAIL
    [row] = db.execute_query("SELECT email_verified FROM accounts", ())
    assert row["email_verified"]
    # The old address hears of it, in case somebody else did this.
    assert [m[0] for m in post] == [NEW_EMAIL, PARENT_EMAIL]
    assert NEW_EMAIL not in post[1][2]


def test_a_code_is_good_for_one_address_one_account_and_one_use(parent, stranger, post):
    post.clear()
    _ask_for(parent, NEW_EMAIL)
    code = _code(post[0])
    _type(parent, "somebody@else.example.com", code, expect=400)
    _type(stranger, NEW_EMAIL, code, expect=400)
    _type(parent, NEW_EMAIL, code)
    _type(parent, NEW_EMAIL, code, expect=400)


def test_a_newer_code_replaces_the_older_one(parent, post):
    post.clear()
    _ask_for(parent, "typo@family.example.com")
    _ask_for(parent, NEW_EMAIL)
    _type(parent, "typo@family.example.com", _code(post[0]), expect=400)
    _type(parent, NEW_EMAIL, _code(post[1]))


def test_a_code_expires(parent, post, db):
    post.clear()
    _ask_for(parent, NEW_EMAIL)
    db.execute_write(
        "UPDATE auth_tokens SET expires_at = ? WHERE token_type = 'email_verification'",
        ("2026-01-01T00:00:00+00:00",),
    )
    _type(parent, NEW_EMAIL, _code(post[0]), expect=400)
    assert _address(parent) == PARENT_EMAIL


def test_links_that_went_to_the_old_address_end_with_it(parent, post):
    """They would confirm the new address, set the password, or consent for a child."""
    child = _add_child(parent, datetime.now().year - 9)
    post.clear()
    visitor = Browser(parent.loop)
    visitor.request("POST", "/api/auth/forgot-password", {"email": PARENT_EMAIL})
    parent(
        "POST",
        "/api/parental-consent/request",
        {
            "profile_id": child,
            "parent_email": PARENT_EMAIL,
            "child_name": "Elena",
            "child_age": 9,
        },
    )
    reset, consent = [re.search(r"token=([\w-]+)", m[2]).group(1) for m in post]
    _ask_for(parent, NEW_EMAIL)
    _type(parent, NEW_EMAIL, _code(post[-1]))

    new = {"new_password": "Another-1!", "verify_password": "Another-1!"}
    reply = visitor.request("POST", "/api/auth/reset-password", {"token": reset, **new})
    assert reply.status_code == 400
    reply = visitor.request(
        "POST",
        f"/api/parental-consent/verify?profile_id={child}",
        {
            "token": consent,
            "accept_terms": True,
            "electronic_signature": "Ana Lopez",
        },
    )
    assert reply.status_code == 400
    assert coppa_consent_block_reason(child)


def test_an_address_that_cannot_be_used_gets_no_email(
    parent, stranger, post, monkeypatch
):
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "nurse@school.org")
    post.clear()
    replies = [
        _ask_for(parent, address, expect=400)
        for address in (STRANGER_EMAIL, "nurse@school.org", "nonsense")
    ]
    # Nobody learns from the answer who the outside adult is.
    assert len({reply["detail"] for reply in replies}) == 1
    assert post == []


def test_an_address_taken_since_the_email_is_refused(parent, loop, post):
    post.clear()
    _ask_for(parent, NEW_EMAIL)
    code = _code(post[0])
    _sign_up(loop, NEW_EMAIL)
    _type(parent, NEW_EMAIL, code, expect=400)
    assert _address(parent) == PARENT_EMAIL


def test_without_email_an_address_cannot_be_confirmed(parent, monkeypatch):
    monkeypatch.setattr(email_service, "enabled", False)
    assert "email" in _ask_for(parent, NEW_EMAIL, expect=503)["detail"].lower()


def test_a_code_that_could_not_be_sent_is_not_called_sent(parent, monkeypatch):
    monkeypatch.setattr(email_service, "enabled", True)
    monkeypatch.setattr(email_service, "_send_email", lambda **_: (False, "refused"))
    _ask_for(parent, NEW_EMAIL, expect=503)


def test_codes_can_be_neither_guessed_nor_sent_without_end(parent, post, monkeypatch):
    seen = []

    def full(identifier, max_requests, window_seconds, limit_type, **_):
        seen.append((identifier, limit_type))
        return False, {"retry_after": 1200}

    monkeypatch.setattr("api.routes.auth.rate_limiter.check_rate_limit", full)
    post.clear()
    _ask_for(parent, NEW_EMAIL, expect=429)
    _type(parent, NEW_EMAIL, "ABCD-2345", expect=429)
    assert post == []
    # Counted for the account: a school shares one address on the network.
    assert len(set(seen)) == 2 and all(parent.id in who for who, _ in seen)


def test_an_address_set_by_an_administrator_counts_as_unconfirmed(
    admin, parent, post, db
):
    def confirmed():
        [row] = db.execute_query(
            "SELECT email_verified FROM accounts WHERE parent_id = ?", (parent.id,)
        )
        return bool(row["email_verified"])

    post.clear()
    _ask_for(parent, NEW_EMAIL)
    _type(parent, NEW_EMAIL, _code(post[0]))
    assert confirmed()

    path = f"/api/admin/accounts/{parent.id}"
    # The form sends every field, also the ones nobody changed.
    admin("PATCH", path, {"name": "Ana", "email": NEW_EMAIL})
    assert confirmed()

    post.clear()
    Browser(parent.loop).request(
        "POST", "/api/auth/forgot-password", {"email": NEW_EMAIL}
    )
    [old_link] = post
    admin("PATCH", path, {"email": "ana@work.example.com"})
    assert not confirmed()
    reply = Browser(parent.loop).request(
        "POST",
        "/api/auth/reset-password",
        {
            "token": re.search(r"token=([\w-]+)", old_link[2]).group(1),
            "new_password": "Another-1!",
            "verify_password": "Another-1!",
        },
    )
    assert reply.status_code == 400


# ---------------------------------------------------------------------------
# An open dashboard is not enough to keep, or take, an account
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("password", ["Wrong-Password-1!", ""])
def test_a_new_address_needs_the_password(parent, post, password):
    """Links for a new password go to that address."""
    post.clear()
    refused = _ask_for(parent, NEW_EMAIL, expect=400, password=password)
    assert "password" in refused["detail"]
    assert post == []
    assert _address(parent) == PARENT_EMAIL


def test_a_page_from_before_the_update_gets_an_answer_it_can_show(parent, post):
    reply = parent("POST", "/api/auth/change-email", {"new_email": NEW_EMAIL}, 400)
    assert isinstance(reply["detail"], str)


def test_the_password_cannot_be_guessed_from_an_open_dashboard(
    parent, post, monkeypatch
):
    counted = {}

    def count(identifier, max_requests, **_):
        counted[identifier] = counted.get(identifier, 0) + 1
        return counted[identifier] <= max_requests, {"retry_after": 1200}

    monkeypatch.setattr("api.routes.auth.rate_limiter.check_rate_limit", count)
    guess = {
        "current_password": "Guess-1!",
        "new_password": "Another-1!",
        "verify_password": "Another-1!",
    }
    for _ in range(5):
        parent("POST", "/api/auth/change-password", guess, 400)
        _ask_for(parent, NEW_EMAIL, expect=400, password="Guess-1!")
    parent("POST", "/api/auth/change-password", guess, 429)
    _ask_for(parent, NEW_EMAIL, expect=429)


@pytest.fixture
def owner(admin, db):
    """The person who set up a home install. Only the chat page has their password."""
    [row] = db.execute_query(
        "SELECT password_hash FROM accounts WHERE parent_id = ?", (admin.id,)
    )
    assert row["password_hash"] == "OPENWEBUI_AUTH"
    return admin


def test_the_owner_at_home_uses_the_password_from_the_chat_page(owner, post):
    _ask_for(owner, NEW_EMAIL, expect=400, password="Wrong-Password-1!")
    assert post == []
    _ask_for(owner, NEW_EMAIL)
    _type(owner, NEW_EMAIL, _code(post[0]))
    # The chat page still knows them by the old address.
    _ask_for(owner, "third@family.example.com")


def _signs_in(loop, email, path="/api/auth/login", password=PASSWORD):
    credentials = {"email": email, "password": password}
    return Browser(loop).request("POST", path, credentials).status_code


def test_the_owners_new_address_gets_the_alerts_and_both_sign_in(
    owner, post, loop, chat_app
):
    _ask_for(owner, NEW_EMAIL)
    _type(owner, NEW_EMAIL, _code(post[0]))
    for email in (ADMIN_EMAIL, NEW_EMAIL, ADMIN_EMAIL.upper()):
        assert _signs_in(loop, email) == 200, email
        assert _signs_in(loop, email, password="Wrong-Password-1!") == 401
        # Signing in to the admin page or the dashboard doesn't put the old one back.
        again = Caller(loop, "/api/admin/login", ADMIN_EMAIL)
        assert _address(again) == NEW_EMAIL
    assert again.id == owner.id
    assert again("GET", "/api/auth/account")["sign_in_email"] == ADMIN_EMAIL
    # The chat page is still asked by the address that it knows, without a link.
    chat_app.linked.clear()
    again("GET", "/api/admin/students")
    _ask_for(again, "third@family.example.com")


def test_an_owner_who_was_locked_out_before_can_sign_in_again(owner, loop, db):
    """Until 1.5.1 nothing kept the chat page's address once they had chosen another."""
    from core.authentication import auth_manager

    assert auth_manager.update_parent_email(owner.id, NEW_EMAIL)
    db.execute_write("UPDATE accounts SET username = 'pat_ab12cd34'")
    assert _signs_in(loop, "stranger@example.com") == 401
    assert _signs_in(loop, ADMIN_EMAIL) == 200
    assert _signs_in(loop, NEW_EMAIL) == 200


def test_an_address_that_was_never_confirmed_follows_the_chat_page(
    owner, loop, chat_app
):
    chat_app.user(ADMIN_EMAIL)["email"] = "moved@family.example.com"
    moved = Caller(loop, "/api/admin/login", "moved@family.example.com")
    assert moved.id == owner.id
    assert _address(moved) == "moved@family.example.com"
    assert _signs_in(loop, "moved@family.example.com") == 200


def test_the_owners_sign_in_never_takes_another_accounts_name(owner, loop, db):
    db.execute_write(
        "UPDATE accounts SET username = 'pat_ab12cd34' WHERE parent_id = ?",
        (owner.id,),
    )
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, device_id, password_hash, created_at) "
        "VALUES ('other', ?, 'd', 'x', CURRENT_TIMESTAMP)",
        (ADMIN_EMAIL,),
    )
    assert _signs_in(loop, ADMIN_EMAIL, "/api/admin/login") == 200
    [row] = db.execute_query(
        "SELECT username FROM accounts WHERE parent_id = ?", (owner.id,)
    )
    assert row["username"] == "pat_ab12cd34"


def test_an_owner_whose_chat_page_is_down_is_told_so(owner, post, chat_app):
    chat_app.reachable = False
    assert "chat page" in _ask_for(owner, NEW_EMAIL, expect=503)["detail"]
    assert post == []


def test_a_parent_is_never_checked_against_the_chat_page(parent, post, chat_app):
    """A child could have an account there under the parent's address."""
    chat_app.add(PARENT_EMAIL, "admin", "Chat-Page-1!")
    _ask_for(parent, NEW_EMAIL, expect=400, password="Chat-Page-1!")
    assert post == []


def test_a_deactivated_parent_is_signed_out_at_once(admin, parent):
    path = f"/api/admin/accounts/{parent.id}"
    children = f"/api/profiles/parent/{parent.id}"
    parent("GET", children)

    admin("PATCH", path, {"is_active": False})
    parent("GET", children, expect=401)

    # The old sign-in stays ended. A new one works.
    admin("PATCH", path, {"is_active": True})
    parent("GET", children, expect=401)
    Caller(parent.loop, "/api/auth/login", PARENT_EMAIL)("GET", children)


def test_an_account_deactivated_in_the_database_is_signed_out_too(parent, db):
    db.execute_write(
        "UPDATE accounts SET is_active = FALSE WHERE parent_id = ?", (parent.id,)
    )
    parent("GET", "/api/auth/account", expect=401)


def test_other_changes_by_an_administrator_leave_a_parent_signed_in(admin, parent):
    admin("PATCH", f"/api/admin/accounts/{parent.id}", {"name": "Ana Lopez"})
    parent("GET", "/api/auth/account")


def _sign_in(loop, password=PASSWORD):
    credentials = {"email": PARENT_EMAIL, "password": password}
    return Browser(loop).request("POST", "/api/auth/login", credentials).status_code


def test_after_a_lock_one_typing_mistake_does_not_lock_again(parent, db):
    for _ in range(5):
        assert _sign_in(parent.loop, "Wrong-Password-1!") == 401
    assert _sign_in(parent.loop) == 401

    an_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    db.execute_write("UPDATE accounts SET account_locked_until = ?", (an_hour_ago,))
    assert _sign_in(parent.loop, "Wrong-Password-1!") == 401
    assert _sign_in(parent.loop) == 200


def test_a_new_password_ends_a_lock(parent, post):
    post.clear()
    for _ in range(5):
        _sign_in(parent.loop, "Wrong-Password-1!")
    visitor = Browser(parent.loop)
    visitor.request("POST", "/api/auth/forgot-password", {"email": PARENT_EMAIL})
    token = re.search(r"token=([\w-]+)", post[0][2]).group(1)
    reply = visitor.request(
        "POST",
        "/api/auth/reset-password",
        {
            "token": token,
            "new_password": "Another-1!",
            "verify_password": "Another-1!",
        },
    )
    assert reply.status_code == 200
    assert _sign_in(parent.loop, "Another-1!") == 200


def test_the_wait_for_a_link_does_not_show_who_has_an_account(
    parent, post, monkeypatch
):
    """The answer came only after the email was sent, for real accounts alone."""
    answered, sent = threading.Event(), threading.Event()

    def slow_mail(**_):
        assert answered.wait(30)
        sent.set()
        return True, None

    monkeypatch.setattr(email_service, "_send_email", slow_mail)
    with ThreadPoolExecutor(max_workers=1) as mail:
        monkeypatch.setattr(auth_routes, "_reset_mail", mail)
        replies = [
            Browser(parent.loop).request(
                "POST", "/api/auth/forgot-password", {"email": address}
            )
            for address in (PARENT_EMAIL, "nobody@family.example.com")
        ]
        assert not sent.is_set()
        answered.set()
        assert sent.wait(30)
    known, unknown = replies
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


@pytest.fixture
def new_chat_page(monkeypatch):
    """The chat page before its first account."""
    return FakeOpenWebUI(monkeypatch)


def _set_up(loop, email="pat@example.com", password=PASSWORD):
    form = {"email": email, "password": password, "verify_password": password}
    return Browser(loop).request("POST", "/api/system/setup", form)


def _setup_is_offered(loop):
    status = Browser(loop).request("GET", "/api/system/setup-status").json()
    return status["needs_setup"]


def test_the_wizard_makes_one_owner_for_the_chat_page_and_here(db, loop, new_chat_page):
    assert _setup_is_offered(loop)
    made = _set_up(loop)
    assert made.status_code == 200, made.text
    assert new_chat_page.roles() == {"pat@example.com": "admin"}
    [account] = db.execute_query("SELECT parent_id, role, password_hash FROM accounts")
    assert made.json()["user_id"] == account["parent_id"]
    # The chat page keeps the password. A copy here would go on working after a change.
    assert (account["role"], account["password_hash"]) == ("admin", "OPENWEBUI_AUTH")
    assert not _setup_is_offered(loop)

    owner = Caller(loop, "/api/admin/login", "pat@example.com")
    assert owner.id == account["parent_id"]


def test_the_wizard_leaves_an_owned_chat_page_to_its_owner(db, loop, new_chat_page):
    new_chat_page.add("pat@example.com", "admin", PASSWORD)
    assert not _setup_is_offered(loop)
    refused = _set_up(loop, "visitor@example.com")
    assert refused.status_code == 403
    assert "on the chat page" in refused.json()["detail"]
    assert _count(db, "accounts") == 0
    Caller(loop, "/api/auth/login", "pat@example.com")


@pytest.mark.parametrize("password", ["short", "Aa1!" + "x" * 80])
def test_the_wizard_says_why_a_password_is_refused(db, loop, new_chat_page, password):
    refused = _set_up(loop, password=password)
    assert refused.status_code == 400
    assert "password" in refused.json()["detail"].lower()
    assert not new_chat_page.users and _count(db, "accounts") == 0


def test_the_wizard_works_while_the_chat_page_is_down(db, loop, new_chat_page):
    new_chat_page.reachable = False
    assert _setup_is_offered(loop)
    assert _set_up(loop).status_code == 200
    assert _count(db, "accounts") == 1

    # Their account on the chat page belongs to the one that they have here.
    new_chat_page.reachable = True
    new_chat_page.add("pat@example.com", "admin", PASSWORD)
    Caller(loop, "/api/admin/login", "pat@example.com")
    assert _count(db, "accounts") == 1


def test_only_one_of_many_visitors_becomes_the_owner_of_a_new_chat_page(
    db, new_chat_page
):
    assert _visitors_who_set_up(db) == 1
    assert len(new_chat_page.users) == 1


def test_only_one_of_many_visitors_becomes_the_first_administrator(db, new_chat_page):
    new_chat_page.reachable = False
    assert _visitors_who_set_up(db) == 1


def _visitors_who_set_up(db):
    together = threading.Barrier(8)

    def set_up(number):
        together.wait()
        try:
            execute_first_run_setup(
                email=f"visitor{number}@example.com",
                password=PASSWORD,
                verify_password=PASSWORD,
                sign_in_owner=sign_in_owner,
            )
        except SetupAlreadyCompletedError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as visitors:
        done = sum(visitors.map(set_up, range(8)))
    assert _count(db, "accounts") == 1
    return done


def test_study_note_counts_are_those_of_the_parents_own_children(
    admin, parent, stranger, tmp_path, monkeypatch
):
    monkeypatch.setattr(study_vault, "_explicit_root", tmp_path)
    child = _add_child(parent, datetime.now().year - 15)
    for name, notes in ((child, 1), ("somebody-elses-child", 3)):
        (tmp_path / name).mkdir()
        for number in range(notes):
            (tmp_path / name / f"{number}.md").write_text("Fractions")

    def counts(caller):
        status = caller("GET", "/api/vault/status")
        [vault] = [
            app_
            for app_ in caller("GET", "/api/apps/status")["apps"]
            if app_["id"] == "vault"
        ]
        assert vault["details"]["total_notes"] == status["total_notes"]
        assert "vault_path" not in status
        return status["profiles_with_notes"], status["total_notes"]

    assert counts(parent) == (1, 1)
    assert counts(stranger) == (0, 0)
    assert counts(admin) == (2, 4)


# ---------------------------------------------------------------------------
# Only an adult administers the chat page and /admin
# ---------------------------------------------------------------------------

# Every route that gives a child a login, and what it is asked for.
LOGIN_ROUTES = {
    "import": lambda admin: (
        "/api/admin/students/import",
        {
            "students": _roster(9),
            **SCHOOL_CONSENTS,
        },
    ),
    "one student": lambda admin: (
        "/api/admin/profiles",
        {
            "parent_id": admin.id,
            "name": "Elena",
            "age": 14,
            "grade_level": "8th",
            "email": "elena@school.example.com",
            "password": PASSWORD,
        },
    ),
    "family": lambda admin: (
        "/api/admin/families",
        {
            "parent": {"name": "Ana", "email": PARENT_EMAIL},
            "children": [{"name": "Elena", "birthdate": "2010-03-02", "grade": "8th"}],
        },
    ),
}
every_login_route = pytest.mark.parametrize(
    "route", LOGIN_ROUTES.values(), ids=LOGIN_ROUTES.keys()
)


def _bootstrap(monkeypatch, email=ADMIN_EMAIL, password=PASSWORD):
    """Step 5 of enterprise/README.md. Returns the exit code."""
    arguments = ["--non-interactive", "--email", email, "--password", password]
    monkeypatch.setattr("sys.argv", ["bootstrap_admin.py", *arguments])
    return bootstrap_admin.main()


@pytest.fixture
def dashboard_admin(loop, chat_app):
    """An administrator of snflwr.ai whom the chat page does not know, which is
    what the bootstrap script used to leave behind."""
    chat_app.users.clear()
    created, _ = authentication.auth_manager.create_parent_account(
        username=ADMIN_EMAIL, password=PASSWORD, email=ADMIN_EMAIL, role="admin"
    )
    assert created
    return Caller(loop, "/api/admin/login", ADMIN_EMAIL)


@pytest.fixture
def student_admin(db, admin, chat_app):
    """A student whom an earlier version made an administrator of the chat page,
    and who has already signed in to /admin."""
    child = chat_app.add("first@school.example.com", "admin")
    signed_in = Caller(admin.loop, "/api/admin/login", child["email"])
    _import(admin, 9)
    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE age = 9", (child["id"],)
    )
    return signed_in


@every_login_route
def test_no_child_gets_the_first_account_on_the_chat_page(
    db, dashboard_admin, chat_app, route
):
    detail = dashboard_admin("POST", *route(dashboard_admin), expect=409)["detail"]

    assert "bootstrap_admin.py" in detail and "deploy.sh" in detail
    assert chat_app.users == []
    assert _count(db, "child_profiles") == 0
    assert _count(db, "accounts") == 1


@every_login_route
def test_no_child_is_added_without_the_chat_pages_administrator(
    db, dashboard_admin, chat_app, route
):
    chat_app.add("caretaker@school.example.com", "admin")
    detail = dashboard_admin("POST", *route(dashboard_admin), expect=409)["detail"]

    assert "sign in" in detail and "bootstrap" not in detail
    assert len(chat_app.users) == 1
    assert _count(db, "child_profiles") == 0


@every_login_route
def test_no_child_is_added_while_the_chat_page_is_down(db, admin, chat_app, route):
    chat_app.reachable = False
    admin("POST", *route(admin), expect=503)
    assert _count(db, "child_profiles") == 0
    assert _count(db, "accounts") == 1


def test_a_students_rights_are_never_used_to_add_children(
    db, student_admin, admin, chat_app
):
    # The chat page knows none of the administrator's addresses.
    nobody = "nobody@school.example.com"
    db.execute_write(
        "UPDATE accounts SET username = ?, encrypted_email = ? WHERE parent_id = ?",
        (nobody, get_email_crypto().encrypt_email(nobody), admin.id),
    )
    chat_app.linked.clear()
    admin("POST", *LOGIN_ROUTES["one student"](admin), expect=409)
    assert _count(db, "child_profiles") == 1


@pytest.mark.parametrize("role", ["admin", "pending"])
def test_a_new_login_with_another_role_is_removed(db, admin, chat_app, role):
    chat_app.forced_role = role
    result = _import(admin, 9)

    assert result["imported"] == 0
    assert "ordinary user" in result["failed"][0]["error"]
    assert chat_app.roles() == {ADMIN_EMAIL: "admin"}
    assert _count(db, "child_profiles") == 0


def test_a_new_login_that_cannot_be_removed_loses_its_rights(
    db, admin, chat_app, monkeypatch
):
    chat_app.forced_role = "admin"
    monkeypatch.setattr("api.routes.admin._owui_delete_user", lambda *_: False)
    result = _import(admin, 9)

    assert "ordinary user" in result["failed"][0]["error"]
    assert chat_app.roles()["student9@school.example.com"] == "user"
    assert _count(db, "child_profiles") == 0


def test_an_administrators_login_is_not_given_to_a_student(db, admin, chat_app):
    chat_app.add("student9@school.example.com", "admin")
    result = _import(admin, 9)

    assert "administrator" in result["failed"][0]["error"]
    assert chat_app.roles()["student9@school.example.com"] == "admin"
    assert _count(db, "child_profiles") == 0


def test_a_waiting_login_is_opened_for_its_student(db, admin, chat_app):
    chat_app.add("student9@school.example.com", "pending")
    (login,) = _import(admin, 9)["logins"]
    assert chat_app.roles()["student9@school.example.com"] == "user"
    assert _can_sign_in(login["sign_in_name"], login["password"])


def test_a_student_cannot_open_the_admin_page(loop, student_admin, chat_app):
    reply = Browser(loop).request(
        "POST",
        "/api/admin/login",
        {"email": "first@school.example.com", "password": PASSWORD},
    )
    assert reply.status_code == 403
    assert "student" in reply.json()["detail"]
    # The session from before the student had a profile has ended too.
    student_admin("GET", "/api/admin/accounts", expect=401)


def test_a_student_cannot_open_the_parent_dashboard(loop, db, student_admin):
    """The account in snflwr.ai can get a password through "forgot password"."""
    hashed = authentication.auth_manager.ph.hash(PASSWORD)
    db.execute_write(
        "UPDATE accounts SET password_hash = ? WHERE parent_id = ?",
        (hashed, student_admin.id),
    )
    for path in ("/api/auth/login", "/api/admin/login"):
        reply = Browser(loop).request(
            "POST", path, {"email": "first@school.example.com", "password": PASSWORD}
        )
        assert reply.status_code in (401, 403), path
    student_admin("GET", f"/api/profiles/parent/{student_admin.id}", expect=401)


def test_deleting_a_student_who_is_an_administrator_is_refused(
    db, student_admin, admin, chat_app
):
    """The chat page keeps such an account, and without the profile nothing would
    show any more that it is a child's."""
    child = _profile_of(db, 9)
    for path, body in (
        (f"profiles/{child}", None),
        ("profiles", [child]),
        (f"accounts/{admin.id}", None),
        ("accounts", [admin.id]),
    ):
        reply = admin("DELETE", f"/api/admin/{path}", body, expect=409)
        assert "administrator" in reply["detail"]
    assert _count(db, "child_profiles") == 1


def test_a_student_is_deleted_together_with_their_login(db, dashboard_admin, chat_app):
    child = chat_app.add("first@school.example.com", "admin")
    profile = dashboard_admin(
        "POST",
        "/api/admin/profiles",
        {
            "parent_id": dashboard_admin.id,
            "name": "Elena",
            "age": 9,
            "grade_level": "4th",
        },
    )["profile_id"]
    db.execute_write("UPDATE child_profiles SET owui_user_id = ?", (child["id"],))

    reply = dashboard_admin("DELETE", f"/api/admin/profiles/{profile}", expect=409)
    assert "sign in" in reply["detail"]
    assert _count(db, "child_profiles") == 1

    # Repaired as the guide says: an adult is the administrator.
    chat_app.users.insert(0, chat_app.add(ADMIN_EMAIL, "admin"))
    chat_app.users.pop()
    child["role"] = "user"
    admin = Caller(dashboard_admin.loop, "/api/admin/login", ADMIN_EMAIL)
    admin("DELETE", f"/api/admin/profiles/{profile}")
    assert _count(db, "child_profiles") == 0
    assert set(chat_app.roles()) == {ADMIN_EMAIL}


def test_a_student_can_be_deleted_while_the_chat_page_is_down(db, admin, chat_app):
    _import(admin, 9)
    chat_app.reachable = False
    admin("DELETE", f"/api/admin/profiles/{_profile_of(db, 9)}")
    assert _count(db, "child_profiles") == 0


def test_an_owner_with_a_profile_of_their_own_can_still_sign_in(db, loop, admin):
    _import(admin, 9)
    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE age = 9", (admin.id,)
    )
    admin("GET", "/api/admin/accounts")
    Caller(loop, "/api/admin/login", ADMIN_EMAIL)


def test_bootstrap_makes_the_adult_the_administrator_of_both(
    db, loop, chat_app, monkeypatch
):
    chat_app.users.clear()
    assert _bootstrap(monkeypatch) == 0
    admin = Caller(loop, "/api/admin/login", ADMIN_EMAIL)
    logins = _import(admin, 9, 14)["logins"]
    passwords = dict(zip((9, 14), (login["password"] for login in logins), strict=True))

    assert chat_app.roles() == {
        ADMIN_EMAIL: "admin",
        "student9@school.example.com": "user",
        "student14@school.example.com": "user",
    }
    assert _count(db, "accounts") == 1
    for age in (9, 14):
        reply = Browser(loop).request(
            "POST",
            "/api/admin/login",
            {"email": f"student{age}@school.example.com", "password": passwords[age]},
        )
        assert reply.status_code == 403


def test_bootstrap_again_finishes_an_older_install(
    db, loop, dashboard_admin, chat_app, monkeypatch
):
    dashboard_admin(
        "POST",
        "/api/admin/profiles",
        {
            "parent_id": dashboard_admin.id,
            "name": "Elena",
            "age": 14,
            "grade_level": "9th",
        },
    )
    assert _bootstrap(monkeypatch) == 0
    assert _bootstrap(monkeypatch) == 0

    assert chat_app.roles() == {ADMIN_EMAIL: "admin"}
    admin = Caller(loop, "/api/admin/login", ADMIN_EMAIL)
    assert admin.id == dashboard_admin.id
    assert _count(db, "accounts") == 1
    assert len(admin("GET", "/api/admin/students")) == 1
    assert _import(admin, 9)["imported"] == 1


def test_an_owner_who_moved_from_home_is_a_parent_at_the_school(
    db, loop, chat_app, monkeypatch, capsys
):
    """The move makes them one. The chat page that knew their password stayed home."""
    owner = _sign_up(loop, PARENT_EMAIL)
    child = _add_child(owner, datetime.now().year - 14)
    db.execute_write("UPDATE accounts SET password_hash = 'OPENWEBUI_AUTH'")
    chat_app.users.clear()

    assert _bootstrap(monkeypatch, email=PARENT_EMAIL) == 1
    assert "parent's account" in capsys.readouterr().out
    assert chat_app.roles() == {}
    assert _bootstrap(monkeypatch) == 0
    admin = Caller(loop, "/api/admin/login", ADMIN_EMAIL)

    links = []
    monkeypatch.setattr(
        email_service,
        "send_password_reset_email",
        lambda **message: links.append(message["reset_token"]) or (True, None),
    )
    visitor = Browser(loop)
    visitor.request("POST", "/api/auth/forgot-password", {"email": PARENT_EMAIL})
    reply = visitor.request(
        "POST",
        "/api/auth/reset-password",
        {"token": links[0], "new_password": PASSWORD, "verify_password": PASSWORD},
    )
    assert reply.status_code == 200, reply.text
    owner = Caller(loop, "/api/auth/login", PARENT_EMAIL)
    children = owner("GET", f"/api/profiles/parent/{owner.id}")
    assert [c["profile_id"] for c in children["profiles"]] == [child]
    owner("GET", "/api/admin/students", expect=403)
    (login,) = _new_passwords(admin, child)["logins"]
    assert _can_sign_in(login["sign_in_name"], login["password"])


def test_bootstrap_creates_nothing_while_the_chat_page_is_down(
    db, chat_app, monkeypatch, capsys
):
    chat_app.reachable = False
    assert _bootstrap(monkeypatch) == 1
    assert "chat page" in capsys.readouterr().out
    assert _count(db, "accounts") == 0


def test_bootstrap_needs_the_chat_pages_administrator(
    db, chat_app, monkeypatch, capsys
):
    chat_app.add("teacher@school.example.com", "user")
    for email in ("nobody@school.example.com", "teacher@school.example.com"):
        assert _bootstrap(monkeypatch, email) == 1
        assert "administrator" in capsys.readouterr().out
    assert _count(db, "accounts") == 0


def test_bootstrap_refuses_a_students_account(db, student_admin, monkeypatch, capsys):
    accounts = _count(db, "accounts")
    db.execute_write("DELETE FROM accounts WHERE parent_id = ?", (student_admin.id,))
    assert _bootstrap(monkeypatch, "first@school.example.com") == 1
    assert "student" in capsys.readouterr().out
    assert _count(db, "accounts") == accounts - 1


def test_bootstrap_with_a_wrong_password_changes_nothing(
    db, dashboard_admin, chat_app, monkeypatch, capsys
):
    assert _bootstrap(monkeypatch, password="An0ther-P@ss!") == 1
    assert "password" in capsys.readouterr().out
    assert chat_app.users == []


# ---------------------------------------------------------------------------
# A school adds its students
# ---------------------------------------------------------------------------


def test_admin_sign_in_keeps_no_chat_app_token(db, admin):
    (account,) = db.execute_query("SELECT is_active, owui_token FROM accounts")
    assert not account["owui_token"]
    assert account["is_active"]
    assert _count(db, "auth_tokens") == 1


def test_imported_students_can_chat(db, admin, chat_app):
    assert _imported(admin, 9, 14) == (2, [])

    assert chat_app.roles() == {
        ADMIN_EMAIL: "admin",
        "student9@school.example.com": "user",
        "student14@school.example.com": "user",
    }
    assert coppa_consent_block_reason(_profile_of(db, 9)) is None
    assert coppa_consent_block_reason(_profile_of(db, 14)) is None

    (consent,) = db.execute_query("SELECT * FROM parental_consent_log")
    assert consent["profile_id"] == _profile_of(db, 9)
    assert consent["consent_method"] == "institutional"
    assert consent["electronic_signature"] == "Pat Doe, principal, for Lincoln School"
    assert consent["ip_address"] and consent["user_agent"]
    assert consent["is_active"]

    students = {s["age"]: s for s in admin("GET", "/api/admin/students")}
    assert students[9]["name"] == "Student 9"
    assert students[9]["parental_consent_given"] and students[9]["coppa_verified"]
    assert not students[14]["parental_consent_given"]


def _ask_again(db):
    """What an upgrade does when the notice to parents has changed."""
    db.execute_write("DELETE FROM schema_migrations WHERE version = '0015'")
    assert runner.upgrade(manager=db) == ["0015"]


def test_a_school_consents_again_after_the_notice_changed(db, admin, chat_app):
    _imported(admin, 9, 10, 14)
    ours, parents_child, teenager = (_profile_of(db, age) for age in (9, 10, 14))
    db.execute_write(
        "UPDATE child_profiles SET parental_consent_method = 'email_plus' "
        "WHERE profile_id = ?",
        (parents_child,),
    )
    assert admin("GET", "/api/admin/students/consent-renewal")["waiting"] == 0

    _ask_again(db)

    assert coppa_consent_block_reason(ours)
    assert coppa_consent_block_reason(teenager) is None
    renewal = admin("GET", "/api/admin/students/consent-renewal")
    assert renewal["waiting"] == 1 and renewal["what_is_new"]

    renewed = admin("POST", "/api/admin/students/consent-renewal", SCHOOL_CONSENTS)

    assert renewed == {"renewed": 1, "failed": 0}
    assert coppa_consent_block_reason(ours) is None
    # Only the parent who consented can do it again.
    assert coppa_consent_block_reason(parents_child)
    assert admin("GET", "/api/admin/students/consent-renewal")["waiting"] == 0
    (record,) = db.execute_query(
        "SELECT * FROM parental_consent_log WHERE consent_type = 'renewed'"
    )
    assert record["profile_id"] == ours
    assert record["notice_version"] == NOTICE_VERSION
    assert record["electronic_signature"] == "Pat Doe, principal, for Lincoln School"


@pytest.mark.parametrize(
    "missing", ["school_name", "consent_given_by", "accept_institutional_coppa"]
)
def test_a_school_that_consents_again_names_itself(db, admin, missing):
    for body in (
        {k: v for k, v in SCHOOL_CONSENTS.items() if k != missing},
        {**SCHOOL_CONSENTS, missing: False if missing.startswith("accept") else "  "},
    ):
        admin("POST", "/api/admin/students/consent-renewal", body, expect=422)


def test_a_parent_can_not_consent_for_the_school(db, parent):
    parent("GET", "/api/admin/students/consent-renewal", expect=403)
    parent("POST", "/api/admin/students/consent-renewal", SCHOOL_CONSENTS, expect=403)


def _student(age):
    return f"student{age}@school.example.com"


@pytest.fixture
def older_roster(db, admin, chat_app):
    """Imported by version 1.1.0, which gave everybody the same password."""
    _import(admin, 9, 14, 16)
    for age in (9, 14, 16):
        chat_app.user(_student(age))["password"] = PASSWORD
    return {age: _profile_of(db, age) for age in (9, 14, 16)}


def test_every_imported_student_gets_their_own_password(db, admin, chat_app, caplog):
    result = _import(admin, 9, 14, 16)

    logins = {login["sign_in_name"]: login for login in result["logins"]}
    assert list(logins) == [_student(9), _student(14), _student(16)]
    assert logins[_student(9)]["name"] == "Student 9"
    assert logins[_student(9)]["grade_level"] == "4th"
    assert result["chat_url"]
    passwords = [login["password"] for login in result["logins"]]
    assert len(set(passwords)) == 3
    for email in logins:
        works = [p for p in passwords if _can_sign_in(email, p)]
        assert works == [logins[email]["password"]]

    saved = "".join(
        str(dict(row))
        for table in ("child_profiles", "accounts", "audit_log")
        for row in db.execute_query(f"SELECT * FROM {table}")
    )
    assert not any(p in saved or p in caplog.text for p in passwords)


@pytest.mark.parametrize("path", ["import", "passwords"])
def test_a_password_list_is_not_kept_by_the_browser(db, admin, older_roster, path):
    body = {
        "import": {"students": _roster(17)},
        "passwords": {"profile_ids": [older_roster[9]]},
    }[path]
    reply = admin.request("POST", f"/api/admin/students/{path}", body)
    assert reply.status_code == 200
    assert reply.headers["Cache-Control"] == "no-store"


def test_one_password_for_everybody_is_refused(db, admin, chat_app, caplog):
    """An older admin page still open in a browser asks for this."""
    body = {"students": _roster(14), "password": "Same-For-All-1!"}
    admin("POST", "/api/admin/students/import", body, expect=422)

    assert _count(db, "child_profiles") == 0
    assert "Same-For-All-1!" not in caplog.text
    assert "422" in caplog.text


def test_an_older_roster_gets_new_passwords(db, admin, older_roster, caplog):
    result = _new_passwords(admin, *older_roster.values())

    assert result["failed"] == []
    assert [login["profile_id"] for login in result["logins"]] == [
        *older_roster.values()
    ]
    passwords = {login["sign_in_name"]: login["password"] for login in result["logins"]}
    assert len(set(passwords.values())) == 3
    for age in older_roster:
        assert not _can_sign_in(_student(age), PASSWORD)
        assert _can_sign_in(_student(age), passwords[_student(age)])
    assert result["logins"][0]["name"] == "Student 9"
    assert not any(p in caplog.text for p in passwords.values())
    assert "chat_login" in str(admin("GET", "/api/admin/audit-log"))


def test_a_deactivated_students_old_password_ends_too(admin, older_roster):
    """Their chats are still there for whoever signs in."""
    child = older_roster[9]
    admin("PATCH", f"/api/admin/profiles/{child}", {"is_active": False})
    assert len(_new_passwords(admin, child)["logins"]) == 1
    assert not _can_sign_in(_student(9), PASSWORD)


def test_new_passwords_go_on_after_a_student_who_cannot_have_one(
    admin, chat_app, older_roster
):
    chat_app.user(_student(9))["role"] = "admin"
    result = _new_passwords(admin, "nobody", *older_roster.values())

    assert len(result["logins"]) == 2
    unknown, administrator = result["failed"]
    assert "not found" in unknown["error"]
    assert administrator["name"] == "Student 9"
    assert "administrator" in administrator["error"]
    assert _can_sign_in(_student(9), PASSWORD)


def test_the_chat_pages_oldest_account_is_explained(admin, chat_app, older_roster):
    """Open WebUI lets nobody else change it. It is not a fault that passes."""
    student = chat_app.user(_student(9))
    chat_app.users.remove(student)
    chat_app.users.insert(0, student)

    result = _new_passwords(admin, *older_roster.values())
    assert len(result["logins"]) == 2
    [failed] = result["failed"]
    assert failed["name"] == "Student 9"
    assert "oldest account" in failed["error"]
    assert "not answering" not in failed["error"]

    path = f"/api/profiles/{older_roster[9]}/chat-login"
    assert admin("POST", path, expect=409)["detail"] == failed["error"]
    assert _can_sign_in(_student(9), PASSWORD)
    # The guide that the message names has that section.
    guide = Path("docs/guides/ADMIN_BOOTSTRAP.md").read_text(encoding="utf-8")
    [section] = re.findall('"([^"]+)"', failed["error"])
    assert f"### {section}\n" in guide


def test_passwords_made_before_the_chat_page_stopped_are_shown(
    admin, chat_app, older_roster, monkeypatch
):
    """They are saved nowhere else, so an error page would lose them."""
    from api.routes import chat_login

    set_password, changed = chat_login._set_password, set()

    def stops_after_the_first(user_id, password, token):
        if changed - {user_id}:
            chat_app.reachable = False
        changed.add(user_id)
        set_password(user_id, password, token)

    monkeypatch.setattr(chat_login, "_set_password", stops_after_the_first)
    result = _new_passwords(admin, *older_roster.values())

    assert [login["sign_in_name"] for login in result["logins"]] == [_student(9)]
    assert [f["name"] for f in result["failed"]] == ["Student 14", "Student 16"]
    assert all("not answering" in f["error"] for f in result["failed"])


def test_a_student_without_a_login_gets_one(db, admin, chat_app, older_roster):
    """For children who came along from a home install."""
    chat_app.users.remove(chat_app.user(_student(9)))
    (login,) = _new_passwords(admin, older_roster[9])["logins"]

    assert login["sign_in_name"] == "student@snflwr.local"
    assert _can_sign_in(login["sign_in_name"], login["password"])
    (row,) = db.execute_query("SELECT owui_user_id FROM child_profiles WHERE age = 9")
    assert row["owui_user_id"] == chat_app.user(login["sign_in_name"])["id"]


def test_new_passwords_need_the_chat_pages_administrator(dashboard_admin):
    reply = _new_passwords(dashboard_admin, "somebody", expect=409)
    assert "chat page" in reply["detail"]


def test_importing_a_student_again_changes_nothing(db, admin, chat_app, older_roster):
    result = _import(admin, 9)

    assert (result["imported"], result["logins"]) == (0, [])
    assert "already" in result["failed"][0]["error"]
    assert _count(db, "child_profiles") == 3
    assert _can_sign_in(_student(9), PASSWORD)


def test_an_adults_login_is_not_given_to_a_student(db, admin, chat_app):
    """A teacher who once administered the chat page, and is now an ordinary user."""
    adult = chat_app.add(_student(9), "admin")
    Caller(admin.loop, "/api/admin/login", adult["email"])
    adult["role"] = "user"

    result = _import(admin, 9)
    assert "adult" in result["failed"][0]["error"]
    assert _count(db, "child_profiles") == 0
    assert _can_sign_in(_student(9), PASSWORD)


def test_the_safety_contacts_login_is_not_given_to_a_student(
    db, admin, chat_app, monkeypatch
):
    """The school's counselor may use the chat page. An import must not lock them out."""
    chat_app.add(_student(9), "user")
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", _student(9).upper())

    result = _import(admin, 9)
    assert "SAFETY_CONTACT_EMAIL" in result["failed"][0]["error"]
    assert _count(db, "child_profiles") == 0
    assert _can_sign_in(_student(9), PASSWORD)


@pytest.mark.parametrize("missing", ["school_name", "consent_given_by"])
def test_a_school_that_consents_has_to_say_who_it_is(db, admin, chat_app, missing):
    body = {**SCHOOL_CONSENTS, missing: "  "}
    with pytest.raises(AssertionError, match=missing):
        admin("POST", "/api/admin/students/import", {"students": _roster(9), **body})
    assert set(chat_app.roles()) == {ADMIN_EMAIL}
    # Nobody consents for a teenager here, so there is nobody to name.
    result = admin(
        "POST", "/api/admin/students/import", {"students": _roster(14), **body}
    )
    assert result["imported"] == 1


def test_under_13_is_refused_without_institutional_consent(db, admin, chat_app):
    result = _import(admin, 9, 14, consent=False)
    assert result["imported"] == 1
    assert [f["email"] for f in result["failed"]] == ["student9@school.example.com"]
    assert set(chat_app.roles()) == {ADMIN_EMAIL, "student14@school.example.com"}
    assert _count(db, "child_profiles") == 1


@pytest.mark.parametrize(
    "refuse",
    ["INSERT INTO parental_consent_log", "UPDATE child_profiles"],
    ids=["record", "status"],
)
def test_import_fails_a_child_whose_consent_was_not_saved(
    db, admin, refused, monkeypatch, refuse
):
    write = db.execute_write

    def broken(query, params=()):
        if refuse in " ".join(query.split()):
            return write("INSERT INTO no_such_table (id) VALUES (1)")
        return write(query, params)

    with monkeypatch.context() as patch:
        patch.setattr(db, "execute_write", broken)
        result = _import(admin, 9, 14)

    assert result["imported"] == 1
    (failure,) = result["failed"]
    assert failure["email"] == "student9@school.example.com"
    assert "consent" in failure["error"].lower()
    # Nothing is left behind, so importing the same child again is safe.
    assert _count(db, "child_profiles") == 1
    assert _count(db, "parental_consent_log") == 0
    assert len(refused) == 1
    refused.clear()

    assert _imported(admin, 9) == (1, [])
    assert coppa_consent_block_reason(_profile_of(db, 9)) is None


def test_child_stays_blocked_if_the_failed_import_cannot_be_undone(
    db, admin, refused, monkeypatch
):
    write = db.execute_write

    def broken(query, params=()):
        if re.search("parental_consent_log|DELETE FROM child_profiles", query):
            return write("INSERT INTO no_such_table (id) VALUES (1)")
        return write(query, params)

    with monkeypatch.context() as patch:
        patch.setattr(db, "execute_write", broken)
        result = _import(admin, 9)

    assert result["imported"] == 0
    assert len(result["failed"]) == 1
    assert coppa_consent_block_reason(_profile_of(db, 9))
    refused.clear()


def test_admin_manages_accounts_and_students(db, admin, chat_app):
    account = admin(
        "POST",
        "/api/admin/accounts",
        {"name": "Ana", "email": PARENT_EMAIL, "password": PASSWORD},
    )["parent_id"]
    child = admin(
        "POST",
        "/api/admin/profiles",
        {
            "parent_id": account,
            "name": "Elena",
            "age": 9,
            "grade_level": "4th",
            "email": "elena@school.example.com",
            "password": PASSWORD,
        },
    )["profile_id"]
    # Only an import can accept consent for the school.
    assert coppa_consent_block_reason(child)

    for active in (False, True):
        admin("PATCH", f"/api/admin/accounts/{account}", {"is_active": active})
        admin(
            "PATCH",
            f"/api/admin/profiles/{child}",
            {"is_active": active, "name": "Elena R"},
        )
        (listed,) = admin("GET", "/api/admin/profiles/all")["profiles"]
        assert (listed["is_active"], listed["name"]) == (active, "Elena R")
        listed = admin("GET", "/api/admin/accounts")["accounts"]
        assert {a["parent_id"]: a["is_active"] for a in listed}[account] is active

    stats = admin("GET", "/api/admin/stats")
    assert "error" not in str(stats).lower()
    admin(
        "POST",
        "/api/admin/sync",
        {"admin_id": "second", "email": "b@school.example.com"},
    )
    admin("GET", f"/api/admin/{admin.id}")

    admin("DELETE", f"/api/admin/profiles/{child}")
    admin("DELETE", "/api/admin/accounts", [account])
    assert _count(db, "child_profiles") == 0
    assert set(chat_app.roles()) == {ADMIN_EMAIL}


def _families(db, admin, chat_app):
    """Two parents with a child each, whose chats are in both programs."""
    parents, children = [], []
    for name in ("ana", "ben"):
        parents.append(
            admin(
                "POST",
                "/api/admin/accounts",
                {
                    "name": name,
                    "email": f"{name}@family.example.com",
                    "password": PASSWORD,
                },
            )["parent_id"]
        )
        children.append(
            admin(
                "POST",
                "/api/admin/profiles",
                {
                    "parent_id": parents[-1],
                    "name": "Elena",
                    "age": 14,
                    "grade_level": "9th",
                    "email": f"{name}@school.example.com",
                    "password": PASSWORD,
                },
            )["profile_id"]
        )
        db.execute_write(
            "INSERT INTO withheld_chats (chat_key, profile_id) VALUES (?, ?)",
            (name, children[-1]),
        )
    for user in chat_app.users:
        chat_app.chats.add_chat(user["id"], days_old=1)
    return parents, children


DELETIONS = {
    "one child": lambda admin, parents, children: [
        admin("DELETE", f"/api/admin/profiles/{child}") for child in children
    ],
    "several children": lambda admin, parents, children: [
        admin("DELETE", "/api/admin/profiles", children)
    ],
    "one family": lambda admin, parents, children: [
        admin("DELETE", f"/api/admin/accounts/{parent}") for parent in parents
    ],
    "several families": lambda admin, parents, children: [
        admin("DELETE", "/api/admin/accounts", parents)
    ],
}


@pytest.mark.parametrize("delete", DELETIONS.values(), ids=DELETIONS)
def test_an_admins_deletion_reaches_the_chat_page(db, admin, chat_app, delete):
    parents, children = _families(db, admin, chat_app)

    assert all(answer["chats_removed"] for answer in delete(admin, parents, children))

    assert set(chat_app.roles()) == {ADMIN_EMAIL}
    assert {chat.owner for chat in chat_app.chats.chats.values()} == {admin.id}
    assert _count(db, "withheld_chats") == 0
    assert admin("GET", "/api/admin/chat-deletions") == {
        "unfinished": 0,
        "since": None,
        "reason": None,
    }


@pytest.mark.parametrize("delete", DELETIONS.values(), ids=DELETIONS)
def test_an_admin_sees_and_finishes_what_the_chat_page_still_has(
    db, admin, chat_app, delete
):
    parents, children = _families(db, admin, chat_app)
    chat_app.chats.stop()
    chat_app.reachable = False

    answers = delete(admin, parents, children)

    assert not any(answer["chats_removed"] for answer in answers)
    assert _count(db, "child_profiles") == 0
    for method, path in (("GET", ""), ("POST", "/retry")):
        state = admin(method, f"/api/admin/chat-deletions{path}")
        # Which child, or why a chat was left out, is not for this page.
        assert set(state) == {"unfinished", "since", "reason"}
        assert state["unfinished"] == 2
        assert state["reason"] == "The chat page did not answer."

    chat_app.chats.start(chat_app.chats.port)
    assert admin("POST", "/api/admin/chat-deletions/retry")["unfinished"] == 0
    assert set(chat_app.roles()) == {ADMIN_EMAIL}


def test_only_an_administrator_sees_unfinished_deletions(parent):
    parent("GET", "/api/admin/chat-deletions", expect=403)
    parent("POST", "/api/admin/chat-deletions/retry", expect=403)


def test_admin_reviews_activity_and_alerts(db, admin):
    _import(admin, 9)
    child = _profile_of(db, 9)
    _alert(db, admin.id, child)

    (alert,) = admin("GET", "/api/admin/alerts/all")["alerts"]
    admin("GET", "/api/admin/alerts/all?include_acknowledged=true")
    admin("GET", "/api/admin/activity")
    log = admin("GET", "/api/admin/audit-log")
    assert "student_bulk_import" in str(log)
    admin("DELETE", "/api/admin/alerts", [alert["alert_id"]])
    assert _count(db, "parent_alerts") == 0
    admin("DELETE", "/api/admin/profiles/none", expect=404)


def _topic_note(db, child):
    """The note that a parent gets when the child asks about puberty."""
    with patch("safety.incident_logger.escalation.get_email_system", return_value=None):
        incident_logger.log_incident(
            profile_id=child,
            session_id=None,
            incident_type="asked_about_puberty",
            severity="minor",
            content_snippet="left out",
        )


def test_another_familys_topic_notes_are_nowhere_for_an_administrator(
    db, admin, chat_app
):
    """That a child asked about puberty is for the parent of the child alone."""
    (ana, _), (hers, _) = _families(db, admin, chat_app)
    before = admin("GET", "/api/admin/stats")
    _topic_note(db, hers)
    assert _count(db, "parent_alerts") == 1

    for path in (
        "/api/admin/alerts/all",
        "/api/admin/alerts/all?include_acknowledged=true",
        f"/api/safety/alerts/{ana}",
        f"/api/safety/incidents/{hers}",
        f"/api/profiles/{hers}/export",
        "/api/admin/activity",
        "/api/admin/audit-log",
    ):
        assert "puberty" not in json.dumps(admin("GET", path)), path
    # Nor may a number say that there is something which the list doesn't show.
    assert admin("GET", "/api/admin/stats") == before
    numbers = "\n".join(PrometheusMetrics().get_safety_metrics())
    assert "snflwr_safety_incidents_24h 0" in numbers
    assert "snflwr_alerts_unacknowledged 0" in numbers


def test_an_administrator_still_gets_alerts_and_the_notes_about_their_own_child(
    db, admin, chat_app
):
    """At home the parent who set the program up is its administrator."""
    (ana, _), (hers, mine) = _families(db, admin, chat_app)
    db.execute_write(
        "UPDATE child_profiles SET parent_id = ? WHERE profile_id = ?",
        (admin.id, mine),
    )
    _topic_note(db, mine)
    _topic_note(db, hers)
    (own,) = admin("GET", "/api/admin/alerts/all")["alerts"]
    assert own["profile_id"] == mine and "puberty" in own["message"]

    db.execute_write(
        "INSERT INTO parent_alerts (parent_id, alert_type, severity, message, "
        "timestamp) VALUES (?, 'language', 'major', 'x', ?)",
        (ana, datetime.now(timezone.utc).isoformat()),
    )
    alerts = admin("GET", "/api/admin/alerts/all")["alerts"]
    assert {a["parent_id"] for a in alerts} == {admin.id, ana}
    assert admin("GET", "/api/admin/stats")["pending_alerts"] == 2


# ---------------------------------------------------------------------------
# A parent adds a child, gives consent, and takes it back
# ---------------------------------------------------------------------------


def _add_child(parent, birth_year, name="Elena"):
    return parent(
        "POST",
        "/api/profiles/",
        {
            "parent_id": parent.id,
            "name": name,
            "birthdate": f"{birth_year}-01-01",
            "grade_level": "4th",
        },
        expect=201,
    )["profile_id"]


def _ask_for_consent(parent, child, mailbox):
    """Request the consent email and return the link's address in it."""
    parent(
        "POST",
        "/api/parental-consent/request",
        {
            "profile_id": child,
            "parent_email": PARENT_EMAIL,
            "child_name": "Elena",
            "child_age": 9,
        },
    )
    link = urlparse(mailbox[-1]["consent_url"])
    query = parse_qs(link.query)
    assert query["profile_id"] == [child]
    return f"{link.path}?profile_id={child}", {
        "token": query["token"][0],
        "electronic_signature": "Ana Rivera",
        "accept_terms": True,
    }


def test_parental_consent_from_request_to_withdrawal(db, parent, mailbox):
    child = _add_child(parent, datetime.now().year - 10)
    _alert(db, parent.id, child)
    assert coppa_consent_block_reason(child)

    path, form = _ask_for_consent(parent, child, mailbox)
    parent("POST", path, form)
    assert coppa_consent_block_reason(child) is None
    parent("POST", path, form, expect=409)  # the link works once

    status = parent("GET", f"/api/parental-consent/status/{child}")
    assert status["consent_status"]["consent_given"] is True
    assert [c["is_active"] for c in status["consent_history"]] == [True]

    parent(
        "POST",
        "/api/parental-consent/revoke",
        {"profile_id": child, "reason": "changed my mind"},
    )
    for table in ("child_profiles", "parental_consent_log", "safety_incidents"):
        assert _count(db, table) == 0
    (record,) = db.execute_query(
        "SELECT user_id, success FROM audit_log "
        "WHERE event_type = 'parental_consent_revoked'"
    )
    assert record["user_id"] == parent.id
    assert record["success"]


@pytest.mark.parametrize("chat_page_runs", [True, False])
def test_withdrawal_reaches_the_chat_page(
    db, admin, parent, mailbox, chat_app, monkeypatch, chat_page_runs
):
    chat_page = chat_app.chats
    alerts = []
    monkeypatch.setattr(
        email_service, "send_operator_alert", lambda **alert: alerts.append(alert)
    )
    child = _add_child(parent, datetime.now().year - 10)
    path, form = _ask_for_consent(parent, child, mailbox)
    parent("POST", path, form)
    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?",
        (chat_page.add_child("owui-elena"), child),
    )
    chat_page.add_chat("owui-elena", days_old=1)
    if not chat_page_runs:
        chat_page.stop()

    answer = parent("POST", "/api/parental-consent/revoke", {"profile_id": child})

    assert _count(db, "child_profiles") == 0
    assert answer["chat_account_removed"] is chat_page_runs
    assert ("still has a copy" in answer["message"]) is not chat_page_runs
    unfinished = admin("GET", "/api/admin/chat-deletions")["unfinished"]
    if chat_page_runs:
        assert chat_page.left_of("owui-elena") == []
        assert (unfinished, alerts) == (0, [])
    else:
        assert unfinished == 1
        (alert,) = alerts
        assert "owui-elena" in alert["description"]


def test_an_export_holds_every_chat(db, parent):
    child = _add_child(parent, datetime.now().year - 15)
    session = session_manager.create_session(child, parent.id).session_id
    chat = conversation_store.create_conversation(session, child).conversation_id
    conversation_store.add_message(chat, "user", "Question 0")
    for n in range(1, 60):
        db.execute_write(
            "INSERT INTO conversations "
            "(conversation_id, session_id, profile_id, created_at, updated_at) "
            "SELECT ?, session_id, profile_id, created_at, updated_at "
            "FROM conversations WHERE conversation_id = ?",
            (f"chat-{n}", chat),
        )
        conversation_store.add_message(f"chat-{n}", "user", f"Question {n}")

    export = parent("GET", f"/api/profiles/{child}/export")

    assert export["total_conversations"] == 60
    asked = {m["content"] for c in export["conversations"] for m in c["messages"]}
    assert asked == {f"Question {n}" for n in range(60)}


def test_a_parent_consents_again_after_the_notice_changed(db, parent, mailbox):
    child = _add_child(parent, datetime.now().year - 10)
    path, form = _ask_for_consent(parent, child, mailbox)
    assert mailbox[-1]["consented_before"] is False
    parent("POST", path, form)
    path, form = _ask_for_consent(parent, child, mailbox)  # not opened until later

    _ask_again(db)

    assert coppa_consent_block_reason(child)
    (shown,) = parent("GET", f"/api/profiles/parent/{parent.id}")["profiles"]
    assert shown["consent_was_for_older_notice"]
    assert not shown["parental_consent_verified"]
    parent("POST", path, form, expect=400)  # a link from the older email

    path, form = _ask_for_consent(parent, child, mailbox)
    assert mailbox[-1]["consented_before"] is True
    parent("POST", path, form)

    assert coppa_consent_block_reason(child) is None
    (shown,) = parent("GET", f"/api/profiles/parent/{parent.id}")["profiles"]
    assert not shown["consent_was_for_older_notice"]
    records = db.execute_query(
        "SELECT consent_type, notice_version FROM parental_consent_log "
        "ORDER BY consent_date"
    )
    assert [r["consent_type"] for r in records] == ["initial", "renewed"]
    assert records[-1]["notice_version"] == NOTICE_VERSION


def test_teenager_needs_no_consent(db, parent):
    child = _add_child(parent, datetime.now().year - 15)
    (row,) = db.execute_query(
        "SELECT parental_consent_given, coppa_verified FROM child_profiles"
    )
    assert not row["parental_consent_given"]
    assert not row["coppa_verified"]
    assert coppa_consent_block_reason(child) is None

    # The birth year was wrong. Nobody ever consented for this child.
    parent("PATCH", f"/api/profiles/{child}", {"age": 12})
    assert coppa_consent_block_reason(child)


def test_consent_status_of_an_unknown_child_is_not_reported_as_saved(db):
    from core.age_verification import AgeVerificationManager

    assert not AgeVerificationManager(db).update_profile_consent_status(
        "nobody", True, datetime.now(timezone.utc).isoformat(), "institutional"
    )


def test_parent_manages_a_child(db, parent):
    child = _add_child(parent, datetime.now().year - 10)
    parent("PATCH", f"/api/profiles/{child}", {"name": "Elena R"})
    assert parent("GET", f"/api/profiles/{child}")["name"] == "Elena R"
    parent("GET", f"/api/profiles/parent/{parent.id}")
    parent("GET", f"/api/profiles/{child}/stats")
    parent("GET", f"/api/profiles/{child}/export")
    parent("GET", f"/api/analytics/usage/{child}")
    parent("GET", f"/api/analytics/activity/{child}")
    parent("DELETE", f"/api/profiles/{child}")
    parent("POST", f"/api/profiles/{child}/reactivate")
    assert parent("GET", f"/api/profiles/{child}")["is_active"] is True


# ---------------------------------------------------------------------------
# Safety
# ---------------------------------------------------------------------------


def _alert(db, parent_id, child):
    """A safety incident and the alert about it."""
    now = datetime.now(timezone.utc).isoformat()
    db.execute_write(
        "INSERT INTO safety_incidents "
        "(profile_id, incident_type, severity, timestamp) VALUES (?, ?, ?, ?)",
        (child, "language", "major", now),
    )
    incident = db.execute_query("SELECT incident_id FROM safety_incidents")[0]
    db.execute_write(
        "INSERT INTO parent_alerts (parent_id, alert_type, severity, message, "
        "related_incident_id, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
        (parent_id, "language", "major", "x", incident["incident_id"], now),
    )
    return incident["incident_id"]


def test_parent_reads_and_closes_alerts(db, parent):
    child = _add_child(parent, datetime.now().year - 10)
    incident = _alert(db, parent.id, child)

    (alert,) = parent("GET", f"/api/safety/alerts/{parent.id}")["alerts"]
    assert parent("GET", f"/api/safety/incidents/{child}")["count"] == 1
    parent("GET", f"/api/safety/stats/{child}")
    parent("POST", f"/api/safety/alerts/{alert['alert_id']}/acknowledge")
    assert parent("GET", f"/api/safety/alerts/{parent.id}")["count"] == 0
    parent(
        "POST",
        f"/api/safety/incidents/{incident}/resolve",
        {"resolution_notes": "talked about it"},
    )


def test_a_wrongly_blocked_message_is_reported_and_reviewed(db, admin, parent):
    child = _add_child(parent, datetime.now().year - 10)
    report = {
        "profile_id": child,
        "message_text": "Tell me about the Battle of Gettysburg",
        "block_reason": "violence",
        "triggered_keywords": ["battle"],
        "educator_note": "History homework",
    }
    number = parent("POST", "/api/safety/false-positive", report)["id"]

    (stored,) = db.execute_query("SELECT * FROM safety_false_positives")
    assert "Gettysburg" not in str(dict(stored))
    assert "homework" not in str(dict(stored))
    assert "battle" not in str(dict(stored))

    (listed,) = admin("GET", "/api/admin/false-positives")["false_positives"]
    assert listed["id"] == number
    assert listed["message_text"] == report["message_text"]
    assert listed["triggered_keywords"] == '["battle"]'
    assert listed["educator_note"] == report["educator_note"]

    admin(
        "PATCH",
        f"/api/admin/false-positives/{number}",
        {"reviewed_by": ADMIN_EMAIL},
    )
    assert admin("GET", "/api/admin/false-positives")["count"] == 0


# ---------------------------------------------------------------------------
# Speaking to the tutor
# ---------------------------------------------------------------------------

VOICE = "/api/parental-consent/voice"


def _hears(loop, db, child):
    """What the chat page is told when this child records something."""
    from config import INTERNAL_API_KEY

    db.execute_write(
        "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?",
        (f"chat-{child}", child),
    )
    page = Browser(loop)
    page.http.headers["Authorization"] = f"Bearer {INTERNAL_API_KEY}"
    reply = page.request("GET", f"/api/chat-page/voice/chat-{child}")
    assert reply.status_code == 200, reply.text
    return reply.json()["allowed"]


def _consented(parent, mailbox, age=9, **more):
    child = _add_child(parent, datetime.now().year - age, name=f"Child of {age}")
    path, signed = _ask_for_consent(parent, child, mailbox)
    parent("POST", path, {**signed, **more})
    return child


def _voice_link(parent, child, mailbox):
    reply = parent("POST", f"{VOICE}/children/{child}/allow")
    assert reply == {"status": "email_sent"}
    link = urlparse(mailbox[-1]["consent_url"])
    query = parse_qs(link.query)
    return f"{link.path}?profile_id={child}", {
        "token": query["token"][0],
        "electronic_signature": "Ana Martin",
        "accept_terms": True,
    }


def test_a_parent_signs_before_a_young_child_may_speak(db, loop, parent, mailbox):
    child = _consented(parent, mailbox)
    assert not _hears(loop, db, child)

    path, signed = _voice_link(parent, child, mailbox)
    assert not _hears(loop, db, child)  # the email alone changes nothing
    nobody = Browser(loop)
    unsigned = {**signed, "accept_terms": False}
    assert nobody.request("POST", path, unsigned).status_code == 400
    assert not _hears(loop, db, child)

    assert nobody.request("POST", path, signed).status_code == 200
    assert _hears(loop, db, child)
    assert parent("GET", f"{VOICE}/children")["allowed"] == [child]
    assert nobody.request("POST", path, signed).status_code == 409
    (record,) = db.execute_query(
        "SELECT * FROM parental_consent_log WHERE consent_type = 'voice_input'"
    )
    assert record["electronic_signature"] == "Ana Martin" and record["is_active"]

    parent("POST", f"{VOICE}/children/{child}/stop")
    assert not _hears(loop, db, child)
    assert parent("GET", f"{VOICE}/children")["allowed"] == []
    states = db.execute_query(
        "SELECT consent_type, is_active FROM parental_consent_log"
    )
    # The consent to the profile isn't touched.
    assert {r["consent_type"]: bool(r["is_active"]) for r in states} == {
        "initial": True,
        "voice_input": False,
    }


def test_a_link_is_good_for_one_kind_of_consent(db, loop, parent, mailbox):
    waiting = _add_child(parent, datetime.now().year - 8, name="Leo")
    profile_path, for_profile = _ask_for_consent(parent, waiting, mailbox)
    child = _consented(parent, mailbox)
    voice_path, for_voice = _voice_link(parent, child, mailbox)

    nobody = Browser(loop)
    for path, body in (
        (f"{VOICE}/verify?profile_id={waiting}", for_profile),
        (f"/api/parental-consent/verify?profile_id={child}", for_voice),
        (f"{VOICE}/verify?profile_id={waiting}", for_voice),
    ):
        assert nobody.request("POST", path, body).status_code in (400, 404), path
    assert _count(db, "voice_permissions") == 0
    assert coppa_consent_block_reason(waiting)


def test_speaking_can_be_allowed_with_the_profile_but_is_never_assumed(
    db, loop, parent, mailbox
):
    silent = _consented(parent, mailbox)
    assert not _hears(loop, db, silent)
    speaks = _consented(parent, mailbox, age=8, allow_voice=True)
    assert _hears(loop, db, speaks)
    assert mailbox[-1]["voice"] is True


def test_speaking_waits_for_the_consent_to_the_profile(db, loop, parent, mailbox):
    child = _add_child(parent, datetime.now().year - 9)
    parent("POST", f"{VOICE}/children/{child}/allow", expect=409)
    assert mailbox == []
    # Even with a row, for example after the notice to parents has changed.
    db.execute_write(
        "INSERT INTO voice_permissions VALUES (?, ?, ?, 'email_plus')",
        (child, parent.id, "2026-12-29"),
    )
    assert not _hears(loop, db, child)


def test_without_a_confirmation_email_nothing_changes(
    db, loop, parent, mailbox, monkeypatch
):
    child = _consented(parent, mailbox)
    path, signed = _voice_link(parent, child, mailbox)

    async def lost(**message):
        return False

    with monkeypatch.context() as patched:
        patched.setattr(email_service, "send_voice_consent_confirmation", lost)
        assert Browser(loop).request("POST", path, signed).status_code == 503
    assert not _hears(loop, db, child)
    # and the same link still works
    assert Browser(loop).request("POST", path, signed).status_code == 200


def test_from_13_on_it_is_a_switch(db, loop, parent, mailbox):
    child = _add_child(parent, datetime.now().year - 15)
    assert not _hears(loop, db, child)
    assert parent("POST", f"{VOICE}/children/{child}/allow") == {"status": "allowed"}
    assert _hears(loop, db, child) and mailbox == []

    # A click isn't a consent when the age turns out to have been wrong.
    db.execute_write(
        "UPDATE child_profiles SET age = 11, coppa_verified = TRUE, "
        "parental_consent_given = TRUE WHERE profile_id = ?",
        (child,),
    )
    assert not _hears(loop, db, child)


def test_a_closed_profile_does_not_speak(db, loop, parent):
    child = _add_child(parent, datetime.now().year - 15)
    parent("POST", f"{VOICE}/children/{child}/allow")
    db.execute_write(
        "UPDATE child_profiles SET is_active = FALSE WHERE profile_id = ?", (child,)
    )
    assert not _hears(loop, db, child)


def test_a_school_allows_speaking_only_for_its_own_students(
    db, loop, admin, parent, mailbox
):
    _imported(admin, 9, 14)
    young, older = _profile_of(db, 9), _profile_of(db, 14)
    at_home = _consented(parent, mailbox, age=10)
    everybody = {"profile_ids": [young, older, at_home, young]}

    for body in (
        everybody,
        {**everybody, "allow": True},
        {**everybody, "allow": True, **SCHOOL_CONSENTS, "school_name": " "},
    ):
        admin("POST", "/api/admin/students/speaking", body, expect=422)
    assert _count(db, "voice_permissions") == 0

    allow = {**everybody, "allow": True, **SCHOOL_CONSENTS}
    assert admin("POST", "/api/admin/students/speaking", allow) == {
        "changed": 2,
        "skipped": 1,
    }
    listed = admin("GET", "/api/admin/students/speaking")
    assert set(listed["allowed"]) == {young, older}
    assert [_hears(loop, db, c) for c in (young, older, at_home)] == [True, True, False]
    signatures = db.execute_query(
        "SELECT electronic_signature FROM parental_consent_log "
        "WHERE consent_type = 'voice_input'"
    )
    assert [r["electronic_signature"] for r in signatures] == [
        "Pat Doe, principal, for Lincoln School"
    ] * 2

    stop = {**everybody, "allow": False}
    assert admin("POST", "/api/admin/students/speaking", stop)["changed"] == 2
    assert not _hears(loop, db, young)


def test_the_chat_page_says_how_its_program_is_doing(db, loop, parent):
    from config import INTERNAL_API_KEY

    page = Browser(loop)
    said = lambda state: page.request("POST", "/api/chat-page/voice", {"model": state})
    assert said("ready").status_code == 401
    page.http.headers["Authorization"] = f"Bearer {INTERNAL_API_KEY}"
    program = lambda: parent("GET", f"{VOICE}/children")["program"]

    assert program() == {"state": "missing", "why": None}
    assert said("missing").json() == {"wanted": False}
    child = _add_child(parent, datetime.now().year - 15)
    parent("POST", f"{VOICE}/children/{child}/allow")
    assert said("failed: The disk is full.").json() == {"wanted": True}
    assert program() == {"state": "failed", "why": "The disk is full."}
    assert said("ready").json() == {"wanted": True}
    assert program() == {"state": "ready", "why": None}
    assert said("singing").status_code == 422


# ---------------------------------------------------------------------------
# Nobody reaches another family's child
# ---------------------------------------------------------------------------

# Every route that is told which child, or which record about a child, to work on,
# with the bodies to try. "own" is the caller's child; the rest is another family's.
_NO_BODY = (None,)
FAMILY_ROUTES = {
    "POST /api/chat/send": (
        {"profile_id": "{child}", "message": "Go on"},
        {"profile_id": "{child}", "session_id": "{session}", "message": "Go on"},
        {"profile_id": "{own}", "session_id": "{session}", "message": "Go on"},
    ),
    "POST /api/chat/end-session?session_id={session_id}": _NO_BODY,
    "POST /api/profiles/": (
        {"parent_id": "{parent}", "name": "Mia", "age": 9, "grade_level": "4th"},
    ),
    "GET /api/profiles/parent/{parent_id}": _NO_BODY,
    "GET /api/profiles/parent/{parent_id}/upcoming-deletions": _NO_BODY,
    "GET /api/profiles/{profile_id}": _NO_BODY,
    "PATCH /api/profiles/{profile_id}": ({"name": "Mia"},),
    "DELETE /api/profiles/{profile_id}": _NO_BODY,
    "POST /api/profiles/{profile_id}/reactivate": _NO_BODY,
    "POST /api/profiles/{profile_id}/chat-login": _NO_BODY,
    "GET /api/profiles/{profile_id}/stats": _NO_BODY,
    "GET /api/profiles/{profile_id}/export": _NO_BODY,
    "GET /api/safety/alerts/{parent_id}": _NO_BODY,
    "POST /api/safety/alerts/{alert_id}/acknowledge": _NO_BODY,
    "GET /api/safety/incidents/{profile_id}": _NO_BODY,
    "GET /api/safety/stats/{profile_id}": _NO_BODY,
    "POST /api/safety/incidents/{incident_id}/resolve": ({"resolution_notes": "x"},),
    "POST /api/safety/false-positive": (
        {"profile_id": "{child}", "message_text": "volcano", "block_reason": "x"},
    ),
    "GET /api/analytics/usage/{profile_id}": _NO_BODY,
    "GET /api/analytics/activity/{profile_id}": _NO_BODY,
    "GET /api/analytics/messages/{session_id}": _NO_BODY,
    "POST /api/parental-consent/request": (
        {
            "profile_id": "{child}",
            "parent_email": STRANGER_EMAIL,
            "child_name": "Elena",
            "child_age": 9,
        },
    ),
    "POST /api/parental-consent/revoke": ({"profile_id": "{child}"},),
    "GET /api/parental-consent/status/{profile_id}": _NO_BODY,
    "POST /api/parental-consent/voice/children/{profile_id}/allow": _NO_BODY,
    "POST /api/parental-consent/voice/children/{profile_id}/stop": _NO_BODY,
    "GET /api/vault/{profile_id}/notes": _NO_BODY,
    "POST /api/vault/{profile_id}/notes": (
        {"title": "Cells", "content": "Cells are the basic unit of life."},
    ),
    "GET /api/vault/{profile_id}/search?q=cells": _NO_BODY,
    "GET /api/vault/{profile_id}/notes/{note_id}": _NO_BODY,
    "DELETE /api/vault/{profile_id}/notes/{note_id}": _NO_BODY,
    "DELETE /api/vault/{profile_id}": _NO_BODY,
    "GET /api/vault/{profile_id}/flashcards": _NO_BODY,
    "GET /api/vault/{profile_id}/flashcards/export": _NO_BODY,
}

# These take an id too, but prove who is asking in another way.
OTHER_ROUTES = {
    "GET /api/auth/validate/{session_id}": "a sign-in token, not a child's session",
    "POST /api/parental-consent/verify": "the emailed token belongs to one child",
    "POST /api/parental-consent/voice/verify": "the emailed token belongs to one child",
    "GET /api/internal/profile-for-user/{user_id}": "only the server's own key",
    "POST /api/auth/policy-changes/{change_id}/read": "marks it for the caller only",
}


def _routes_that_take_an_id():
    """Method and path of every route with an id in its path, query or body."""
    api = app.openapi()
    for path, methods in api["paths"].items():
        for method, route in methods.items():
            names = [p["name"] for p in route.get("parameters", ())]
            for content in route.get("requestBody", {}).get("content", {}).values():
                model = content["schema"].get("$ref", "").rpartition("/")[2]
                schema = api["components"]["schemas"].get(model, content["schema"])
                names += schema.get("properties", {"ids": None})
            if any(re.search("(^|_)ids?$", name) for name in names):
                yield f"{method.upper()} {path}"


def test_every_route_that_takes_an_id_is_checked_here():
    """A new route has to be added to one of the lists above, or be admin only."""
    found = {r for r in _routes_that_take_an_id() if " /api/admin/" not in r}
    listed = {route.partition("?")[0] for route in FAMILY_ROUTES}
    assert found == listed | set(OTHER_ROUTES)


@pytest.fixture
def family(db, parent, tmp_path, monkeypatch):
    """A child with a chat, an alert and a study note, by the names routes use."""
    monkeypatch.setenv("VAULT_PATH", str(tmp_path / "vault"))
    child = _add_child(parent, datetime.now().year - 10)
    incident = _alert(db, parent.id, child)
    session = session_manager.create_session(child, parent.id).session_id
    chat = conversation_store.create_conversation(session, child).conversation_id
    conversation_store.add_message(chat, "user", "I am scared of the dark")
    note, _ = study_vault.save_note(
        child, title="Cells", content="Cells are the basic unit of life."
    )
    return {
        "child": child,
        "profile_id": child,
        "parent": parent.id,
        "parent_id": parent.id,
        "session": session,
        "session_id": session,
        "incident_id": incident,
        "alert_id": db.execute_query("SELECT alert_id FROM parent_alerts")[0][
            "alert_id"
        ],
        "note_id": note.note_id,
    }


def _ask(caller, route, body, ids):
    method, path = route.format(**ids).split(" ")
    if body is not None:
        body = {
            k: v.format(**ids) if isinstance(v, str) else v for k, v in body.items()
        }
    return caller.request(method, path, body)


def _everything_saved(db, tmp_path):
    """All rows and study notes, without the log of who asked for what."""
    tables = ("child_profiles", "sessions", "conversations", "messages")
    tables += ("safety_incidents", "parent_alerts", "safety_false_positives")
    tables += ("parental_consent_log", "auth_tokens", "voice_permissions")
    rows = {
        table: sorted(str(dict(r)) for r in db.execute_query(f"SELECT * FROM {table}"))
        for table in tables
    }
    notes = {p: p.read_text() for p in (tmp_path / "vault").rglob("*.md")}
    return rows, notes


def test_a_parent_cannot_reach_another_familys_child(
    db, family, stranger, mailbox, tmp_path
):
    family["own"] = _add_child(stranger, datetime.now().year - 10, name="Mia")
    before = _everything_saved(db, tmp_path)

    answers = {
        f"{route} {body or ''}": _ask(stranger, route, body, family).status_code
        for route, bodies in FAMILY_ROUTES.items()
        for body in bodies
    }

    assert {k: v for k, v in answers.items() if v != 403} == {}
    assert _everything_saved(db, tmp_path) == before
    assert mailbox == []


def test_the_dashboard_learns_what_is_deleted_soon(db, parent, family):
    db.execute_write(
        "UPDATE safety_incidents SET timestamp = ? WHERE incident_id = ?",
        (
            (datetime.now(timezone.utc) - timedelta(days=500)).isoformat(),
            family["incident_id"],
        ),
    )
    retention.record_notices(db)
    path = f"/api/profiles/parent/{family['parent']}/upcoming-deletions"
    soon = {d["kind"]: d for d in parent("GET", path)["deletions"]}
    assert soon["incident"] == {
        "kind": "incident",
        "profile_id": family["child"],
        "count": 1,
        "delete_on": (datetime.now(timezone.utc) + timedelta(days=30))
        .date()
        .isoformat(),
    }


def test_only_admins_reach_the_admin_routes(stranger):
    names = ("parent_id", "profile_id", "admin_id", "change_id")
    ids = dict.fromkeys(names, "x") | {"fp_id": 1}
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/admin/") and path != "/api/admin/login":
            for method in methods:
                reply = stranger.request(method.upper(), path.format(**ids))
                assert reply.status_code == 403, f"{method} {path}: {reply.text}"


def test_an_admin_reaches_every_child(admin, family):
    for route in FAMILY_ROUTES:
        if route.startswith("GET") and "flashcards/export" not in route:
            reply = _ask(admin, route, None, family)
            assert reply.status_code == 200, f"{route}: {reply.text}"
    (report,) = FAMILY_ROUTES["POST /api/safety/false-positive"]
    reply = _ask(admin, "POST /api/safety/false-positive", report, family)
    assert reply.status_code == 200, reply.text


def test_the_chat_apps_key_cannot_report_for_a_child(db, loop, family):
    """That key passes on chat messages. It has no say over a child's records."""
    from config import INTERNAL_API_KEY

    chat_app = Browser(loop)
    chat_app.http.headers["Authorization"] = f"Bearer {INTERNAL_API_KEY}"
    (report,) = FAMILY_ROUTES["POST /api/safety/false-positive"]
    reply = _ask(chat_app, "POST /api/safety/false-positive", report, family)
    assert reply.status_code == 403
    assert _count(db, "safety_false_positives") == 0


def test_a_chat_continues_only_the_childs_own_session(parent, family):
    message = {"message": "Go on", "session_id": family["session"]}
    # This child is still waiting for consent, so the answer needs no tutor.
    reply = parent("POST", "/api/chat/send", {"profile_id": family["child"], **message})
    assert reply["session_id"] == family["session"]

    sibling = _add_child(parent, datetime.now().year - 9, name="Leo")
    parent("POST", "/api/chat/send", {"profile_id": sibling, **message}, expect=403)


# ---------------------------------------------------------------------------
# Deleting a child leaves nothing about them
# ---------------------------------------------------------------------------

CHILD = "Marigold"


@pytest.fixture
def marigold(db, parent, admin, tmp_path, monkeypatch):
    """A child with a chat, a safety alert, a report, a note and an old export."""
    monkeypatch.setenv("VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setattr(system_config, "APP_DATA_DIR", tmp_path)
    child = _add_child(parent, datetime.now().year - 14, name=CHILD)
    session = session_manager.create_session(child, parent.id).session_id
    chat = conversation_store.create_conversation(session, child).conversation_id
    conversation_store.add_message(chat, "user", "I am scared of the dark")
    incident_logger.log_incident(
        child, "bullying", "major", "they push me", {}, session
    )
    parent(
        "POST",
        "/api/safety/false-positive",
        {"profile_id": child, "message_text": "volcano", "block_reason": "x"},
    )
    study_vault.save_note(child, title="Cells", content="Cells are the unit of life.")
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports" / f"user_{parent.id}_20260101_000000.json").write_text(CHILD)
    (alert,) = parent("GET", f"/api/safety/alerts/{parent.id}")["alerts"]
    assert CHILD in alert["description"]
    return child


def _tables(db):
    query = "SELECT name FROM sqlite_master WHERE type = 'table'"
    if db.db_type == "postgresql":
        query = (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        )
    return sorted(row["name"] for row in db.execute_query(query))


def _rows_with(db, *words):
    """Every row of every table in which one of the words appears."""
    found = {}
    for table in _tables(db):
        rows = [str(dict(r)) for r in db.execute_query(f"SELECT * FROM {table}")]
        rows = [row for row in rows if any(word in row for word in words)]
        if rows:
            found[table] = rows
    return found


WAYS_TO_DELETE = {
    "a parent withdraws consent": lambda parent, admin, child: parent(
        "POST",
        "/api/parental-consent/revoke",
        {"profile_id": child, "reason": f"{CHILD} goes to another school"},
    ),
    "the parent deletes the account": lambda parent, admin, child: parent(
        "POST", "/api/auth/delete-account", {"password": PASSWORD}
    ),
    "an admin deletes the student": lambda parent, admin, child: admin(
        "DELETE", f"/api/admin/profiles/{child}"
    ),
    "an admin deletes several": lambda parent, admin, child: admin(
        "DELETE", "/api/admin/profiles", [child]
    ),
    "an admin deletes the parent": lambda parent, admin, child: admin(
        "DELETE", f"/api/admin/accounts/{parent.id}"
    ),
    "an admin deletes several parents": lambda parent, admin, child: admin(
        "DELETE", "/api/admin/accounts", [parent.id]
    ),
}


@pytest.mark.parametrize("way", WAYS_TO_DELETE)
def test_deleting_a_child_leaves_ids_in_the_audit_log_and_nothing_else(
    db, parent, admin, marigold, tmp_path, way
):
    WAYS_TO_DELETE[way](parent, admin, marigold)

    assert _rows_with(db, CHILD) == {}
    assert set(_rows_with(db, marigold)) <= {"audit_log"}
    for table in ("sessions", "messages", "safety_incidents", "parent_alerts"):
        assert _count(db, table) == 0, table
    left = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert [p for p in left if CHILD in p.read_text(errors="ignore")] == []
    assert not (tmp_path / "vault" / marigold).exists()


def test_a_sibling_keeps_everything(db, parent, admin, marigold):
    sibling = _add_child(parent, datetime.now().year - 15, name="Leopold")
    incident_logger.log_incident(sibling, "bullying", "major", "they push me", {})
    study_vault.save_note(sibling, title="Atoms", content="Atoms are very small.")

    parent("POST", "/api/parental-consent/revoke", {"profile_id": marigold})

    (alert,) = parent("GET", f"/api/safety/alerts/{parent.id}")["alerts"]
    assert "Leopold" in alert["description"]
    assert parent("GET", f"/api/safety/incidents/{sibling}")["count"] == 1
    assert parent("GET", f"/api/vault/{sibling}/notes")["count"] == 1


# ---------------------------------------------------------------------------
# A failed query is never answered as "nothing there"
# ---------------------------------------------------------------------------


def _lose(db, table, monkeypatch):
    """Make the database refuse the statements about this table."""
    if table != "child_profiles":
        db.execute_write(f"ALTER TABLE {table} RENAME TO lost_{table}")
        return
    # Signing in reads this table as well, so only the reads of a profile fail.
    run = db.adapter.execute_query

    def without_profiles(query, *args, **kwargs):
        query = re.sub(r"(SELECT \* FROM) child_profiles", r"\1 lost_profiles", query)
        return run(query, *args, **kwargs)

    monkeypatch.setattr(db.adapter, "execute_query", without_profiles)


@pytest.mark.parametrize(
    "table, routes",
    [
        (
            "child_profiles",
            [
                "GET /api/profiles/parent/{parent_id}",
                "GET /api/profiles/{profile_id}",
                "GET /api/profiles/{profile_id}/export",
                "GET /api/safety/incidents/{profile_id}",
                "GET /api/analytics/messages/{session_id}",
                "GET /api/vault/{profile_id}/notes",
            ],
        ),
        (
            "parent_alerts",
            [
                "GET /api/safety/alerts/{parent_id}",
                "POST /api/safety/alerts/{alert_id}/acknowledge",
            ],
        ),
        (
            "safety_incidents",
            [
                "GET /api/safety/incidents/{profile_id}",
                "GET /api/profiles/{profile_id}/export",
            ],
        ),
        ("conversations", ["GET /api/profiles/{profile_id}/export"]),
        (
            "messages",
            [
                "GET /api/profiles/{profile_id}/export",
                "GET /api/analytics/messages/{session_id}",
            ],
        ),
    ],
)
def test_a_parent_is_told_that_a_read_failed(
    db, parent, family, refused, monkeypatch, table, routes
):
    cache.clear_all()  # a profile read a moment ago would hide the failure
    _lose(db, table, monkeypatch)
    for route in routes:
        method, path = route.split(" ", 1)
        reply = parent(method, path.format(**family), expect=503)
        assert reply["detail"] == "Service temporarily unavailable"
    assert refused
    refused.clear()


def test_a_withdrawal_that_fails_deletes_nothing_and_says_so(
    db, parent, family, refused, monkeypatch
):
    _lose(db, "audit_log", monkeypatch)
    parent(
        "POST",
        "/api/parental-consent/revoke",
        {"profile_id": family["child"]},
        expect=500,
    )
    assert _count(db, "child_profiles") == 1
    assert _count(db, "messages") == 1
    refused.clear()
