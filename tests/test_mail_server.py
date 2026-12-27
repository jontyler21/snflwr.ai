"""Every email goes to the mail server in the same way, on port 587 and on port 465."""

import smtplib
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config import starts_encrypted, system_config
from core.email_service import EmailService
from utils.email_alerts import EmailAlertSystem, EmailConfig
from utils.mail_server import signed_in


@pytest.fixture()
def server(monkeypatch):
    """Both kinds of connection, and which one was made."""
    made = SimpleNamespace(plain=MagicMock(), encrypted=MagicMock())
    for connection in (made.plain, made.encrypted):
        connection.return_value.__enter__.return_value = connection.return_value
    monkeypatch.setattr(smtplib, "SMTP", made.plain)
    monkeypatch.setattr(smtplib, "SMTP_SSL", made.encrypted)
    return made


@pytest.mark.parametrize(
    "port, setting, expected",
    [
        (465, None, True),
        (465, "", True),  # Compose passes an empty value on for a missing setting
        (465, "false", False),
        (587, None, False),
        (2465, "true", True),
    ],
)
def test_port_465_needs_no_setting_of_its_own(port, setting, expected):
    assert starts_encrypted(port, setting) is expected


def _settings(**changes):
    return SimpleNamespace(
        **{
            "SMTP_HOST": "mail.example.org",
            "SMTP_PORT": 587,
            "SMTP_USE_TLS": True,
            "SMTP_USE_SSL": False,
            "SMTP_USERNAME": "pat",
            "SMTP_PASSWORD": "secret",
            **changes,
        }
    )


def test_a_password_is_only_sent_after_the_encryption_started(server):
    with signed_in(_settings(), 5) as connection:
        steps = [call[0] for call in connection.mock_calls]
    assert steps.index("starttls") < steps.index("login")
    server.encrypted.assert_not_called()


def test_no_password_is_sent_when_the_encryption_cannot_start(server):
    refused = smtplib.SMTPNotSupportedError("STARTTLS extension not supported")
    server.plain.return_value.starttls.side_effect = refused
    server.plain.return_value.__exit__.return_value = False
    with pytest.raises(smtplib.SMTPNotSupportedError):
        with signed_in(_settings(), 5):
            pytest.fail("connected without encryption")
    server.plain.return_value.login.assert_not_called()


def test_consent_emails_and_alerts_both_work_on_port_465(server, monkeypatch):
    for name, value in vars(_settings(SMTP_PORT=465, SMTP_USE_SSL=True)).items():
        monkeypatch.setattr(system_config, name, value)
        monkeypatch.setattr(EmailConfig, name, value)
    alerts = EmailAlertSystem.__new__(EmailAlertSystem)
    alerts.config = EmailConfig
    consent = EmailService.__new__(EmailService)

    assert consent._send_email("mom@example.org", "Consent", "<p>Hello</p>") == (
        True,
        None,
    )
    assert alerts._send_email("mom@example.org", "Alert", "<p>Hello</p>")
    assert server.encrypted.return_value.sendmail.call_count == 2
    server.encrypted.return_value.starttls.assert_not_called()
    server.plain.assert_not_called()


def test_a_server_that_cannot_be_reached_is_an_answer_and_no_crash(monkeypatch):
    service = EmailService.__new__(EmailService)
    service.enabled = True
    refused = MagicMock(side_effect=ConnectionRefusedError("refused"))
    monkeypatch.setattr(smtplib, "SMTP", refused)
    monkeypatch.setattr(system_config, "SMTP_USE_SSL", False)
    assert service.test_connection() == (False, "refused")
