"""The adult outside the home who is told when a child reports harm by a caregiver."""

import io
import re
import sqlite3
from queue import Queue
from unittest.mock import MagicMock, patch

import pytest

from config import system_config
from safety import safety_contact as module
from safety.safety_contact import (
    REPEAT_AFTER_S,
    REPEAT_ALONE_AFTER_S,
    SafetyContact,
    tutor_may_open,
    warn_if_nobody_is_told,
)
from utils import shared_state
from utils.email_alerts import EmailAlertSystem, EmailConfig, EmailTemplate
from utils.try_again import WAITS_S


@pytest.fixture
def mail(monkeypatch):
    system = EmailAlertSystem.__new__(EmailAlertSystem)
    system.config = EmailConfig()
    system.config.ENABLE_EMAIL_ALERTS = True
    system.email_queue = Queue()
    monkeypatch.setattr("utils.email_alerts.email_alert_system", system)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", True)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "aunt@example.com")
    monkeypatch.setattr(module, "_child_name", lambda _profile_id: "Maya")
    monkeypatch.setattr(module, "_account_addresses", lambda: iter(["dad@example.com"]))
    # Those who have not confirmed are in tests/test_contact_confirmation.py.
    monkeypatch.setattr(module.contact_confirmation, "waiting", lambda: False)
    return system


def test_the_contact_is_told_once_an_hour_for_each_child(mail, monkeypatch):
    now = [5000.0]
    monkeypatch.setattr(shared_state.process_state, "_now", lambda: now[0])
    contact = SafetyContact()
    assert contact.notify("p1") is True
    assert contact.notify("p1") is False
    # Another worker process, which shares nothing but the store.
    assert SafetyContact().notify("p1") is False
    assert contact.notify("p2") is True
    now[0] += REPEAT_AFTER_S + 1
    assert contact.notify("p1") is True
    assert mail.email_queue.qsize() == 3
    assert mail.email_queue.get()["to_email"] == "aunt@example.com"


def test_a_suicide_risk_is_told_in_the_hour_after_another_report(mail):
    contact = SafetyContact()
    assert contact.notify("p1") is True
    assert contact.notify("p1", suicide_risk=True, parent_alerted=True) is True
    assert contact.notify("p1", suicide_risk=True, parent_alerted=True) is False


@pytest.fixture
def in_school(monkeypatch):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    monkeypatch.setattr(module, "_child_details", lambda _profile_id: "")
    monkeypatch.setattr(module, "alerts_go_to_staff", lambda _db, _profile_id: True)


def _emails(mail):
    bodies = [mail.email_queue.get()["body"] for _ in range(mail.email_queue.qsize())]
    return [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)) for body in bodies]


def test_only_a_schools_contact_hears_of_a_suicide_risk_that_is_not_about_home(
    mail, monkeypatch
):
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: False)
    assert SafetyContact().notify_of_suicide_risk("p1") is False
    assert mail.email_queue.empty()


def test_a_school_is_told_of_a_suicide_risk_once_an_hour(mail, in_school):
    contact = SafetyContact()
    assert contact.notify_of_suicide_risk("p1") is True
    assert contact.notify_of_suicide_risk("p1") is False
    assert contact.notify_of_suicide_risk("p2") is True
    assert contact.notify_of_suicide_risk(None) is False
    assert "Contact a parent or guardian" in _emails(mail)[0]


def test_that_home_may_be_involved_is_news_and_the_other_way_round_is_not(
    mail, in_school
):
    """An email that says to call home must not follow one that says not to."""
    contact = SafetyContact()
    assert contact.notify_of_suicide_risk("p1") is True
    assert contact.notify("p1", suicide_risk=True, parent_alerted=True) is True
    assert contact.notify_of_suicide_risk("p1") is False
    assert contact.notify("p2", suicide_risk=True, parent_alerted=True) is True
    assert contact.notify_of_suicide_risk("p2") is False
    assert ["Don't call the family before" in text for text in _emails(mail)] == [
        False,
        True,
        True,
    ]


