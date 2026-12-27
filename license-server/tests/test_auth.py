import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, limits, models, store


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "_gen_code", lambda: "123456")
    sent = {}
    monkeypatch.setattr(auth.email, "send_code", lambda to, code: sent.update({to: code}))
    from app.main import create_app
    app = create_app()
    return TestClient(app), sent


def test_start_then_verify_returns_session(client):
    c, sent = client
    r = c.post("/auth/start", json={"email": "p@x.com"})
    assert r.status_code == 200
    assert sent["p@x.com"] == "123456"
    r2 = c.post("/auth/verify", json={"email": "p@x.com", "code": "123456"})
    assert r2.status_code == 200
    token = r2.json()["session"]
    assert auth.read_session_token(token) == store.account_id_for_email("p@x.com")


def test_verify_wrong_code_401(client):
    c, _ = client
    c.post("/auth/start", json={"email": "p@x.com"})
    r = c.post("/auth/verify", json={"email": "p@x.com", "code": "000000"})
    assert r.status_code == 401


def test_a_mistyped_code_can_be_corrected(client):
    c, _ = client
    c.post("/auth/start", json={"email": "p@x.com"})
    assert c.post("/auth/verify", json={"email": "p@x.com", "code": "123465"}).status_code == 401
    assert c.post("/auth/verify", json={"email": "p@x.com", "code": " 123456 "}).status_code == 200


def test_codes_for_one_address_are_limited_and_others_still_get_theirs(client):
    c, sent = client
    answers = [c.post("/auth/start", json={"email": f"{name}@x.com"})
               for name in ["p", "P", "p", "P", "p", "p"]]
    assert [r.status_code for r in answers] == [200] * 5 + [429]
    assert 0 < int(answers[-1].headers["Retry-After"]) <= 3600
    sent.clear()
    assert c.post("/auth/start", json={"email": "other@x.com"}).status_code == 200
    assert list(sent) == ["other@x.com"]


def test_guessing_ends_although_new_codes_are_asked_for(client):
    c, _ = client
    tried = []
    for _ in range(3):
        c.post("/auth/start", json={"email": "p@x.com"})
        tried += [c.post("/auth/verify", json={"email": "p@x.com", "code": f"00000{n}"}).status_code
                  for n in range(5)]
    assert tried == [401] * 10 + [429] * 5
    # Not even the right one, until the hour is over.
    assert c.post("/auth/verify", json={"email": "p@x.com", "code": "123456"}).status_code == 429


def test_one_network_cannot_go_through_many_addresses(client):
    c, sent = client
    codes = [c.post("/auth/start", json={"email": f"p{n}@x.com"}).status_code for n in range(25)]
    assert codes == [200] * 20 + [429] * 5
    assert len(sent) == 20


def test_the_limit_ends_after_an_hour(client, monkeypatch):
    c, _ = client
    for _ in range(6):
        last = c.post("/auth/start", json={"email": "p@x.com"})
    assert last.status_code == 429
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3601)
    assert c.post("/auth/start", json={"email": "p@x.com"}).status_code == 200


def test_the_database_holds_no_address_that_only_tried(client):
    c, _ = client
    c.post("/auth/verify", json={"email": "p@x.com", "code": "1"})

    async def everything():
        async with auth._Session() as s:
            return (await s.execute(select(models.Attempts.key))).scalars().all()

    keys = asyncio.run(everything())
    assert len(keys) == 2 and all(re.fullmatch("[0-9a-f]{64}", key) for key in keys)


def test_the_stored_code_cannot_be_looked_up():
    import hashlib
    stored = auth.hash_code("p@x.com", "123456")
    assert stored != hashlib.sha256(b"123456").hexdigest()
    assert stored != auth.hash_code("q@x.com", "123456")
    assert stored == auth.hash_code("P@x.com", "123456")


def test_a_mail_server_that_fails_is_said(client, monkeypatch):
    c, _ = client

    def fail(to, code):
        raise ConnectionRefusedError("no")

    monkeypatch.setattr(auth.email, "send_code", fail)
    assert c.post("/auth/start", json={"email": "p@x.com"}).status_code == 503


def test_guesses_at_the_same_moment_are_all_counted(client):
    c, _ = client
    c.post("/auth/start", json={"email": "p@x.com"})

    async def all_at_once():
        async with auth._Session() as first:
            await store.set_auth_code(first, "p@x.com", "right", int(time.time()) + 60)
            await first.commit()

        async def guess(code):
            async with auth._Session() as s:
                right = await store.use_auth_code(s, "p@x.com", code, int(time.time()))
                await s.commit()
                return right

        assert not any(await asyncio.gather(*(guess("wrong") for _ in range(8))))
        return await guess("right")

    assert asyncio.run(all_at_once()) is False


@pytest.mark.parametrize("address, network", [
    ("203.0.113.7", "203.0.113.7"),
    ("::ffff:203.0.113.7", "203.0.113.7"),
    ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
    ("testclient", "testclient"),
    ("", "unknown"),
])
def test_a_household_counts_as_one(address, network):
    assert limits.network_of(address) == network
