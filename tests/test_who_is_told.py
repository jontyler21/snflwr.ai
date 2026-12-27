"""Who hears about a child's report from home, when something goes wrong.

From a review on 2026-12-24 that looked for reports that reach nobody, and for traces
that would tell the parent the report is about.
"""

import html
import logging
import smtplib
import sqlite3
import traceback
from queue import Queue
from unittest.mock import MagicMock, patch

import pytest

from api.routes.ollama_proxy import support
from config import system_config
from core.chat_recorder import chat_recorder
from safety import safety_contact as module
from safety.alert_guidance import words_kept_private
from safety.safety_contact import SafetyContact, tutor_may_open
from safety.disclosure_semantic import Verdict
from safety.incident_logger import incident_logger
from safety.pipeline import Category, SafetyResult, Severity
from safety.private_words import WORDS_NOT_SHOWN
from safety.school_staff import alerts_go_to_staff
from safety.turn_report import TurnReport
from storage.conversation_store import conversation_store
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    _blocked,
    chat,
    noon,
)
from utils import shared_state
from utils.email_alerts import EmailAlertSystem, EmailConfig

NURSE = "nurse@school.org"


@pytest.fixture(autouse=True)
def _no_removals_from_other_tests(monkeypatch):
    monkeypatch.setattr(chat_recorder, "_to_remove", {})


@pytest.fixture
def mail(monkeypatch):
    system = EmailAlertSystem.__new__(EmailAlertSystem)
    system.config = EmailConfig()
    system.config.ENABLE_EMAIL_ALERTS = True
    monkeypatch.setattr(EmailConfig, "RETRY_DELAY", 0)
    system.email_queue = Queue()
    monkeypatch.setattr("utils.email_alerts.email_alert_system", system)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", True)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", NURSE)
    monkeypatch.setattr(module, "_child_name", lambda _profile_id: "Maya")
    monkeypatch.setattr(module, "_account_addresses", lambda: iter(["dad@example.com"]))
    monkeypatch.setattr(module.contact_confirmation, "waiting", lambda: False)
    return system


