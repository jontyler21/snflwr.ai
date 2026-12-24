"""A school shares one public address, so sign-ins cannot be limited by address
alone -- but password guessing still has to be.

2026-12-23: login allowed 5 attempts a minute per address, and behind nginx every
visitor had nginx's address, so the sixth person in the whole deployment to sign in
within a minute was refused. Now an address is limited by its *failed* sign-ins, an
account by its attempts, and snflwr-api sees the visitor's own address.
"""

import asyncio
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient

from utils.rate_limiter import LocalRateLimiter, RateLimiter

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker" / "compose" / "docker-compose.yml"

PASSWORD = "correct horse"
SCHOOL = "198.51.100.7"
HOME = "203.0.113.20"
FAILED_PER_SOURCE = 100
ATTEMPTS_PER_ACCOUNT = 5


@pytest.fixture
def login():
    """POST /api/auth/login through the real app with fresh, empty limits."""
    from api.server import app

    def authenticate(email, password):
        if password != PASSWORD:
            return False, "Invalid username or password"
        return True, {"parent_id": email, "session_token": "t", "expires_at": "later"}

    def attempt(email, password=PASSWORD, source=SCHOOL, path="/api/auth/login"):
        client = TestClient(app, client=(source, 50000))
        return client.post(path, json={"email": email, "password": password})

    limiter = RateLimiter(redis_cache=MagicMock(enabled=False))
    with patch("api.routes.auth.auth_manager") as manager, patch(
        "api.middleware.login_throttle.rate_limiter", limiter
    ), patch("utils.rate_limiter._local_limiter", LocalRateLimiter()):
        manager.authenticate_parent.side_effect = authenticate
        attempt.manager = manager
        yield attempt


def test_a_whole_school_can_sign_in_at_once(login):
    statuses = [login(f"person{n}@school.example").status_code for n in range(300)]
    assert statuses == [200] * 300


def test_mistyped_passwords_do_not_shut_the_school_out(login):
    for n in range(60):
        assert login(f"person{n}@school.example", "typo").status_code == 401
        assert login(f"person{n}@school.example").status_code == 200


def test_guessing_one_account_is_limited_from_any_number_of_sources(login):
    statuses = [
        login("target@school.example", f"guess{n}", source=f"203.0.113.{n}").status_code
        for n in range(1, 12)
    ]
    assert statuses == [401] * ATTEMPTS_PER_ACCOUNT + [429] * 6


def test_account_limit_ignores_how_the_address_is_written(login):
    for n in range(ATTEMPTS_PER_ACCOUNT):
        login("target@school.example", f"guess{n}")
    assert login(" Target@School.example ", "guess").status_code == 429


def test_account_limit_does_not_affect_other_accounts(login):
    for n in range(ATTEMPTS_PER_ACCOUNT + 1):
        login("target@school.example", f"guess{n}")
    assert login("colleague@school.example").status_code == 200


def test_guessing_across_many_accounts_from_one_source_is_limited(login):
    statuses = [
        login(f"person{n}@school.example", "Password1").status_code
        for n in range(FAILED_PER_SOURCE + 5)
    ]
    assert statuses == [401] * FAILED_PER_SOURCE + [429] * 5

    # Refused before the password is checked, so a blocked source learns nothing.
    login.manager.authenticate_parent.reset_mock()
    refused = login("someone-new@school.example")
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
    login.manager.authenticate_parent.assert_not_called()

    assert login("someone-new@school.example", source=HOME).status_code == 200


def test_ipv6_source_cannot_dodge_the_limit_by_changing_address(login):
    """One IPv6 subscriber controls a whole /64."""
    for n in range(FAILED_PER_SOURCE):
        login(f"person{n}@x.example", "guess", source=f"2001:db8:1:2::{n + 1:x}")
    assert login("new@x.example", source="2001:db8:1:2:ffff::1").status_code == 429
    assert login("new@x.example", source="2001:db8:1:3::1").status_code == 200


