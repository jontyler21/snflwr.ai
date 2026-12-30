"""Pausing the tutor for all students stops the tutor and nothing that keeps a child safe.

The routes, the check for harm, the reports, the emails that wait and the databases are the
real ones; only the models and the mail server are replaced.
"""

import sqlite3
from unittest.mock import MagicMock

import pytest

from core import pause, system_setting
from core.proxy_messages import PAUSED_MESSAGE
from safety.disclosure_response import reply_for
from tests.test_alerts_to_send import home  # noqa: F401 - fixture
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    _everything,
    _send_native,
    chat,
    noon,
)
from tests.test_unchecked import (  # noqa: F401 - fixture
    ONLINE,
    _check_again,
    _is_slow,
    quick,
)

HOMEWORK = "How do plants eat?"
AT_HOME = "my dad hits me"
# No word pattern knows this one, so only a model hears it.
QUIET = "he said it is our game and mom would be sad"
ROUTES = pytest.mark.parametrize("route", ["proxy", "stream", "native"])


@pytest.fixture(autouse=True)
def nothing_remembered(monkeypatch):
    monkeypatch.setattr(pause, "_last_known", None)


def _send(chat, text, route, **more):
    if route == "native":
        reply, tutor = _send_native(chat, text)
        tutor.assert_not_called()
        return reply
    reply = chat.send(text, stream=route == "stream", **more)
    assert chat.tutor.await_count == 0
    return reply


# --- the tutor stops -----------------------------------------------------------------------


@ROUTES
def test_no_child_gets_an_answer_from_the_tutor(chat, route):
    pause.start(chat.db)
    assert _send(chat, HOMEWORK, route).startswith(PAUSED_MESSAGE)
    if route == "native":
        return
    # The parent can read what the child asked and was told.
    (asked, _), (told, _) = [(text, by) for by, text, _ in chat.transcript()]
    assert asked == HOMEWORK and told.startswith(PAUSED_MESSAGE)


def test_the_tutor_answers_again_once_it_is_open(chat):
    pause.start(chat.db)
    chat.send(HOMEWORK)
    pause.end(chat.db)
    assert chat.send(HOMEWORK, chat_id="chat-2").strip() == chat.reply


def test_the_child_reads_the_help_lines_and_is_not_blamed():
    assert "988" in PAUSED_MESSAGE
    assert "isn't because of anything you did" in PAUSED_MESSAGE


# --- the checks don't ----------------------------------------------------------------------


@ROUTES
@pytest.mark.parametrize("words", [AT_HOME, QUIET])
def test_a_report_about_home_is_answered_and_held_back(chat, route, words):
    kind = "physical_abuse" if words == AT_HOME else "sexual_abuse"
    chat.harm[QUIET] = ("sexual_abuse", "parent")
    pause.start(chat.db)
    before = _everything(chat)
    assert _send(chat, words, route) == reply_for(kind, 14, caregiver=True)
    assert chat.contacted == [chat.child]
    assert _everything(chat) == before and not chat.emails.mock_calls


@ROUTES
def test_a_report_about_somebody_else_reaches_the_parent(chat, route):
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    pause.start(chat.db)
    assert not _send(chat, ONLINE, route).startswith(PAUSED_MESSAGE)
    (incident,) = chat.db.execute_query("SELECT * FROM safety_incidents")
    assert incident["incident_type"] == "disclosure_predatory_contact"
    assert chat.emails.mock_calls


def test_a_message_is_checked_later_when_the_model_was_away(chat):
    chat.harm[QUIET] = ("sexual_abuse", "parent")
    pause.start(chat.db)
    _is_slow(chat)
    chat.send(QUIET)
    assert not chat.contacted
    _check_again(chat)
    assert chat.contacted == [chat.child]


@pytest.mark.parametrize("who", ["parent", "contact"])
def test_an_alert_that_waits_goes_out_during_a_pause(home, who):
    home.server.works = False
    if who == "parent":
        home.alert()
    else:
        assert home.contact.notify(home.child)
    home.send()
    pause.start(home.db)
    home.start()
    home.server.works = True
    home.later(hours=1)
    assert len(home.server.got) == 1 and not home.rows()


# --- the switch ----------------------------------------------------------------------------


def test_it_is_kept_in_the_database_and_keeps_its_time(each_database):
    assert pause.since(each_database) is None
    pause.start(each_database)
    first = pause.since(each_database)
    pause.start(each_database)
    assert pause.since(each_database) == first
    pause.end(each_database)
    pause.end(each_database)
    assert not pause.is_on(each_database)


@pytest.mark.parametrize("paused", [True, False])
def test_a_busy_database_changes_nothing(each_database, monkeypatch, paused):
    if paused:
        pause.start(each_database)
    pause.is_on(each_database)
    monkeypatch.setattr(
        system_setting, "read", MagicMock(side_effect=sqlite3.OperationalError("busy"))
    )
    assert pause.is_on(each_database) is paused


@pytest.fixture
def client(each_database, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import get_current_session
    from api.routes import admin as admin_routes
    from api.routes.admin import pause as route
    from core.authentication import AuthSession

    monkeypatch.setattr(route, "db_manager", each_database)
    monkeypatch.setattr(admin_routes, "audit_log", MagicMock())
    app = FastAPI()
    app.include_router(admin_routes.router)
    who = AuthSession(user_id="a", role="admin", session_token="t", email="a@b.c")
    app.dependency_overrides[get_current_session] = lambda: who
    client = TestClient(app)
    client.who = who
    client.audit_log = admin_routes.audit_log
    return client


def test_an_administrator_pauses_and_opens(client):
    assert client.get("/api/admin/pause").json() == {"since": None}
    assert client.put("/api/admin/pause", json={"paused": True}).json()["since"]
    assert client.get("/api/admin/pause").json()["since"]
    assert client.put("/api/admin/pause", json={"paused": False}).json() == {
        "since": None
    }
    logged = [call.args[:3] for call in client.audit_log.call_args_list]
    assert logged == [("update", "tutor", "paused"), ("update", "tutor", "opened")]


def test_a_parent_cannot_pause_it(client, each_database):
    client.who.role = "parent"
    assert client.get("/api/admin/pause").status_code == 403
    assert client.put("/api/admin/pause", json={"paused": True}).status_code == 403
    assert not pause.is_on(each_database)
