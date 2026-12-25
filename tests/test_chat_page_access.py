"""How snflwr.ai signs in to the chat page (core/chat_page_access.py).

The chat page asks our API whom a grant is for. That the real one accepts the answers is
checked by scripts/ci/owui_access_check.py.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from api.server import app
from config import system_config
from core import chat_page_access

HERE = "/api/chat-page"


@pytest.fixture
def client():
    return TestClient(app)


def _whom(client, grant, scheme="Bearer"):
    headers = {"Authorization": f"{scheme} {grant}"}
    return client.get(f"{HERE}/userinfo", headers=headers)


def test_the_chat_page_learns_whom_a_grant_is_for(client):
    found = client.get(f"{HERE}/.well-known/openid-configuration").json()
    assert found["userinfo_endpoint"] == f"http://testserver{HERE}/userinfo"
    assert found["issuer"] == f"http://testserver{HERE}"

    answer = _whom(client, chat_page_access.make_grant("maya", "maya@example.com"))
    assert answer.json() == {"sub": "maya", "email": "maya@example.com"}
    assert answer.headers["Cache-Control"] == "no-store"


def test_a_grant_ends_after_two_minutes(client, monkeypatch):
    grant = chat_page_access.make_grant("maya", "maya@example.com")
    now = time.time()
    monkeypatch.setattr(chat_page_access.time, "time", lambda: now + 121)
    assert _whom(client, grant).status_code == 401


@pytest.mark.parametrize("key", ["another-key-of-another-install", ""])
def test_only_our_own_grants_count(client, monkeypatch, key):
    grant = chat_page_access.make_grant("maya", "maya@example.com")
    monkeypatch.setattr(system_config, "WEBUI_SECRET_KEY", key)
    monkeypatch.setattr(system_config, "JWT_SECRET_KEY", "k" * 40)
    assert _whom(client, grant).status_code == 401


def test_a_changed_grant_does_not_count(client):
    mine = chat_page_access.make_grant("maya", "maya@example.com")
    other = chat_page_access.make_grant("owner", "owner@example.com")
    mixed = other.split(".")[0] + "." + mine.split(".")[1]
    for grant in (mixed, mine[:-1], mine.split(".")[0], "", ".", "a.b", "é.é", "a.b.c"):
        headers = {"Authorization": b"Bearer " + grant.encode()}
        assert client.get(f"{HERE}/userinfo", headers=headers).status_code == 401


def test_a_grant_needs_the_right_header(client):
    grant = chat_page_access.make_grant("maya", "maya@example.com")
    assert _whom(client, grant, scheme="Basic").status_code == 401
    assert client.get(f"{HERE}/userinfo").status_code == 401
    assert client.get(f"{HERE}/userinfo?access_token={grant}").status_code == 401


def test_a_grant_is_no_sign_in_to_snflwr_ai(client):
    grant = chat_page_access.make_grant("owner", "owner@example.com")
    headers = {"Authorization": f"Bearer {grant}"}
    assert client.get("/api/admin/stats", headers=headers).status_code == 401


def test_an_install_without_the_shared_key_uses_its_own(client, monkeypatch):
    monkeypatch.setattr(system_config, "WEBUI_SECRET_KEY", "")
    grant = chat_page_access.make_grant("maya", "maya@example.com")
    assert _whom(client, grant).status_code == 200


def test_signing_in_never_blocks_the_event_loop_that_has_to_answer():
    async def wrong():
        chat_page_access.sign_in("maya", "maya@example.com")

    with pytest.raises(RuntimeError, match="asyncio.to_thread"):
        asyncio.run(wrong())