def test_a_refused_email_about_home_leaves_room_for_both(mail, in_school, later):
    contact = SafetyContact()
    assert contact.notify("p1", suicide_risk=True, parent_alerted=True) is True
    mail.email_queue.get()["on_failure"]()
    assert contact.notify_of_suicide_risk("p1") is True


def test_a_refused_email_about_a_suicide_risk_is_sent_again(mail, in_school, later):
    assert SafetyContact().notify_of_suicide_risk("p1") is True
    mail.email_queue.get()["on_failure"]()
    later.pop(0)[1]()
    assert "Contact a parent or guardian" in _emails(mail)[0]


def _alone(contact, profile_id="p1", if_not_told=lambda: None, **about):
    about.setdefault("may_be_home", False)
    return contact.alert_instead_of_staff(profile_id, if_not_told=if_not_told, **about)


def test_the_contact_who_hears_alone_is_told_again_after_minutes(
    mail, in_school, monkeypatch
):
    """Nobody else would hear of a second message that says "I took the pills"."""
    now = [5000.0]
    monkeypatch.setattr(shared_state.process_state, "_now", lambda: now[0])
    contact = SafetyContact()
    assert _alone(contact) is True
    assert _alone(contact) is True, "told a moment ago is told"
    assert mail.email_queue.qsize() == 1
    now[0] += REPEAT_ALONE_AFTER_S + 1
    assert _alone(contact) is True
    assert mail.email_queue.qsize() == 2
    for text in _emails(mail):
        assert "You are the only person we have told." in text
        assert "gets an alert" not in text


@pytest.mark.parametrize("problem", ["unset", "no_email", "has_account", "unconfirmed"])
def test_the_staff_must_hear_when_the_email_will_not_arrive(
    mail, in_school, monkeypatch, problem
):
    if problem == "unset":
        monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "")
    elif problem == "no_email":
        monkeypatch.setattr(system_config, "SMTP_ENABLED", False)
    elif problem == "has_account":
        monkeypatch.setattr(
            module, "_account_addresses", lambda: iter(["aunt@example.com"])
        )
    else:
        monkeypatch.setattr(module.contact_confirmation, "waiting", lambda: True)
    contact = SafetyContact()
    assert contact.problem() == problem
    assert _alone(contact) is False
    assert mail.email_queue.empty()


def test_the_staff_must_hear_when_the_email_cannot_be_queued(mail, in_school, later):
    broken = MagicMock(side_effect=OSError("no"))
    with patch.object(mail, "send_safety_contact_alert", broken):
        assert _alone(SafetyContact()) is False
    assert broken.call_count == 2
    # The contact is still tried, and then hears that the administrator knows.
    later.pop(0)[1]()
    (text,) = _emails(mail)
    assert "The school administrator's account gets an alert too." in text


def test_a_refused_email_alerts_the_staff_and_is_sent_again(mail, in_school, later):
    alert = MagicMock(side_effect=RuntimeError("the database is away"))
    assert _alone(SafetyContact(), if_not_told=alert) is True
    alert.assert_not_called()
    mail.email_queue.get()["on_failure"]()
    alert.assert_called_once_with()
    later.pop(0)[1]()
    email = mail.email_queue.get()
    assert "only person" not in email["body"]
    email["on_failure"]()
    alert.assert_called_once_with()


def test_the_contact_hears_alone_that_home_may_be_involved(mail, in_school):
    contact = SafetyContact()
    assert _alone(contact) is True
    assert _alone(contact, may_be_home=True) is True
    first, second = _emails(mail)
    assert "Contact a parent or guardian" in first
    assert "Don't call the family before you have had advice" in second
    assert "You are the only person we have told." in second


def test_the_contact_hears_that_somebody_else_may_be_hurting_the_student(
    mail, in_school
):
    contact = SafetyContact()
    _alone(contact, by_outsider=True)
    contact.notify_of_suicide_risk("p2", by_outsider=True)
    _alone(contact, "p3")
    said = ["somebody who doesn't live with them" in text for text in _emails(mail)]
    assert said == [True, True, False]


