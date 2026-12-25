"""The adult named in SAFETY_CONTACT_EMAIL proves that the address is right."""

import io
import json
import re
import sqlite3
from queue import Queue
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from config import system_config
from core.mailed_code import new_code, same_code
from safety import contact_confirmation as module
from safety import safety_contact as contact_module
from safety.contact_confirmation import ContactConfirmation
from safety.safety_contact import SafetyContact, tutor_may_open
from utils.email_alerts import EmailAlertSystem, EmailConfig, EmailTemplate
from utils.try_again import WAITS_S

NURSE = "nurse@school.org"


@pytest.fixture
def mail(monkeypatch):
    system = EmailAlertSystem.__new__(EmailAlertSystem)
    system.config = EmailConfig()
    system.config.ENABLE_EMAIL_ALERTS = True
    monkeypatch.setattr(EmailConfig, "RETRY_DELAY", 0)
    system.email_queue = Queue()
    monkeypatch.setattr("utils.email_alerts.email_alert_system", system)
    return system


@pytest.fixture
def named(each_database, monkeypatch, mail):
    """An installation that names NURSE. Returns what a new process knows."""
    monkeypatch.setattr(module, "db_manager", each_database)
    monkeypatch.setattr(contact_module, "db_manager", each_database)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", True)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", NURSE)

    def process():
        fresh = ContactConfirmation()
        monkeypatch.setattr(module, "contact_confirmation", fresh)
        monkeypatch.setattr(contact_module, "contact_confirmation", fresh)
        monkeypatch.setattr(contact_module, "safety_contact", SafetyContact())
        return fresh

    process.db = each_database
    return process


def _deliver(mail, error=None):
    """Send what is queued. Returns the codes that were in it."""
    codes = []
    with patch.object(mail, "_send_email", side_effect=error):
        while not mail.email_queue.empty():
            email = mail.email_queue.get()
            assert email["to_email"] == NURSE
            codes += re.findall(r"\b[A-Z2-9]{4}-[A-Z2-9]{4}\b", email["body"])
            mail._send_email_with_retry(email)
    return codes


def test_the_adult_is_asked_once_and_confirms_with_the_code(named, mail):
    first = named()
    first.ask()
    named().ask()  # another worker
    [code] = _deliver(mail)
    named().ask()  # the next start
    assert mail.email_queue.empty()

    confirmation = named()
    assert confirmation.waiting()
    assert contact_module.safety_contact.problem() == "unconfirmed"
    assert not confirmation.confirm("ABCD-2345")
    assert confirmation.waiting()
    assert confirmation.confirm(f" {code.lower().replace('-', ' ')}\n")
    assert not confirmation.waiting()
    assert not named().waiting()
    assert contact_module.safety_contact.problem() is None
    named().ask()
    assert mail.email_queue.empty()


def test_the_code_is_not_readable_in_the_database(named, mail):
    named().ask()
    [code] = _deliver(mail)
    [row] = named.db.execute_query(
        "SELECT * FROM system_settings WHERE setting_key = ?", (module._SETTING,)
    )
    assert code not in str(dict(row)) and NURSE not in str(dict(row))


def test_naming_somebody_else_starts_again(named, mail, monkeypatch):
    confirmation = named()
    confirmation.ask()
    [code] = _deliver(mail)
    assert confirmation.confirm(code)

    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "Nurse+x@School.org")
    assert not confirmation.waiting()  # the same mailbox
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "doctor@clinic.org")
    assert confirmation.waiting()
    assert not confirmation.confirm(code)
    confirmation.ask()
    assert mail.email_queue.get()["to_email"] == "doctor@clinic.org"


def test_a_refused_email_is_sent_again_later_with_the_same_code(named, mail, later):
    confirmation = named()
    confirmation.ask()
    codes = _deliver(mail, OSError("down"))
    assert confirmation.sent_at() is None
    waits = []
    while later:
        seconds, run = later.pop(0)
        waits.append(seconds)
        run()
        codes += _deliver(mail, OSError("down"))
    assert waits == list(WAITS_S)
    assert len(codes) == len(WAITS_S) + 1 and len(set(codes)) == 1

    named().ask()  # the next start tries again
    assert _deliver(mail) == codes[:1]
    assert named().sent_at()


def test_a_worker_that_was_stopped_before_sending_is_replaced(named, mail, later):
    named().ask()
    mail.email_queue.get()  # lost with its process
    named().ask()
    assert mail.email_queue.empty() and len(later) == 1
    module.once.release(f"contact-confirmation:ask:{module._mailbox(NURSE)}")
    later.pop()[1]()
    assert mail.email_queue.qsize() == 1