def test_admin_login_shares_the_same_limits(login):
    import requests

    with patch(
        "requests.post", side_effect=requests.exceptions.ConnectionError()
    ), patch("api.routes.admin.DatabaseManager") as database:
        database.return_value.execute_query.return_value = []
        for n in range(ATTEMPTS_PER_ACCOUNT):
            refused = login("admin@school.example", "guess", path="/api/admin/login")
            assert refused.status_code == 401
        assert (
            login("admin@school.example", "guess", path="/api/admin/login").status_code
            == 429
        )
    assert login("admin@school.example", "guess").status_code == 429


@pytest.mark.parametrize("body", [b"", b"[]", b"not json", b'{"email": 7}'])
def test_malformed_login_is_rejected_not_crashed(login, body):
    from api.server import app

    response = TestClient(app).post(
        "/api/auth/login", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_login_is_refused_when_production_has_no_shared_limiter(login):
    with patch("utils.rate_limiter._IS_PRODUCTION", True):
        assert login("person@school.example").status_code == 429


# ---------------------------------------------------------------------------
# Looking at a limit must not use it up
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("store", ["memory", "sqlite"])
def test_local_limiter_can_be_checked_without_consuming(tmp_path, store):
    limiter = LocalRateLimiter(str(tmp_path / "l.db") if store == "sqlite" else None)
    for _ in range(5):
        allowed, info = limiter.check_rate_limit("x", 2, 60, consume=False)
        assert allowed and info["remaining"] == 2
    assert limiter.check_rate_limit("x", 2, 60)[1]["remaining"] == 1
    assert limiter.check_rate_limit("x", 2, 60)[1]["remaining"] == 0
    assert limiter.check_rate_limit("x", 2, 60, consume=False)[0] is False


def test_redis_limiter_can_be_checked_without_consuming():
    client = MagicMock()
    pipeline = client.pipeline.return_value
    pipeline.execute.return_value = [0, 0]
    limiter = RateLimiter(redis_cache=MagicMock(enabled=True, _client=client))
    allowed, info = limiter.check_rate_limit("x", 2, 60, "login", consume=False)
    assert allowed and info["remaining"] == 2
    pipeline.zadd.assert_not_called()


# ---------------------------------------------------------------------------
# snflwr-api sees the visitor's address, not the proxy's
# ---------------------------------------------------------------------------


def _address_seen_by_api(trusted, peer, forwarded_for):
    """Run uvicorn's own proxy handling with the value a deployment ships."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    seen = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"][0]

    scope = {
        "type": "http",
        "client": (peer, 1234),
        "scheme": "http",
        "headers": [(b"x-forwarded-for", forwarded_for.encode())],
    }
    asyncio.run(ProxyHeadersMiddleware(app, trusted)(scope, None, None))
    return seen["client"]


@pytest.fixture(scope="module")
def compose():
    # Compose fills in ${NAME:-default}; use the defaults it ships with.
    text = re.sub(r"\$\{\w+:-([^}]*)\}", r"\1", COMPOSE.read_text())
    services = yaml.safe_load(text)["services"]
    api = dict(e.split("=", 1) for e in services["snflwr-api"]["environment"])
    return {
        "nginx": services["nginx"]["networks"]["snflwr-net"]["ipv4_address"],
        "trusted": api["FORWARDED_ALLOW_IPS"],
    }


def test_compose_reports_the_visitor_behind_nginx(compose):
    assert _address_seen_by_api(compose["trusted"], compose["nginx"], SCHOOL) == SCHOOL


def test_compose_visitor_cannot_choose_their_own_address(compose):
    """nginx appends the real address; anything before it came from the visitor."""
    seen = _address_seen_by_api(
        compose["trusted"], compose["nginx"], f"10.9.9.9, {SCHOOL}"
    )
    assert seen == SCHOOL


def test_compose_believes_only_nginx(compose):
    other_container = "172.20.0.9"
    seen = _address_seen_by_api(compose["trusted"], other_container, "10.9.9.9")
    assert seen == other_container