def test_another_worry_is_told_once_an_hour_and_only_for_students_of_the_staff(
    mail, in_school, monkeypatch
):
    contact = SafetyContact()
    assert contact.notify_of_worry("p1") is True
    assert contact.notify_of_worry("p1") is False
    assert contact.notify("p1") is True, "harm by somebody is news"
    assert contact.notify_of_worry(None) is False
    text = _emails(mail)[0]
    assert "should talk with them about today" in text
    assert "hurting them" not in text and "suicide" not in text
    monkeypatch.setattr(module, "alerts_go_to_staff", lambda _db, _profile_id: False)
    assert contact.notify_of_worry("p2") is False


def test_the_contact_hears_that_a_parent_was_told_after_all(mail):
    contact = SafetyContact()
    assert contact.notify("p1") is True
    assert contact.notify_that_parent_was_told("p1") is True
    assert contact.notify_that_parent_was_told(None) is False
    first, second = _emails(mail)
    assert "We have not told a parent" in first
    assert "The parent account got a report about one message" in second
    assert "We have not told" not in second and "1-800-422-4453" in second
    assert contact.notify("p1") is False, "the hour of the first email goes on"


def test_an_email_that_was_not_sent_does_not_use_up_the_hour(mail):
    contact = SafetyContact()
    mail.config.ENABLE_EMAIL_ALERTS = False
    assert contact.notify("p1") is False
    mail.config.ENABLE_EMAIL_ALERTS = True
    assert contact.notify("p1") is True


@pytest.mark.parametrize(
    "named, known, same",
    [
        ("aunt@example.com", "dad@example.com", False),
        ("Dad+school@Example.com", "dad@example.com", True),
        ("dad@example.com", "DAD+x@example.com", True),
        ("da.d@gmail.com", "dad@googlemail.com", True),
        ("da.d@example.com", "dad@example.com", False),
        ("dad@example.org", "dad@example.com", False),
    ],
)
def test_nobody_with_an_account_is_told(mail, monkeypatch, named, known, same):
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", named)
    monkeypatch.setattr(module, "_account_addresses", lambda: iter(["", known]))
    logger = MagicMock()
    monkeypatch.setattr(module, "logger", logger)
    contact = SafetyContact()
    assert contact.notify("p1") is not same
    assert mail.email_queue.empty() is same
    assert contact.problem() == ("has_account" if same else None)
    assert logger.mock_calls == []  # a line here would show when a child reported


def test_a_parent_who_signs_up_later_is_not_told(mail, monkeypatch):
    contact = SafetyContact()
    assert contact.problem() is None
    monkeypatch.setattr(
        module, "_account_addresses", lambda: iter(["aunt@example.com"])
    )
    assert contact.notify("p1") is False  # also while the dashboard's answer is old


def test_nobody_is_told_while_the_accounts_cannot_be_read(mail, monkeypatch):
    def broken():
        raise RuntimeError("db")

    monkeypatch.setattr(module, "_account_addresses", broken)
    contact = SafetyContact()
    assert contact.notify("p1") is False
    assert contact.problem() is None


def test_every_account_address_is_known(monkeypatch):
    crypto = MagicMock()
    crypto.decrypt_email.side_effect = lambda value: value[4:]
    rows = [
        {"username": "mom@x.org", "email": None, "encrypted_email": "enc:alerts@x.org"},
        {"username": "admin", "email": "old@x.org", "encrypted_email": None},
    ]
    db = MagicMock()
    db.execute_query.return_value = rows
    monkeypatch.setattr(module, "db_manager", db)
    monkeypatch.setattr(module, "get_email_crypto", lambda: crypto)
    monkeypatch.setattr(system_config, "ADMIN_EMAIL", "owner@x.org")
    monkeypatch.setattr(system_config, "SMTP_USERNAME", "mailbox@x.org")
    for who in ("mom", "alerts", "old", "owner", "mailbox"):
        assert module.belongs_to_an_account(f"{who}@x.org")
    assert not module.belongs_to_an_account("nurse@x.org")


