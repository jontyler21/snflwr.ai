"""The adult outside the home who is told when a child reports harm by a caregiver."""

import re
from queue import Queue
from unittest.mock import MagicMock, patch

import pytest

from config import system_config
from safety import safety_contact as module
from safety.safety_contact import REPEAT_AFTER_S, SafetyContact, warn_if_nobody_is_told
from utils.email_alerts import EmailAlertSystem, EmailConfig, EmailTemplate


class Clock:
    now = 5000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def mail(monkeypatch):
    system = EmailAlertSystem.__new__(EmailAlertSystem)
    system.config = EmailConfig()
    system.config.ENABLE_EMAIL_ALERTS = True
    system.email_queue = Queue()
    monkeypatch.setattr("utils.email_alerts.email_alert_system", system)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "aunt@example.com")
    monkeypatch.setattr(module, "_child_name", lambda _profile_id: "Maya")
    return system


def test_the_contact_is_told_once_an_hour_for_each_child(mail, clock):
    contact = SafetyContact(clock)
    assert contact.notify("p1") is True
    assert contact.notify("p1") is False
    assert contact.notify("p2") is True
    clock.now += REPEAT_AFTER_S
    assert contact.notify("p1") is True
    assert mail.email_queue.qsize() == 3
    assert mail.email_queue.get()["to_email"] == "aunt@example.com"


def test_an_email_that_was_not_sent_does_not_use_up_the_hour(mail, clock):
    contact = SafetyContact(clock)
    mail.config.ENABLE_EMAIL_ALERTS = False
    assert contact.notify("p1") is False
    mail.config.ENABLE_EMAIL_ALERTS = True
    assert contact.notify("p1") is True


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
    "address, smtp, level",
    [
        ("", True, "warning"),
        ("nonsense", True, "error"),
        ("aunt@example.com", False, "warning"),
        ("aunt@example.com", True, None),
    ],
)
def test_startup_says_when_no_adult_would_be_told(monkeypatch, address, smtp, level):
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", address)
    monkeypatch.setattr(system_config, "SMTP_ENABLED", smtp)
    with patch.object(module, "logger") as logger:
        warn_if_nobody_is_told()
    assert bool(logger.warning.called) is (level == "warning")
    assert bool(logger.error.called) is (level == "error")
