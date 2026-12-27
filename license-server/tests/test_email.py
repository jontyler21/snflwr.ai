"""The code is sent encrypted, on either port that mail servers offer."""

import smtplib

import pytest

from app import email


class Server:
    """Records what is asked of smtplib."""

    calls: list = []

    def __init__(self, host, port, timeout, context=None):
        self.calls.append((type(self).__name__, host, port, context is not None))
        assert timeout <= 30

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def starttls(self, context):
        assert context.check_hostname
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, message):
        self.calls.append(message)


class SecureServer(Server):
    pass


@pytest.fixture
def server(monkeypatch):
    Server.calls = []
    monkeypatch.setattr(smtplib, "SMTP", Server)
    monkeypatch.setattr(smtplib, "SMTP_SSL", SecureServer)
    for name, value in {"HOST": "mail.x.com", "USER": "u", "PASSWORD": "p",
                        "FROM": "snflwr.ai <codes@x.com>"}.items():
        monkeypatch.setenv(f"LS_SMTP_{name}", value)
    return Server.calls


@pytest.mark.parametrize("port, first, encrypted_later", [
    ("587", ("Server", "mail.x.com", 587, False), True),
    ("465", ("SecureServer", "mail.x.com", 465, True), False),
])
def test_it_is_encrypted_before_the_password(server, monkeypatch, port, first, encrypted_later):
    monkeypatch.setenv("LS_SMTP_PORT", port)
    email.send_code("p@x.com", "123456")
    assert server[0] == first
    assert server[1:-1] == ["starttls"] * encrypted_later + [("login", "u", "p")]
    message = server[-1]
    assert message["To"] == "p@x.com" and "123456" in message.get_content()
    assert message["Date"] and message["Message-ID"].endswith("@x.com>")


def test_the_log_has_no_address_and_no_code(monkeypatch, caplog):
    monkeypatch.delenv("LS_SMTP_HOST", raising=False)
    email.send_code("parent@x.com", "123456")
    assert "p***@x.com" in caplog.text
    assert "parent" not in caplog.text and "123456" not in caplog.text