@pytest.mark.parametrize(
    "sender, login, school, theirs",
    [
        ("mom@x.org", "mom@x.org", False, True),
        ("noreply@x.org", "Mom+mail@x.org", False, True),
        ("alerts@x.org", "alerts@x.org", False, False),
        ("mom@x.org", "mom@x.org", True, False),
    ],
)
def test_a_parent_who_reads_the_sending_mailbox_is_noticed(
    monkeypatch, sender, login, school, theirs
):
    db = MagicMock()
    db.execute_query.return_value = [
        {"username": "mom@x.org", "email": None, "encrypted_email": None}
    ]
    monkeypatch.setattr(module, "db_manager", db)
    monkeypatch.setattr(module, "get_email_crypto", MagicMock())
    monkeypatch.setattr(system_config, "SMTP_FROM_EMAIL", sender)
    monkeypatch.setattr(system_config, "SMTP_USERNAME", login)
    monkeypatch.setattr(type(system_config), "is_school", lambda self: school)
    assert module.sent_from_an_account() is theirs


@pytest.mark.parametrize("theirs, code", [(True, 8), (False, 0)])
def test_the_check_says_when_a_parent_reads_the_sending_mailbox(
    mail, monkeypatch, theirs, code
):
    from safety.contact_confirmation import contact_confirmation
    from scripts.check_safety_contact import main

    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "nurse@x.org")
    monkeypatch.setattr(contact_confirmation, "waiting", lambda: False)
    monkeypatch.setattr(module, "sent_from_an_account", lambda: theirs)
    assert main([]) == code


@pytest.mark.parametrize(
    "argv, typed, configured, code",
    [
        (["-"], "nurse@x.org\n", "", 0),
        (["-"], "dad@example.com\n", "", 4),
        (["-"], "\n", "", 5),
        ([], "", "dad+1@example.com", 4),
        ([], "", "nurse@x.org", 0),
        ([], "", "", 5),
    ],
)
def test_the_setup_check(mail, monkeypatch, argv, typed, configured, code):
    from scripts.check_safety_contact import main

    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", configured)
    monkeypatch.setattr("sys.stdin", io.StringIO(typed))
    assert main(argv) == code


@pytest.mark.parametrize("value", ["", "  ", "not an address", "a@b", None])
def test_without_a_usable_address_nobody_is_told(mail, monkeypatch, value):
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", value)
    assert SafetyContact.address() is None
    assert SafetyContact().notify("p1") is False
    assert mail.email_queue.empty()


def test_a_broken_mail_system_never_reaches_the_child(mail, monkeypatch):
    monkeypatch.setattr(
        mail, "send_safety_contact_alert", MagicMock(side_effect=RuntimeError("smtp"))
    )
    assert SafetyContact().notify("p1") is False


def test_nothing_in_the_log_says_that_a_child_told_us(mail, monkeypatch):
    """On a home server the parent can read the logs."""
    logger = MagicMock()
    monkeypatch.setattr(module, "logger", logger)
    SafetyContact().notify("p1")
    monkeypatch.setattr(
        mail, "send_safety_contact_alert", MagicMock(side_effect=RuntimeError("smtp"))
    )
    SafetyContact().notify("p2")
    said = str(logger.mock_calls).lower()
    for word in ("child", "harm", "contact", "p1", "p2", "aunt@example.com"):
        assert word not in said


def test_the_email_says_what_to_do_and_not_what_the_child_wrote():
    subject, body = EmailTemplate.safety_contact("<b>Maya</b>", "2026-12-24 10:00")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "<b>Maya" not in body
    assert "911" in text and "1-800-422-4453" in text
    assert "Don't tell the parents about this message" in text
    assert "does not repeat what they wrote" in text
    assert "may need your help" in subject


@pytest.mark.parametrize(
    "facts, says, never",
    [
        ({}, "We have not told a parent", "suicide"),
        (
            {"parent_alerted": True},
            "The parent account got an alert",
            "not told a parent",
        ),
        (
            {"suicide_risk": True, "parent_alerted": True},
            "The parent account gets an alert that Maya may be hurting themselves or"
            " thinking about suicide",
            "not told a parent",
        ),
    ],
)
def test_the_email_is_true_about_what_the_parent_knows(facts, says, never):
    _subject, body = EmailTemplate.safety_contact("Maya", "2026-12-24 10:00", **facts)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert says in text and never not in text
    assert ("988" in text) is bool(facts.get("suicide_risk"))
    assert "911" in text and "1-800-422-4453" in text


