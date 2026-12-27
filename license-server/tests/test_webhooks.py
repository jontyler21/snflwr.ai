import asyncio
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app import store, webhooks
from app.main import create_app


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_verify_signature_good_and_bad():
    body = b'{"x":1}'
    sig = _sign(body, "s3cr3t")
    assert webhooks.verify_signature(body, sig, "s3cr3t") is True
    assert webhooks.verify_signature(body, sig, "wrong") is False
    assert webhooks.verify_signature(body, "nothex!!", "s3cr3t") is False


@pytest.mark.parametrize("ls_status,expected", [
    ("active", "active"), ("on_trial", "trialing"),
    ("past_due", "past_due"), ("cancelled", "canceled"),
    ("expired", "revoked"), ("unpaid", "revoked"),
])
def test_map_event_status(ls_status, expected):
    out = webhooks.map_event("subscription_updated",
                             {"status": ls_status, "ends_at": None, "renews_at": "2030-01-01T00:00:00Z"})
    assert out["status"] == expected
    assert out["plan"] == "family"


def test_map_event_refund():
    out = webhooks.map_event("subscription_payment_refunded", {"status": "active"})
    assert out["status"] == "revoked"


def _post(client, monkeypatch, event, attributes, data_id="55"):
    monkeypatch.setattr(webhooks.settings, "LS_WEBHOOK_SECRET", "s3cr3t")
    body = json.dumps({"meta": {"event_name": event},
                       "data": {"id": data_id, "attributes": attributes}}).encode()
    return client.post("/webhooks/mor", content=body,
                       headers={"X-Signature": _sign(body, "s3cr3t")})


def _saved(address):
    async def look():
        async with webhooks._Session() as s:
            return await store.get_subscription(s, store.account_id_for_email(address))
    return asyncio.run(look())


def test_a_paid_invoice_does_not_end_the_subscription(monkeypatch):
    client = TestClient(create_app())
    paid = {"user_email": "w@x.com", "status": "active",
            "renews_at": "2030-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}
    assert _post(client, monkeypatch, "subscription_created", paid).json() == {"ok": True}
    invoice = {"user_email": "w@x.com", "status": "paid", "subscription_id": 55,
               "updated_at": "2026-01-02T00:00:00Z"}
    answer = _post(client, monkeypatch, "subscription_payment_success", invoice, "900")
    assert answer.json() == {"ok": True, "ignored": True}
    assert _saved("w@x.com").status == "active"

    refund = {**invoice, "status": "refunded", "updated_at": "2026-01-03T00:00:00Z"}
    _post(client, monkeypatch, "subscription_payment_refunded", refund, "900")
    ended = _saved("w@x.com")
    assert (ended.status, ended.ls_subscription_id) == ("revoked", "55")


def test_what_is_unsigned_or_too_large_is_refused(monkeypatch):
    client = TestClient(create_app())
    monkeypatch.setattr(webhooks.settings, "LS_WEBHOOK_SECRET", "s3cr3t")
    assert client.post("/webhooks/mor", content=b"{}").status_code == 401
    assert client.post("/webhooks/mor", content=b" " * 1_000_001).status_code == 413
