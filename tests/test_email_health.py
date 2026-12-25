"""A mail server that can't be used is shown, and never because of an alert."""

import asyncio
import datetime
import socketserver
import ssl
import threading
from unittest.mock import MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from utils import email_health, shared_state
from utils.email_alerts import EmailAlertSystem


@pytest.fixture
def store(monkeypatch):
    """One store, as all processes of an install see it."""
    state = shared_state.ProcessState()
    monkeypatch.setattr(shared_state, "widest_store", lambda: state)
    monkeypatch.setattr(email_health, "_SECOND_TRY_AFTER_S", 0)
    return state


def _check_again(store, find_problem):
    """The next check, when the time for it has come."""
    store.delete(email_health._CHECK, namespace="once")
    asyncio.run(email_health.check_once(find_problem))


def test_nothing_is_known_at_first(store):
    assert email_health.problem() is None


def test_the_problem_shows_until_the_server_works_again(store):
    _check_again(store, lambda: "sign_in")
    assert email_health.problem() == "sign_in"
    _check_again(store, lambda: "certificate")
    assert email_health.problem() == "certificate"
    _check_again(store, lambda: None)
    assert email_health.problem() is None


def test_one_process_checks_for_all_of_them(store):
    find_problem = MagicMock(return_value="sign_in")
    for _process in range(3):
        asyncio.run(email_health.check_once(find_problem))
    find_problem.assert_called_once_with()


def test_a_short_break_in_the_connection_is_not_shown(store):
    answers = iter(["connection", None])
    _check_again(store, lambda: next(answers))
    assert email_health.problem() is None

    _check_again(store, lambda: "connection")
    assert email_health.problem() == "connection"


def test_a_failed_check_neither_raises_nor_changes_the_note(store):
    _check_again(store, lambda: "certificate")
    _check_again(store, MagicMock(side_effect=RuntimeError("broken")))
    assert email_health.problem() == "certificate"


def test_a_store_that_fails_does_not_break_the_pages(monkeypatch):
    monkeypatch.setattr(
        shared_state, "widest_store", MagicMock(side_effect=OSError("disk full"))
    )
    assert email_health.problem() is None


def test_without_email_nothing_is_tried(store, monkeypatch):
    from utils import email_alerts

    system = MagicMock()
    system.config.ENABLE_EMAIL_ALERTS = False
    monkeypatch.setattr(email_alerts, "email_alert_system", system)
    asyncio.run(asyncio.wait_for(email_health.keep_checking(), timeout=5))
    system.connection_problem.assert_not_called()


# --- against a real mail server ----------------------------------------------


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """A self-signed certificate for localhost."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    signed = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("mail") / "server.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + signed.public_bytes(serialization.Encoding.PEM)
    )
    return path


class _MailSession(socketserver.StreamRequestHandler):
    def _say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        server = self.server
        self._say("220 localhost ESMTP")
        while line := self.rfile.readline().decode().strip():
            verb = line.split(" ")[0].upper()
            server.heard.append(verb)
            if verb == "EHLO":
                self._say("250-localhost")
                self._say("250-STARTTLS")
                self._say("250 AUTH PLAIN")
            elif verb == "STARTTLS":
                self._say("220 go ahead")
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(server.certificate)
                try:
                    secure = context.wrap_socket(self.request, server_side=True)
                except (ssl.SSLError, OSError):
                    return
                self.rfile = secure.makefile("rb")
                self.wfile = secure.makefile("wb", buffering=0)
            elif verb == "AUTH":
                self._say("235 welcome" if server.lets_in else "535 wrong password")
            elif verb == "QUIT":
                self._say("221 bye")
                return
            elif verb == "DATA":
                self._say("354 go on")
                while self.rfile.readline().strip() != b".":
                    pass
                self._say("250 taken")
            else:
                self._say("250 ok")


@pytest.fixture
def mail_server(certificate):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _MailSession) as server:
        server.certificate = certificate
        server.lets_in = True
        server.heard = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield server
        server.shutdown()
        thread.join(timeout=5)


@pytest.fixture
def alerts(mail_server, monkeypatch):
    system = EmailAlertSystem()
    settings = {
        "SMTP_HOST": "localhost",
        "SMTP_PORT": mail_server.server_address[1],
        "SMTP_USERNAME": "alerts@example.com",
        "SMTP_PASSWORD": "not-a-real-password",
        "SMTP_USE_TLS": True,
        "SMTP_USE_SSL": False,
        "SMTP_TIMEOUT": 5,
        "FROM_EMAIL": "alerts@example.com",
    }
    for name, value in settings.items():
        monkeypatch.setattr(system.config, name, value)
    return system


def test_an_unverified_certificate_gets_no_password_and_no_email(alerts, mail_server):
    assert alerts.connection_problem() == "certificate"
    with pytest.raises(ssl.SSLCertVerificationError):
        alerts._send_email("parent@example.com", "Alert", "Text")
    assert "AUTH" not in mail_server.heard and "DATA" not in mail_server.heard


def test_a_trusted_certificate_works_and_the_check_sends_nothing(
    alerts, mail_server, certificate, monkeypatch
):
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate))
    assert alerts.connection_problem() is None
    assert "AUTH" in mail_server.heard and "MAIL" not in mail_server.heard
    assert alerts._send_email("parent@example.com", "Alert", "Text") is True
    assert "DATA" in mail_server.heard


def test_a_wrong_password_and_a_missing_server_are_told_apart(
    alerts, mail_server, certificate, monkeypatch
):
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate))
    mail_server.lets_in = False
    assert alerts.connection_problem() == "sign_in"
    monkeypatch.setattr(alerts.config, "SMTP_PORT", 1)
    assert alerts.connection_problem() == "connection"


def test_an_alert_that_fails_does_not_cause_the_note(alerts, store, monkeypatch):
    """A report held back from the parent must not show on the parent's page."""
    monkeypatch.setattr(alerts.config, "RETRY_DELAY", 0)
    email = {"to_email": "nurse@example.com", "subject": "S", "body": "B"}
    assert alerts._send_email_with_retry({**email, "unlogged": True}) is False
    assert alerts._send_email_with_retry(email) is False
    assert email_health.problem() is None