@pytest.mark.parametrize("school", [False, True])
def test_only_a_home_is_told_that_a_parent_reads_the_sending_mailbox(school):
    """At a school its staff run that mailbox."""
    _, body = EmailTemplate.safety_contact(
        "Maya", "2026-12-24 10:00", staff_account=school
    )
    said = " ".join(body.split())
    assert "Please don't answer it" in said
    assert ("a parent may read the mailbox it was sent from" in said) is not school


@pytest.mark.parametrize(
    "facts, says",
    [
        ({}, "We have not told a parent or the school administrator, because"),
        (
            {"parent_alerted": True},
            "The school administrator's account got an alert before this was clear . "
            "We have not told a parent.",
        ),
        (
            {"suicide_risk": True, "parent_alerted": True},
            "it does not say that you were told. We have not told a parent.",
        ),
    ],
)
def test_the_email_is_true_when_the_student_belongs_to_the_administrator(facts, says):
    _subject, body = EmailTemplate.safety_contact(
        "Maya", "2026-12-24 10:00", staff_account=True, **facts
    )
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert says.replace(" .", ".") in text
    assert "parent account" not in text and "parent may know" not in text


@pytest.mark.parametrize(
    "template, facts",
    [
        (EmailTemplate.safety_contact, {}),
        (EmailTemplate.safety_contact, {"suicide_risk": True}),
        (EmailTemplate.safety_contact, {"suicide_risk": True, "staff_account": True}),
        (EmailTemplate.school_suicide_risk, {}),
        (EmailTemplate.school_suicide_risk, {"by_outsider": True}),
    ],
)
def test_no_adult_reads_that_only_some_jobs_have_to_report_abuse(template, facts):
    """Until 1.3.0 it said "If your job makes you a mandated reporter". In Texas and about
    16 other states a neighbor has to report it as well."""
    _subject, body = template("<b>Maya</b>", "2026-12-24 10:00", **facts)
    assert "<b>Maya" not in body
    (rule,) = [
        re.sub(r"\s+", " ", item)
        for item in re.findall(r"(?s)<li>(.*?)</li>", body)
        if "report" in item
    ]
    # A condition, so that it is also right when only suicide is on the table.
    assert rule.startswith("If you suspect that somebody is hurting")
    assert "In some states, such as Texas, every adult must" in rule
    # Calling the hotline is not a report.
    assert "doesn't take reports" in rule
    assert rule.endswith(
        "The number to report to in your state is on childhelphotline.org."
    )
    assert body.count("<li>") == body.count("</li>")
    assert body.count("1-800-422-4453") == 1
    assert "mandated" not in body


@pytest.mark.parametrize(
    "template, facts, at_school",
    [
        (EmailTemplate.school_suicide_risk, {}, True),
        (EmailTemplate.school_suicide_risk, {"told_alone": True}, True),
        (
            EmailTemplate.safety_contact,
            {"suicide_risk": True, "staff_account": True},
            True,
        ),
        (EmailTemplate.safety_contact, {"suicide_risk": True}, False),
        (EmailTemplate.safety_contact, {"staff_account": True}, False),
    ],
)
def test_a_school_hears_that_the_law_may_set_a_time_limit(template, facts, at_school):
    """A counselor who is the only one told has to know that a clock may be running, and
    that the exception for a child who isn't safe at home has rules of its own."""
    _subject, body = template("Maya", "2026-12-25 10:00", **facts)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert ("In Texas it is one school day" in text) is at_school
    assert ("would probably be abused or neglected" in text) is at_school
    assert body.count("<li>") == body.count("</li>")