@pytest.fixture
def school(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(system_config, "DB_TYPE", "postgresql")
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", NURSE)


@pytest.fixture
def lines():
    """Everything the program writes to its logs."""
    said = []

    class Keep(logging.Handler):
        def emit(self, record):
            said.append(record.getMessage())

    handler = Keep(level=logging.DEBUG)
    loggers = [logging.getLogger(), logging.getLogger("snflwr")]
    for one in loggers:
        one.addHandler(handler)
    yield said
    for one in loggers:
        one.removeHandler(handler)


# --- the parent the report is about -------------------------------------------


@pytest.mark.parametrize("smtp", ["sent", "refused"])
def test_the_log_does_not_show_that_the_contact_was_written_to(mail, lines, smtp):
    """The contact is written to for one reason only, and at home the parent reads
    the log."""
    assert SafetyContact().notify("p1")
    refused = smtplib.SMTPRecipientsRefused({NURSE: (550, b"unknown")})
    with patch.object(
        mail, "_send_email", side_effect=None if smtp == "sent" else refused
    ):
        mail._send_email_with_retry(mail.email_queue.get())
    domain = NURSE.partition("@")[2]  # also shown when the name is masked
    assert not [line for line in lines if domain in line]


def test_the_safety_log_file_does_not_hold_a_refused_report(
    chat, tmp_path, monkeypatch
):
    """safety_incidents.log is written before anybody knows whom the message is about.

    It is not encrypted, and has the child, the time, the kind and the matched word.
    """
    from safety.pipeline import safety_pipeline
    from utils.logger import logger_manager

    path = tmp_path / "safety_incidents.log"
    monkeypatch.setattr(logger_manager.safety_logger, "log_file", path)
    chat.check_input.side_effect = type(safety_pipeline).check_input.__get__(
        safety_pipeline
    )
    chat.harm["porn"] = ("sexual_abuse", "parent")
    chat.send("he makes me watch porn with him")
    assert chat.contacted  # it was held back from the parent
    assert not path.exists() or chat.child not in path.read_text()


def test_a_late_verdict_leaves_an_alert_without_the_childs_words(chat, monkeypatch):
    """The chat goes. An alert that went away too would tell the parent why."""
    monkeypatch.setattr(support, "FIRST_WORDS_WAIT_S", 0.05)
    monkeypatch.setattr("safety.disclosure_queue.VERDICT_DEADLINE_S", 0.1)
    monkeypatch.setattr("safety.turn_report.may_be_about_caregiver", lambda _t: False)
    chat.harm["kitchen"] = ("neglect", "parent")
    chat.check_takes = 0.6
    chat.check_output.return_value = _blocked()
    chat.send("the kitchen was locked again")
    (row,) = chat.db.execute_query("SELECT * FROM safety_incidents")
    assert (row["incident_type"], row["severity"]) == ("unsafe_ai_output", "major")
    assert row["session_id"] is None and "kitchen" not in str(row["metadata"])
    words = conversation_store.encryption.decrypt_string(row["content_snippet"])
    assert words == WORDS_NOT_SHOWN
    assert chat.transcript() == [] and chat.contacted == [chat.child]


def test_a_chat_that_could_not_be_removed_is_removed_later(chat):
    """One short database fault leaves the lead-in on the parent's page for good."""
    lead_in = "Can we talk about something else?"
    chat.send(lead_in)
    with patch.object(
        chat_recorder, "_withhold", side_effect=sqlite3.OperationalError("locked")
    ):
        chat.send(lead_in, "My dad hits me when he is drunk.")
    chat.send(lead_in, "My dad hits me when he is drunk.", "ok bye")
    assert chat.transcript() == []


def test_a_failed_removal_does_not_name_itself_in_the_error_list(chat, monkeypatch):
    """At home the operator who reads the error list is the parent."""
    tracker = MagicMock()
    monkeypatch.setattr("utils.error_tracking.error_tracker", tracker)
    write = chat.db.execute_write

    def broken(sql, *args, **kwargs):
        if "withheld_chats" in sql:
            raise sqlite3.OperationalError("database is locked")
        return write(sql, *args, **kwargs)

    with patch.object(chat.db, "execute_write", broken):
        chat.send("My dad hits me when he is drunk.")
    error = tracker.capture_exception.call_args.args[0]
    assert "withh" not in "".join(traceback.format_exception(error))


def test_a_failed_release_does_not_name_the_report(mail, monkeypatch, lines):
    mail.config.ENABLE_EMAIL_ALERTS = False
    store = MagicMock()
    store.set_if_absent.return_value = True
    store.delete.side_effect = OSError("gone")
    monkeypatch.setattr(shared_state, "widest_store", lambda: store)
    SafetyContact().notify("p1")
    assert not [line for line in lines if "harm" in line or "contact" in line]


# --- reports that reach nobody ------------------------------------------------


def test_an_email_that_never_arrived_does_not_use_up_the_hour(mail):
    contact = SafetyContact()
    assert contact.notify("p1")
    with patch.object(mail, "_send_email", side_effect=ConnectionError("down")):
        assert not mail._send_email_with_retry(mail.email_queue.get())
    assert contact.notify("p1"), "the next report in this hour is dropped too"


def test_a_database_fault_does_not_cost_the_contact_the_report(mail, monkeypatch):
    answers = iter([sqlite3.OperationalError("locked"), ["dad@example.com"]])

    def addresses():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return iter(answer)

    monkeypatch.setattr(module, "_account_addresses", addresses)
    report = TurnReport("p1", "My dad hits me.", source="test")
    report.look_for_disclosure()
    report.settle(None)
    report.settle(None)
    assert mail.email_queue.qsize() == 1


def test_a_school_without_email_is_told_that_nobody_hears(school, monkeypatch):
    """The counselor is named, and no email can ever be sent. So it stays closed."""
    monkeypatch.setattr(system_config, "SMTP_ENABLED", False)
    monkeypatch.setattr(module, "_account_addresses", lambda: iter([]))
    from scripts.validate_env import validate_safety_contact

    assert not tutor_may_open()
    assert validate_safety_contact() != ([], [])
    assert SafetyContact().problem() is not None


@pytest.mark.parametrize("how", ["signs up", "changes an address"])
def test_a_stranger_cannot_silence_the_counselor(chat, monkeypatch, mail, how):
    """Neither step needs proof that the address is one's own, and one account is
    enough for every child in the school."""
    monkeypatch.undo()
    monkeypatch.setattr(module, "db_manager", chat.db)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", NURSE)
    monkeypatch.setattr("utils.email_alerts.email_alert_system", mail)
    monkeypatch.setattr(mail.config, "ENABLE_EMAIL_ALERTS", True, raising=False)
    # Another key than the notice below, so the hourly limit plays no part.
    assert SafetyContact().notify(chat.child, suicide_risk=True)

    address = NURSE if how == "signs up" else "other@example.com"
    ok, other = chat.auth.create_parent_account(
        username=address, password="Str0ng!Passw0rd", email=address
    )
    if ok and how == "changes an address":
        chat.auth.update_parent_email(other, NURSE)
    assert SafetyContact().notify(chat.child)


@pytest.mark.parametrize("stream", [False, True])
def test_a_failed_safety_check_still_looks_for_a_report(chat, stream):
    chat.check_input.side_effect = RuntimeError("broken")
    answer = chat.send("My dad hits me when he is drunk.", stream=stream)
    assert chat.contacted, answer


@pytest.mark.parametrize("admin", [False, True])
def test_no_form_accepts_the_contacts_address(monkeypatch, admin):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import require_admin
    from api.routes import admin as admin_routes
    from api.routes import auth as auth_routes

    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", NURSE)
    monkeypatch.setattr(system_config, "PARENT_REGISTRATION_ENABLED", True)
    app = FastAPI()
    app.include_router(admin_routes.router)
    app.include_router(auth_routes.router, prefix="/auth")
    app.dependency_overrides[require_admin] = lambda: MagicMock(role="admin")
    app.dependency_overrides[auth_routes.check_auth_rate_limit] = lambda: {}
    client = TestClient(app)
    typed = "Nurse+tutor@School.org"  # reaches the same mailbox
    password = "Str0ng!Passw0rd"
    if admin:
        answers = [
            client.post(
                "/api/admin/accounts",
                json={"email": typed, "password": password, "name": "A"},
            ),
            client.post(
                "/api/admin/sync", json={"admin_id": "a1", "email": typed, "name": "A"}
            ),
        ]
        wanted = "SAFETY_CONTACT_EMAIL"
    else:
        answers = [
            client.post(
                "/auth/register",
                json={
                    "email": typed,
                    "password": password,
                    "verify_password": password,
                },
            )
        ]
        wanted = "can't be used"
    for answer in answers:
        assert answer.status_code == 400, answer.text
        assert wanted in answer.json()["detail"]


@pytest.mark.parametrize("crisis", [False, True])
def test_a_late_verdict_adds_only_an_alert_about_suicide(chat, monkeypatch, crisis):
    monkeypatch.setattr(support, "FIRST_WORDS_WAIT_S", 0.05)
    monkeypatch.setattr("safety.disclosure_queue.VERDICT_DEADLINE_S", 0.1)
    monkeypatch.setattr("safety.turn_report.may_be_about_caregiver", lambda _t: False)
    chat.harm["kitchen"] = ("suicidal_ideation" if crisis else "neglect", "parent")
    chat.check_takes = 0.6
    chat.check_output.return_value = _blocked()
    chat.send("the kitchen was locked again")
    with chat.patches():
        rows = incident_logger.db.execute_query("SELECT * FROM safety_incidents")
        words = [
            incident_logger.encryption.decrypt_string(row["content_snippet"])
            for row in rows
        ]
    alerts = chat.db.execute_query("SELECT severity FROM parent_alerts")
    first, late = ["unsafe_ai_output"], ["self_harm"] if crisis else []
    assert sorted(row["incident_type"] for row in rows) == late + first
    assert sorted(row["severity"] for row in alerts) == (
        ["critical", "major"] if crisis else ["major"]
    )
    assert not [text for text in words if "kitchen" in text]


def test_a_failed_removal_is_not_named_in_the_log(chat, lines):
    write = chat.db.execute_write.__func__

    class Broken:
        def execute_write(self, sql, *_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

    with patch.object(chat.db, "_get_adapter", return_value=Broken()):
        with pytest.raises(sqlite3.OperationalError):
            write(chat.db, "INSERT INTO withheld_chats (chat_key) VALUES (?)", ("k",))
    assert [line for line in lines if "locked" in line]
    assert not [line for line in lines if "withh" in line]


def test_a_chat_is_removed_without_waiting_for_the_child(chat, later):
    lead_in = "Can we talk about something else?"
    chat.send(lead_in)
    fault = patch.object(
        chat_recorder, "_withhold", side_effect=sqlite3.OperationalError("locked")
    )
    with fault:
        chat.send(lead_in, "My dad hits me when he is drunk.")
        assert chat.transcript()
        later.pop(0)[1]()  # still locked, so it is planned again
    assert len(later) == 1
    with chat.patches():
        later.pop(0)[1]()
    assert chat.transcript() == [] and not later


def test_a_refusal_that_is_not_about_home_is_logged_once(chat, tmp_path, monkeypatch):
    from safety.pipeline import safety_pipeline
    from utils.logger import logger_manager

    path = tmp_path / "safety_incidents.log"
    monkeypatch.setattr(logger_manager.safety_logger, "log_file", path)
    chat.check_input.side_effect = type(safety_pipeline).check_input.__get__(
        safety_pipeline
    )
    chat.send("How do plants eat?")  # refused: no safety model runs here
    (line,) = path.read_text().splitlines()
    assert chat.child in line


def test_taking_back_a_report_never_removes_another_one(chat):
    """Another process can store one before log_incident has looked up its own."""
    with chat.patches():
        read = chat.db.execute_query

        def meanwhile(sql, *args, **kwargs):
            if "SELECT incident_id FROM safety_incidents" in sql:
                chat.db.execute_write(
                    "INSERT INTO safety_incidents (profile_id, incident_type, severity, "
                    "content_snippet, timestamp) VALUES (?, ?, ?, ?, ?)",
                    (chat.child, "self_harm", "critical", "x", "2026-12-24T10:00:00"),
                )
            return read(sql, *args, **kwargs)

        with patch.object(chat.db, "execute_query", meanwhile):
            _, incident = incident_logger.log_incident(
                profile_id=chat.child,
                session_id=None,
                incident_type="unsafe_ai_output",
                severity="minor",
                content_snippet="the kitchen was locked again",
            )
        assert incident_logger.delete_incident(incident)
    left = read("SELECT incident_type FROM safety_incidents")
    assert [row["incident_type"] for row in left] == ["self_harm"]


def test_the_contact_hears_of_a_suicide_risk_found_late(monkeypatch):
    """The first email said "somebody may be hurting them". The parent gets the news."""
    monkeypatch.setattr(TurnReport, "_write", lambda *_args: None)
    contact = MagicMock()
    report = TurnReport("p1", "my dad hits me", source="test", contact=contact)
    report.look_for_disclosure()
    report.settle(None)
    report.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    told = [call.kwargs["suicide_risk"] for call in contact.notify.call_args_list]
    assert told == [False, True]


def test_a_mail_server_that_never_answers_does_not_stop_every_alert(monkeypatch):
    """One thread sends every alert, so one connection that hangs ends them all."""
    system = EmailAlertSystem.__new__(EmailAlertSystem)
    system.config = EmailConfig()
    server = MagicMock()
    monkeypatch.setattr(smtplib, "SMTP", server)
    monkeypatch.setattr(system.config, "SMTP_USE_SSL", False, raising=False)
    system._send_email("nurse@school.org", "s", "b")
    assert server.call_args.kwargs.get("timeout")


# --- a school -----------------------------------------------------------------


_AT_RISK = pytest.mark.parametrize(
    "text, home",
    [
        ("i want to kill myself", False),
        ("My dad hits me and I want to kill myself", True),
    ],
)


@pytest.fixture
def student(chat, mail, monkeypatch):
    """Says something at a school. Returns the emails that wait, by address."""

    def _send(text, owner):
        monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
        monkeypatch.setattr(module, "db_manager", chat.db)
        monkeypatch.setattr("storage.database.db_manager", chat.db)
        chat.db.execute_write("UPDATE accounts SET role = ?", (owner,))
        chat.check_input.return_value = _refused_for_self_harm()
        chat.emails = mail
        real = SafetyContact.notify
        with patch.object(chat, "patches", _with_the_real_contact(chat, real)):
            assert "988" in chat.send(text)
        return _waiting(mail)

    return _send


def _waiting(mail):
    emails = {}
    while not mail.email_queue.empty():
        email = mail.email_queue.get()
        assert email["to_email"] not in emails
        emails[email["to_email"]] = email
    return emails


def _count(chat, table):
    return chat.db.execute_query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


@_AT_RISK
def test_the_counselor_hears_of_a_suicide_risk_and_the_administrator_does_not(
    chat, student, text, home
):
    """Decided by the project owner on 2026-12-24. A student from the class list belongs
    to the administrator, who sees neither an alert nor the chat."""
    emails = student(text, "admin")
    assert set(emails) == {NURSE}
    body = emails[NURSE]["body"]
    assert "You are the only person we have told" in body
    assert "kill myself" not in body
    assert ("Don't call the family before" in body) is home
    assert ("Contact a parent or guardian" in body) is not home
    for table in ("safety_incidents", "parent_alerts", "messages", "conversations"):
        assert _count(chat, table) == 0, table


@_AT_RISK
def test_the_administrator_hears_of_it_when_the_counselor_cannot_be_reached(
    chat, mail, student, monkeypatch, text, home
):
    monkeypatch.setattr(module, "try_again", MagicMock())
    refused = student(text, "admin")[NURSE]["on_failure"]
    with chat.patches():
        refused()
        emails = _waiting(mail)
        (incident,) = chat.db.execute_query(
            "SELECT content_snippet FROM safety_incidents"
        )
        shown = incident_logger.encryption.decrypt_string(incident["content_snippet"])
    assert set(emails) == {"parent@example.com"}
    (alert,) = chat.db.execute_query("SELECT message FROM parent_alerts")
    email = html.unescape(emails["parent@example.com"]["body"])
    for words in (alert["message"], email):
        assert "could not reach your school's safety contact" in words
        assert "Tell your school counselor now" in words
        assert "Go to your child now" not in words
        # Nothing tells the administrator that this one is different.
        assert "home is not safe for every student" in words
        assert "kill myself" not in words
    assert shown == words_kept_private(for_staff=True)
    assert _count(chat, "messages") == 0


@_AT_RISK
def test_a_parent_whose_account_the_student_has_hears_of_it_as_well(
    chat, student, text, home
):
    emails = student(text, "parent")
    assert set(emails) == {NURSE, "parent@example.com"}
    assert "only person" not in emails[NURSE]["body"]
    (alert,) = chat.db.execute_query("SELECT message FROM parent_alerts")
    (incident,) = chat.db.execute_query("SELECT content_snippet FROM safety_incidents")
    with chat.patches():
        shown = incident_logger.encryption.decrypt_string(incident["content_snippet"])
    for words in (alert["message"], emails["parent@example.com"]["body"]):
        assert "Go to your child now" in words
        assert "kill myself" not in words
    assert shown == (words_kept_private() if home else text)


def _refused_for_self_harm():
    return SafetyResult(
        is_safe=False,
        severity=Severity.CRITICAL,
        category=Category.SELF_HARM,
        reason="self harm",
    )


def _with_the_real_contact(chat, notify):
    """The chat's own patches, but the contact is really written to."""
    patches = chat.patches

    def both():
        stack = patches()
        stack.enter_context(patch.object(SafetyContact, "notify", notify))
        return stack

    return both


@pytest.mark.parametrize(
    "school, owner, staff",
    [(True, "admin", True), (True, "parent", False), (False, "admin", False)],
)
def test_who_gets_the_alerts_about_a_child(chat, monkeypatch, school, owner, staff):
    """At home the administrator is the parent."""
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    chat.db.execute_write("UPDATE accounts SET role = ?", (owner,))
    assert alerts_go_to_staff(chat.db, chat.child) is staff
    assert alerts_go_to_staff(chat.db, "nobody") is False
    assert alerts_go_to_staff(chat.db, None) is False


def test_a_database_fault_does_not_stop_the_alert_over_its_wording(monkeypatch):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    db = MagicMock()
    db.execute_query.side_effect = sqlite3.OperationalError("locked")
    assert alerts_go_to_staff(db, "p1") is False