def test_sending_again_keeps_the_code_and_waits_a_minute(named, mail):
    confirmation = named()
    confirmation.ask()
    [code] = _deliver(mail)
    assert confirmation.send_again()
    assert not confirmation.send_again()
    assert _deliver(mail) == [code]


def test_two_workers_never_send_different_codes(named, mail):
    """The second one read "no code yet" just before the first one saved its own."""
    first, second = named(), named()
    stored = second._stored
    answers = [None]
    with patch.object(
        second, "_stored", lambda: answers.pop() if answers else stored()
    ):
        assert first.send_again()
        module.once.release(f"contact-confirmation:again:{module._mailbox(NURSE)}")
        assert second.send_again()
    codes = _deliver(mail)
    assert len(codes) == 2 and len(set(codes)) == 1


def test_a_changed_encryption_key_makes_a_new_code_and_keeps_a_confirmation(
    named, mail, monkeypatch
):
    confirmation = named()
    confirmation.ask()
    [old] = _deliver(mail)
    real = module.encryption_manager
    changed = MagicMock(wraps=real)
    opened = []
    changed.encrypt_string.side_effect = lambda text: "new:" + text
    changed.decrypt_string.side_effect = lambda text: (
        text[4:] if text.startswith("new:") else opened.append(text)
    )
    monkeypatch.setattr(module, "encryption_manager", changed)
    confirmation = named()
    confirmation.ask()
    [new] = _deliver(mail)
    assert opened and new != old and confirmation.confirm(new)
    monkeypatch.setattr(module, "encryption_manager", real)
    assert not named().waiting()


def test_a_database_fault_neither_closes_the_tutor_nor_stops_the_start(
    named, mail, monkeypatch, later
):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    broken = MagicMock()
    broken.execute_query.side_effect = sqlite3.OperationalError("locked")
    confirmation = named()
    monkeypatch.setattr(module, "db_manager", broken)
    assert not confirmation.waiting()
    assert tutor_may_open()
    confirmation.ask()
    assert mail.email_queue.empty() and len(later) == 1
    monkeypatch.setattr(module, "db_manager", named.db)
    later.pop()[1]()
    assert mail.email_queue.qsize() == 1


# --- what depends on it ---------------------------------------------------------


@pytest.mark.parametrize("school", [True, False])
def test_only_a_schools_tutor_waits_for_the_code(named, mail, monkeypatch, school):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    confirmation = named()
    assert tutor_may_open() is not school
    confirmation.ask()
    [code] = _deliver(mail)
    confirmation.confirm(code)
    assert tutor_may_open()


def test_other_workers_soon_see_that_the_code_was_typed(named, mail, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    here, elsewhere = named(), named()
    here.ask()
    [code] = _deliver(mail)
    assert elsewhere.waiting()
    here.confirm(code)
    now[0] += module._LOOK_AGAIN_S + 1
    assert not elsewhere.waiting()


def test_a_report_is_still_sent_while_nobody_has_confirmed(named, mail):
    named()
    assert contact_module.safety_contact.notify("p1")
    assert mail.email_queue.get()["to_email"] == NURSE


@pytest.mark.parametrize("address, email", [("", True), (NURSE, False)])
def test_nobody_is_asked_without_an_address_or_email(
    named, mail, monkeypatch, address, email
):
    named()
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", address)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", email)
    contact_module.ask_to_confirm()
    assert mail.email_queue.empty()


def test_somebody_with_an_account_is_not_asked(named, mail, monkeypatch):
    named()
    monkeypatch.setattr(contact_module, "_account_addresses", lambda: iter([NURSE]))
    contact_module.ask_to_confirm()
    assert mail.email_queue.empty()
    monkeypatch.setattr(contact_module, "_account_addresses", lambda: iter([]))
    named()
    contact_module.ask_to_confirm()
    assert mail.email_queue.qsize() == 1


@pytest.mark.parametrize("school, level", [(True, "critical"), (False, "warning")])
def test_startup_says_that_the_address_is_not_confirmed(
    named, monkeypatch, school, level
):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    named()
    with patch.object(contact_module, "logger") as logger:
        contact_module.warn_if_nobody_is_told()
    [call] = logger.mock_calls
    said = call.args[0] % call.args[1:]
    assert call[0] == level and "admin page" in said
    assert ("STUDENTS CANNOT USE THE TUTOR YET" in said) is school