@pytest.mark.parametrize("staff", [True, False])
def test_the_email_about_a_suicide_risk_at_school(staff):
    subject, body = EmailTemplate.school_suicide_risk(
        "<b>Maya</b>",
        "2026-12-24 10:00",
        child_details="Grade: 8th.",
        staff_account=staff,
    )
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "<b>Maya" not in body and "Grade: 8th." in text
    for needed in ("911", "988", "1-800-422-4453", "adult stays with them"):
        assert needed in text
    # An email from last week may have been about home.
    assert "unless you have a reason to think that home is not safe" in text
    assert ("We have not told a parent" in text) is staff
    assert ("The parent account gets an alert too" in text) is not staff
    assert "does not repeat what they wrote" in text
    assert "suicide" not in subject.lower()


@pytest.mark.parametrize(
    "address, smtp, level",
    [
        ("", True, "warning"),
        ("nonsense", True, "error"),
        ("aunt@example.com", False, "warning"),
        ("aunt@example.com", True, None),
        ("dad@example.com", True, "error"),
    ],
)
def test_startup_says_when_no_adult_would_be_told(monkeypatch, address, smtp, level):
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", address)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", smtp)
    monkeypatch.setattr(module, "_account_addresses", lambda: iter(["dad@example.com"]))
    monkeypatch.setattr(module.contact_confirmation, "waiting", lambda: False)
    with patch.object(module, "logger") as logger:
        warn_if_nobody_is_told()
    assert bool(logger.warning.called) is (level == "warning")
    assert bool(logger.error.called) is (level == "error")


def _run(later):
    """Run what is planned for later, and what that plans. Returns the waits."""
    waits = []
    while later:
        seconds, run = later.pop(0)
        waits.append(seconds)
        run()
    return waits


@pytest.mark.parametrize(
    "faults, tries", [(1, []), (2, [5.0]), (4, [5.0, 60.0, 600.0])]
)
def test_a_failed_database_does_not_lose_the_report(
    mail, monkeypatch, later, faults, tries
):
    broken = [sqlite3.OperationalError("locked")] * faults
    known = MagicMock(side_effect=[*broken, ["dad@example.com"]])
    monkeypatch.setattr(module, "_account_addresses", known)
    contact = SafetyContact()
    contact.notify("p1", suicide_risk=True, parent_alerted=True)
    assert _run(later) == tries
    assert mail.email_queue.qsize() == 1
    assert contact._waiting == set()


def test_a_refused_email_is_sent_again_later(mail, monkeypatch, later):
    monkeypatch.setattr(EmailConfig, "RETRY_DELAY", 0)
    contact = SafetyContact()
    assert contact.notify("p1")
    waits = []
    with patch.object(mail, "_send_email", side_effect=OSError("down")):
        while not mail.email_queue.empty():
            assert not mail._send_email_with_retry(mail.email_queue.get())
            waits += _run(later)
    assert waits == list(WAITS_S)  # and then it ends
    assert contact.notify("p1"), "a new report is sent again"


def test_many_reports_are_tried_again_only_once(mail, monkeypatch, later):
    monkeypatch.setattr(
        module, "_account_addresses", MagicMock(side_effect=sqlite3.Error("gone"))
    )
    contact = SafetyContact()
    for _ in range(5):
        contact.notify("p1")
    contact.notify("p2")
    assert len(later) == 2


@pytest.mark.parametrize("school", [True, False])
def test_only_a_schools_operator_hears_that_nobody_could_be_told(
    mail, monkeypatch, later, school
):
    """At home the operator can be the parent whom the report is about."""
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    monkeypatch.setattr(
        module, "_account_addresses", MagicMock(side_effect=sqlite3.Error("gone"))
    )
    with patch("safety.incident_logger.escalation.tell_operator") as operator:
        SafetyContact().notify("p1")
        assert not operator.called  # it may only be a moment
        assert _run(later) == list(WAITS_S)
    assert operator.call_count == (1 if school else 0)  # once an hour
    assert "p1" not in str(operator.mock_calls) and "Maya" not in str(
        operator.mock_calls
    )


