"""Unit tests for scripts/staging_verify.py."""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import MagicMock

import httpx

import scripts.staging_verify as sv


def test_check_api_and_security_headers_passes_on_strict_csp():
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/dashboard", "/admin"):
            return httpx.Response(
                200,
                text="<html></html>",
                headers={
                    "Content-Security-Policy": "default-src 'self'; script-src 'self'",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    try:
        results = sv.check_api_and_security_headers(
            "https://staging.example", client=client
        )
    finally:
        client.close()

    assert len(results) == 5
    assert all(r.passed for r in results), results


def test_check_api_and_security_headers_flags_unsafe_csp():
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin":
            return httpx.Response(
                200,
                text="<html></html>",
                headers={
                    "Content-Security-Policy": "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
                },
            )
        return httpx.Response(
            200,
            headers={
                "Content-Security-Policy": "default-src 'self'",
                "X-Content-Type-Options": "nosniff",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    try:
        results = sv.check_api_and_security_headers(
            "https://staging.example", client=client
        )
    finally:
        client.close()

    admin_res = next(r for r in results if r.name == "csp:/admin")
    assert admin_res.passed is False
    assert "Google Fonts" in admin_res.detail
    assert "'unsafe-inline'" in admin_res.detail


def test_check_smtp_delivery_handshake_and_missing_config(monkeypatch):
    monkeypatch.setenv("SMTP_ENABLED", "false")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    res_disabled = sv.check_smtp_delivery()
    assert res_disabled.passed is False

    monkeypatch.setenv("SMTP_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "alerts@example.test")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_USE_TLS", "true")

    fake_smtp = MagicMock()
    fake_smtp.__enter__.return_value = fake_smtp
    monkeypatch.setattr("smtplib.SMTP", lambda *a, **kw: fake_smtp)
    res_ok = sv.check_smtp_delivery()
    assert res_ok.passed is True
    fake_smtp.starttls.assert_called_once()
    fake_smtp.login.assert_called_once_with("alerts@example.test", "secret")
    fake_smtp.noop.assert_called_once()
    fake_smtp.sendmail.assert_not_called()


def test_a_test_email_is_really_sent(monkeypatch):
    monkeypatch.setenv("SMTP_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.delenv("SMTP_USE_SSL", raising=False)
    monkeypatch.delenv("SMTP_FROM_EMAIL", raising=False)
    server = MagicMock()
    server.__enter__.return_value = server
    monkeypatch.setattr("smtplib.SMTP_SSL", lambda *a, **kw: server)
    without_sender = sv.check_smtp_delivery(recipient="ops@example.test")
    assert not without_sender.passed and "SMTP_FROM_EMAIL" in without_sender.detail

    monkeypatch.setenv("SMTP_FROM_EMAIL", "alerts@example.test")
    assert sv.check_smtp_delivery(recipient="ops@example.test").passed
    sender, recipient, message = server.sendmail.call_args.args
    assert (sender, recipient) == ("alerts@example.test", "ops@example.test")
    assert "Subject: snflwr.ai test email" in message
    server.starttls.assert_not_called()  # port 465 is encrypted already

    server.sendmail.side_effect = OSError("gone")
    assert not sv.check_smtp_delivery(recipient="ops@example.test").passed


def test_check_license_server_webhook_validates_hmac_signatures():
    secret = "whsec_staging_test"

    def _handler(request: httpx.Request) -> httpx.Response:
        sig = request.headers.get("X-Signature", "")
        expected = hmac.new(
            secret.encode("utf-8"), request.content, hashlib.sha256
        ).hexdigest()
        if hmac.compare_digest(sig, expected):
            return httpx.Response(200, json={"ignored": True})
        return httpx.Response(401, json={"detail": "invalid signature"})

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    try:
        results = sv.check_license_server_webhook(
            "https://license.example", webhook_secret=secret, client=client
        )
    finally:
        client.close()

    assert len(results) == 2
    assert all(r.passed for r in results), results


def test_check_ollama_concurrent_load_verifies_model_and_concurrency():
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "snflwr.ai-31b:latest"}]},
            )
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={
                    "model": "snflwr.ai-31b",
                    "done": True,
                    "message": {"role": "assistant", "content": "OK"},
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    results = sv.check_ollama_concurrent_load(
        "http://ollama.local:11434",
        model="snflwr.ai-31b",
        concurrency=3,
        client_factory=lambda: httpx.Client(transport=transport),
    )
    assert len(results) == 2
    assert all(r.passed for r in results), results
    load_res = results[1]
    assert load_res.extra is not None
    assert load_res.extra["concurrency"] == 3


def test_main_json_output_and_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(
        sv,
        "check_api_and_security_headers",
        lambda url: [sv.CheckResult("api:/", True, "HTTP 200", 1.2)],
    )
    rc = sv.main(["--api-url", "http://127.0.0.1:8000", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["checks"][0]["name"] == "api:/"


def test_check_smtp_accepts_canonical_smtp_username(monkeypatch):
    monkeypatch.setenv("SMTP_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.setenv("SMTP_USERNAME", "apikey")
    monkeypatch.setenv("SMTP_PASSWORD", "sg-secret")
    monkeypatch.setenv("SMTP_USE_TLS", "true")

    fake_smtp = MagicMock()
    fake_smtp.__enter__.return_value = fake_smtp
    monkeypatch.setattr("smtplib.SMTP", lambda *a, **kw: fake_smtp)
    res = sv.check_smtp_delivery()
    assert res.passed is True
    fake_smtp.login.assert_called_once_with("apikey", "sg-secret")


def test_check_safety_classifier_health():
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200, json={"status": "healthy", "safety_classifier": "available"}
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    try:
        ok = sv.check_safety_classifier_health("https://staging.example", client=client)
    finally:
        client.close()
    assert ok.passed is True
    assert "available" in ok.detail

    def _down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"status": "healthy", "safety_classifier": "unavailable"}
        )

    client2 = httpx.Client(transport=httpx.MockTransport(_down))
    try:
        bad = sv.check_safety_classifier_health("https://staging.example", client=client2)
    finally:
        client2.close()
    assert bad.passed is False


def test_check_coppa_compliance_env(monkeypatch):
    monkeypatch.delenv("PRIVACY_POLICY_URL", raising=False)
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    bad = sv.check_coppa_compliance_env()
    assert bad.passed is False
    assert "PRIVACY_POLICY_URL" in bad.detail
    assert "ADMIN_EMAIL" in bad.detail

    monkeypatch.setenv("PRIVACY_POLICY_URL", "https://snflwr.ai/privacy")
    monkeypatch.setenv("ADMIN_EMAIL", "ops@snflwr.ai")
    ok = sv.check_coppa_compliance_env()
    assert ok.passed is True
