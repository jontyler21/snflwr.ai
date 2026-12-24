"""The admin, profile, consent and safety routes, on every database we deploy.

Most route tests replace the database with a mock, and the rest use SQLite. That
hid a class of fault that made the school version unusable: PostgreSQL refuses the
numbers 1 and 0 in a true/false column, which SQLite accepts. Nobody could import
a student, and consent for children under 13 was never saved.

Nothing here is mocked except Open WebUI and the mail server. A route may catch a
database error and carry on, so each test also fails if any statement was refused.
"""

import asyncio
import re
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("email_validator")

import core.authentication as authentication
from api.server import app
from core.coppa_gate import coppa_consent_block_reason
from core.email_service import email_service
from core.session_manager import session_manager
from core.study_vault import study_vault
from safety.incident_logger import incident_logger
from safety.safety_monitor import safety_monitor
from storage.conversation_store import conversation_store
from storage.database import DatabaseManager, db_manager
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


@pytest.fixture
def chat_app(monkeypatch):
    """Open WebUI: its sign-in, and the accounts it was asked to create."""
    accounts = {}

    def reply(status, body=None):
        return SimpleNamespace(status_code=status, json=lambda: body, text="")

    def post(url, json=None, headers=None, **_):
        path = urlparse(url).path
        if path == "/api/v1/auths/signin":
            if (json["email"], json["password"]) != (ADMIN_EMAIL, PASSWORD):
                return reply(400, {"detail": "wrong password"})
            return reply(
                200,
                {
                    "id": "owui-admin",
                    "name": "Head Teacher",
                    "email": ADMIN_EMAIL,
                    "role": "admin",
                    "token": "owui-jwt",
                },
            )
        assert path == "/api/v1/auths/add"
        if headers != {"Authorization": "Bearer owui-jwt"}:
            return reply(403, {"detail": "no token"})
        accounts[json["email"]] = f"owui-{len(accounts) + 1}"
        return reply(200, {"id": accounts[json["email"]]})

    def delete(url, **_):
        gone = urlparse(url).path.rsplit("/", 1)[1]
        for email in [e for e, i in accounts.items() if i == gone]:
            del accounts[email]
        return reply(200, True)

    monkeypatch.setattr("requests.post", post)
    monkeypatch.setattr("requests.delete", delete)
    return accounts


@pytest.fixture
def mailbox(monkeypatch):
    """Consent emails, as the arguments they were sent with."""
    sent = []

    async def record(**message):
        sent.append(message)
        return True

    monkeypatch.setattr(email_service, "enabled", True)
    for name in ("send_parental_consent_request", "send_parental_consent_confirmation"):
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


def _import(admin, *ages, consent=True):
    return admin(
        "POST",
        "/api/admin/students/import",
        {
            "students": _roster(*ages),
            "password": PASSWORD,
            "accept_institutional_coppa": consent,
        },
    )


def _profile_of(db, age):
    (row,) = db.execute_query(
        "SELECT profile_id FROM child_profiles WHERE age = ?", (age,)
    )
    return row["profile_id"]


def _count(db, table):
    return db.execute_query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


# ---------------------------------------------------------------------------
# A school adds its students
# ---------------------------------------------------------------------------


def test_admin_sign_in_keeps_the_chat_app_token(db, admin):
    (account,) = db.execute_query("SELECT is_active, owui_token FROM accounts")
    assert account["owui_token"] == "owui-jwt"
    assert account["is_active"]
    assert _count(db, "auth_tokens") == 1


def test_imported_students_can_chat(db, admin, chat_app):
    assert _import(admin, 9, 14) == {"imported": 2, "failed": []}

    assert set(chat_app) == {
        "student9@school.example.com",
        "student14@school.example.com",
    }
    assert coppa_consent_block_reason(_profile_of(db, 9)) is None
    assert coppa_consent_block_reason(_profile_of(db, 14)) is None

    (consent,) = db.execute_query("SELECT * FROM parental_consent_log")
    assert consent["profile_id"] == _profile_of(db, 9)
    assert consent["consent_method"] == "institutional"
    assert consent["is_active"]

    students = {s["age"]: s for s in admin("GET", "/api/admin/students")}
    assert students[9]["name"] == "Student 9"
    assert students[9]["parental_consent_given"] and students[9]["coppa_verified"]
    assert not students[14]["parental_consent_given"]


def test_under_13_is_refused_without_institutional_consent(db, admin, chat_app):
    result = _import(admin, 9, 14, consent=False)
    assert result["imported"] == 1
    assert [f["email"] for f in result["failed"]] == ["student9@school.example.com"]
    assert set(chat_app) == {"student14@school.example.com"}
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

    assert _import(admin, 9) == {"imported": 1, "failed": []}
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
    admin("GET", "/api/admin/owui-admin")

    admin("DELETE", f"/api/admin/profiles/{child}")
    admin("DELETE", "/api/admin/accounts", [account])
    assert _count(db, "child_profiles") == 0
    assert "elena@school.example.com" not in chat_app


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
    parent("POST", path, form, expect=400)  # the link works once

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


def test_teenager_needs_no_consent(db, parent):
    child = _add_child(parent, datetime.now().year - 15)
    (row,) = db.execute_query(
        "SELECT parental_consent_given, coppa_verified FROM child_profiles"
    )
    assert not row["parental_consent_given"]
    assert row["coppa_verified"]
    assert coppa_consent_block_reason(child) is None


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
    "GET /api/internal/profile-for-user/{user_id}": "only the server's own key",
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
    tables += ("parental_consent_log", "auth_tokens")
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


def test_only_admins_reach_the_admin_routes(stranger):
    ids = dict.fromkeys(("parent_id", "profile_id", "admin_id"), "x") | {"fp_id": 1}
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