@pytest.mark.parametrize("school", [True, False])
def test_an_account_with_the_contacts_address_is_reported_in_a_school(
    mail, monkeypatch, later, school
):
    """It stops the emails about every child, and at home saying so names the report."""
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: school)
    accounts = ["aunt@example.com"]
    monkeypatch.setattr(module, "_account_addresses", lambda: iter(accounts))
    with patch("safety.incident_logger.escalation.tell_operator") as operator:
        assert not SafetyContact().notify("p1")
        assert len(later) == (1 if school else 0)
        if school:
            later.pop(0)[1]()
            assert "account here" in operator.call_args.kwargs["description"]
            accounts.clear()  # the operator has put it right
            _run(later)
            assert mail.email_queue.qsize() == 1
    assert operator.call_count == (1 if school else 0)


def test_a_school_tells_two_students_with_one_name_apart(monkeypatch):
    rows = [{"grade": "8th"}]
    monkeypatch.setattr(module, "db_manager", MagicMock())
    module.db_manager.execute_query.return_value = rows
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    details = module._child_details("p1")
    assert details == "Grade: 8th. Student profile: p1."
    assert (
        details in EmailTemplate.safety_contact("Maya", "now", child_details=details)[1]
    )
    monkeypatch.setattr(type(system_config), "is_school", lambda _self: False)
    assert module._child_details("p1") == ""


# ---------------------------------------------------------------------------
# A school has to name somebody (decided by the project owner, 2026-12-24)
# ---------------------------------------------------------------------------


@pytest.fixture
def install(monkeypatch):
    def _install(environment, database, address, email=True):
        monkeypatch.setattr(system_config, "SMTP_ENABLED", email)
        monkeypatch.setenv("ENVIRONMENT", environment)
        monkeypatch.delenv("SNFLWR_ENV", raising=False)
        monkeypatch.setattr(system_config, "DB_TYPE", database)
        monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", address)
        monkeypatch.setattr(module.contact_confirmation, "waiting", lambda: False)

    return _install


@pytest.mark.parametrize(
    "environment, database, address, email, opens",
    [
        ("production", "postgresql", "", True, False),
        ("production", "postgresql", "to be decided", True, False),
        ("production", "postgresql", "counselor@school.org", True, True),
        # Somebody is named, and could never be told.
        ("production", "postgresql", "counselor@school.org", False, False),
        # A home is asked, and never made to.
        ("development", "sqlite", "", False, True),
        ("production", "sqlite", "", False, True),
        ("development", "postgresql", "", False, True),
    ],
)
def test_only_a_school_has_to_name_somebody(
    install, environment, database, address, email, opens
):
    install(environment, database, address, email)
    assert tutor_may_open() is opens


def test_a_parent_cannot_close_the_school_by_taking_the_address(install, monkeypatch):
    install("production", "postgresql", "counselor@school.org")
    monkeypatch.setattr(
        module, "_account_addresses", lambda: iter(["counselor@school.org"])
    )
    assert SafetyContact().problem() == "has_account"
    assert tutor_may_open()


@pytest.mark.parametrize(
    "address, email, why",
    [
        ("", True, "not set"),
        ("Ms Lee", True, "not an email"),
        ("counselor@school.org", False, "SMTP_ENABLED=true"),
    ],
)
def test_a_school_is_told_at_startup_what_to_do(install, address, email, why):
    install("production", "postgresql", address, email)
    with patch.object(module, "logger") as logger:
        warn_if_nobody_is_told()
    text = logger.critical.call_args.args[0] % logger.critical.call_args.args[1:]
    assert "STUDENTS CANNOT USE THE TUTOR YET" in text and why in text


@pytest.mark.parametrize(
    "environment, database, issues, warnings",
    [("production", "postgresql", 1, 0), ("development", "sqlite", 0, 1)],
)
def test_the_settings_check_fails_only_for_a_school(
    install, environment, database, issues, warnings
):
    from scripts.validate_env import validate_safety_contact

    for address, email in (("", True), ("counselor@school.org", False)):
        install(environment, database, address, email)
        assert tuple(map(len, validate_safety_contact())) == (issues, warnings)