@pytest.mark.parametrize("school", [True, False])
def test_the_settings_check_warns_and_does_not_fail(named, monkeypatch, school):
    """The code can only be typed after the start that this check comes before."""
    from scripts import validate_env

    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    named()
    issues, [warning] = validate_env.validate_safety_contact()
    assert issues == [] and "has not confirmed" in warning
    assert ("students cannot use the tutor" in warning) is school


def test_the_script_for_the_server(named, mail, monkeypatch):
    from scripts.check_safety_contact import main

    def typed(text, *argv):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        return main(list(argv))

    named().ask()
    [code] = _deliver(mail)
    assert typed("") == 6
    assert typed("doctor@clinic.org\n", "-") == 0
    assert typed("nonsense\n", "--confirm") == 7
    assert typed(code + "\n", "--confirm") == 0
    assert typed("") == 0
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "")
    assert typed(code + "\n", "--confirm") == 5


# --- the email and the code -----------------------------------------------------


def test_the_email_says_nothing_about_a_child_here():
    subject, body = EmailTemplate.contact_confirmation("ABCD-2345")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "ABCD-2345" in text and "ABCD-2345" not in subject
    assert "does not mean that a child reported something" in text


def test_a_code_can_be_read_out_and_typed_carelessly():
    code = new_code()
    assert re.fullmatch(r"[2-9A-HJKMNP-TV-Z]{4}-[2-9A-HJKMNP-TV-Z]{4}", code)
    assert same_code(code.lower().replace("-", " "), code)
    assert not same_code("", code) and not same_code("", "")
    assert len({new_code() for _ in range(50)}) == 50


# --- the admin page -------------------------------------------------------------


@pytest.fixture
def admin(named, monkeypatch):
    from api.middleware.auth import require_admin
    from api.routes import admin as package
    from api.routes.admin import safety_contact as routes
    from fastapi import FastAPI

    confirmation = named()
    monkeypatch.setattr(routes, "contact_confirmation", confirmation)
    monkeypatch.setattr(routes, "safety_contact", contact_module.safety_contact)
    monkeypatch.setattr(package, "audit_log", MagicMock())
    app = FastAPI()
    app.include_router(package.router)
    app.dependency_overrides[require_admin] = lambda: MagicMock(user_id="admin")
    confirmation.ask()
    return TestClient(app)


def test_an_administrator_sees_the_state_and_types_the_code(admin, mail):
    path = "/api/admin/safety-contact"
    [code] = _deliver(mail)
    state = admin.get(path).json()
    assert state["problem"] == "unconfirmed" and state["address"] == NURSE
    assert state["sent_at"] and state["tutor_open"] is True

    wrong = admin.post(f"{path}/confirm", json={"code": "ABCD-2345"})
    assert wrong.status_code == 400 and "not the code" in wrong.json()["detail"]
    assert admin.post(f"{path}/send-again").status_code == 200
    assert admin.post(f"{path}/send-again").status_code == 429
    assert code not in json.dumps(admin.get(path).json())

    right = admin.post(f"{path}/confirm", json={"code": code})
    assert right.status_code == 200 and right.json()["problem"] is None
    assert admin.post(f"{path}/send-again").status_code == 409


def test_an_administrator_sees_that_no_email_goes_out(admin, monkeypatch):
    from api.routes.admin import safety_contact as routes

    path = "/api/admin/safety-contact"
    monkeypatch.setattr(routes.email_health, "problem", lambda: "sign_in")
    monkeypatch.setattr(routes.system_config, "SMTP_ENABLED", True)
    assert admin.get(path).json()["email_problem"] == "sign_in"
    monkeypatch.setattr(routes.system_config, "SMTP_ENABLED", False)
    assert admin.get(path).json()["email_problem"] is None


def test_a_database_fault_is_a_503_for_the_administrator(admin, monkeypatch):
    broken = MagicMock()
    broken.execute_query.side_effect = sqlite3.OperationalError("locked")
    monkeypatch.setattr(module, "db_manager", broken)
    path = "/api/admin/safety-contact"
    assert admin.get(path).status_code == 503
    assert admin.post(f"{path}/confirm", json={"code": "ABCD-2345"}).status_code == 503


def test_only_an_administrator_may_confirm():
    from api.server import app

    client = TestClient(app)
    path = "/api/admin/safety-contact"
    assert client.get(path).status_code in (401, 403)
    for action in ("confirm", "send-again"):
        reply = client.post(f"{path}/{action}", json={"code": "ABCD-2345"})
        assert reply.status_code in (401, 403)
