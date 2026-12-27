"""A child added in the parent dashboard gets a chat login a child can use.

Open WebUI is replaced by a small server that keeps its rules: only an
administrator's token works, an email can be used once, and setting a password
does not touch the rest of the account.
"""

import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import requests
import yaml
from fastapi.testclient import TestClient

from api.server import app
from core import child_login
from core.authentication import auth_manager
from core.family_provisioning import ChildInput, ParentInput, provision_family
from core.profile_manager import ProfileManager
from tests.fake_chat_page import EXCHANGE, exchange

COMPOSE = Path(__file__).resolve().parents[1] / "docker/compose"
OWNER_TOKEN = "owner-token"
OWNER_PASSWORD = "Owner-pass-123!"


class FakeOpenWebUI:
    def __init__(self):
        self.admin_tokens = {OWNER_TOKEN}
        self.administrators = set()  # addresses
        self.linked = {}
        self.users = {}
        self.deleted = []
        # Open WebUI ends old sign-ins on a password change only when it has Redis.
        self.has_redis = True
        self.sign_ins = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                token = (self.headers.get("Authorization") or "").removeprefix(
                    "Bearer "
                )
                self._reply(*outer.answer(self.command, self.path, token, body))

            do_GET = do_POST = do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def add_user(self, name, email, password, role="user"):
        user = {
            "id": str(uuid.uuid4()),
            "name": name,
            "email": email,
            "password": password,
            "role": role,
        }
        self.users[user["id"]] = user
        return user

    def answer(self, method, path, token, body):
        if path == "/api/v1/auths/signin":
            for user in self.users.values():
                if (user["email"], user["password"]) == (
                    body["email"],
                    body["password"],
                ):
                    if user["role"] == "admin":
                        return 200, {**user, "token": OWNER_TOKEN}
                    own_token = uuid.uuid4().hex
                    self.sign_ins[own_token] = user["id"]
                    return 200, {**user, "token": own_token}
            return 400, {"detail": "The email or password provided is incorrect."}
        if path == EXCHANGE:
            ids = {address: address for address in self.administrators} | {
                user["email"]: user["email"]
                for user in self.users.values()
                if user["role"] == "admin"
            }
            status, found = exchange(body, ids, self.linked)
            if status != 200:
                return status, {"detail": found}
            who = {"id": found, "email": found, "role": "admin"}
            return 200, {**who, "token": OWNER_TOKEN}
        if path == "/api/v1/auths/" and token in self.sign_ins:
            return 200, {"id": self.sign_ins[token], "role": "user"}
        if token not in self.admin_tokens:
            return 401, {"detail": "Your session has expired."}
        if path == "/api/v1/auths/":
            return 200, {"id": "owner", "role": "admin"}
        if path == "/api/v1/auths/add":
            if any(u["email"] == body["email"] for u in self.users.values()):
                return 400, {"detail": "Uh-oh! This email is already registered."}
            return 200, self.add_user(
                body["name"], body["email"], body["password"], body["role"]
            )
        user = self.users.get(path.split("/")[4])
        if user is None:
            return 400, {"detail": "We could not find what you're looking for :/"}
        if method == "DELETE":
            self.deleted.append(self.users.pop(user["id"])["email"])
            return 200, True
        if method == "POST":
            user.update({k: v for k, v in body.items() if v is not None})
            if body.get("password") and self.has_redis:
                self.sign_ins = {
                    t: owner
                    for t, owner in self.sign_ins.items()
                    if owner != user["id"]
                }
        return 200, user


@pytest.fixture
def owui(monkeypatch):
    fake = FakeOpenWebUI()
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def client(monkeypatch):
    from config import system_config

    monkeypatch.setattr(system_config, "PARENT_REGISTRATION_ENABLED", False)
    with (
        patch(
            "api.middleware.csrf.validate_csrf_token",
            new_callable=AsyncMock,
            return_value=True,
        ),
        patch("api.routes.profiles.rate_limiter") as profiles_limit,
        patch("utils.rate_limiter.rate_limiter.check_rate_limit") as limit,
    ):
        profiles_limit.check_rate_limit.return_value = (True, {})
        limit.return_value = (True, {})
        yield TestClient(app)


@pytest.fixture(autouse=True)
def no_owner_from_other_tests():
    auth_manager.db.execute_write(
        "UPDATE accounts SET is_active = FALSE WHERE role = 'admin'"
    )


@pytest.fixture
def owner(owui):
    """The person who runs the install and is the chat page's administrator."""
    return _account("admin", runs=owui)


def _account(role="parent", runs=None):
    email = f"{uuid.uuid4().hex}@example.com"
    ok, parent_id = auth_manager.create_parent_account(
        email, "Str0ng-pass-123!", email=email, role=role
    )
    assert ok, parent_id
    if runs:
        runs.administrators.add(email)
    ok, session = auth_manager.authenticate_parent(email, "Str0ng-pass-123!")
    assert ok
    return parent_id, {"Authorization": f"Bearer {session['session_token']}"}


def _child(parent_id, name="Maya", age=8, consent=True):
    profile_id = (
        ProfileManager(auth_manager.db)
        .create_profile(parent_id=parent_id, name=name, age=age, grade="3rd")
        .profile_id
    )
    auth_manager.db.execute_write(
        "UPDATE child_profiles SET coppa_verified = ? WHERE profile_id = ?",
        (consent, profile_id),
    )
    return profile_id


def _linked(profile_id):
    row = auth_manager.db.execute_query(
        "SELECT owui_user_id FROM child_profiles WHERE profile_id = ?", (profile_id,)
    )[0]
    return row["owui_user_id"]


def _ask(client, profile_id, headers):
    return client.post(f"/api/profiles/{profile_id}/chat-login", headers=headers)


class TestPassword:
    def test_is_three_words_a_child_can_type(self):
        for _ in range(200):
            password = child_login.new_password()
            assert re.fullmatch(r"[a-z]{9,18}", password)

    def test_words_leave_too_many_combinations_to_guess(self):
        """Open WebUI allows 15 tries per account every 3 minutes, which is
        about 2.6 million a year."""
        assert len(child_login.WORDS) ** 3 > 20 * 2_628_000

    def test_words_are_short_plain_and_unique(self):
        assert len(set(child_login.WORDS)) == len(child_login.WORDS)
        assert all(re.fullmatch(r"[a-z]{3,6}", w) for w in child_login.WORDS)


class TestSignInName:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("Maya", "maya"),
            ("Maya Lee", "maya"),
            ("Zoë", "zoe"),
            ("Mary-Jane", "maryjane"),
            ("D'Angelo", "dangelo"),
            ("美玲", "student"),
            ("  ", "student"),
        ],
    )
    def test_is_the_first_name_in_plain_letters(self, name, expected):
        assert child_login.sign_in_name(name) == expected


class TestParentCreatesLogin:
    def test_login_works_and_is_linked_to_the_child(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id)

        response = _ask(client, profile_id, headers)

        assert response.status_code == 200, response.text
        body = response.json()
        user = owui.users[_linked(profile_id)]
        assert body["created"] is True
        assert body["sign_in_name"] == user["email"] == "maya@snflwr.local"
        assert body["password"] == user["password"]
        assert user["role"] == "user"
        assert response.headers["cache-control"] == "no-store"

    def test_second_child_with_the_same_name_gets_a_number(self, client, owui, owner):
        """Never the other child's account: that would mix up two families."""
        parent_id, headers = _account()
        other = owui.add_user("Maya", "maya@snflwr.local", "their-password")
        profile_id = _child(parent_id)

        body = _ask(client, profile_id, headers).json()

        assert body["sign_in_name"] == "maya2@snflwr.local"
        assert _linked(profile_id) != other["id"]
        assert other["password"] == "their-password"

    def test_many_children_with_the_same_name(self, client, owui, owner):
        for name in ["maya"] + [f"maya{n}" for n in range(2, 6)]:
            owui.add_user("Maya", f"{name}@snflwr.local", "x")
        parent_id, headers = _account()

        body = _ask(client, _child(parent_id), headers).json()

        assert re.fullmatch(r"maya\d{4}@snflwr\.local", body["sign_in_name"])

    def test_existing_login_gets_a_new_password_and_keeps_its_name(
        self, client, owui, owner
    ):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        first = _ask(client, profile_id, headers).json()
        account = _linked(profile_id)

        second = _ask(client, profile_id, headers).json()

        assert second["created"] is False
        assert second["sign_in_name"] == first["sign_in_name"]
        assert second["password"] != first["password"]
        assert _linked(profile_id) == account
        assert owui.users[account]["password"] == second["password"]

    @pytest.mark.parametrize("has_redis", [True, False])
    def test_says_whether_a_new_password_signed_the_child_out(
        self, client, owui, owner, has_redis
    ):
        """A parent who took a login back must not be told so when it still works."""
        owui.has_redis = has_redis
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        first = _ask(client, profile_id, headers).json()
        signed_in = requests.post(
            f"{owui.url}/api/v1/auths/signin",
            json={"email": first["sign_in_name"], "password": first["password"]},
            timeout=5,
        ).json()["token"]

        second = _ask(client, profile_id, headers).json()

        still_works = requests.get(
            f"{owui.url}/api/v1/auths/",
            headers={"Authorization": f"Bearer {signed_in}"},
            timeout=5,
        ).ok
        assert still_works is not has_redis
        assert second["signed_out"] is has_redis
        assert owui.users[_linked(profile_id)]["password"] == second["password"]

    def test_new_password_is_given_even_if_the_sign_out_cannot_be_checked(
        self, client, owui, owner
    ):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        _ask(client, profile_id, headers)
        real_answer = owui.answer
        owui.answer = lambda method, path, *rest: (
            (429, {"detail": "Too many attempts"})
            if path == "/api/v1/auths/signin"
            else real_answer(method, path, *rest)
        )

        body = _ask(client, profile_id, headers).json()

        assert body["signed_out"] is False
        assert owui.users[_linked(profile_id)]["password"] == body["password"]

    def test_login_removed_in_the_chat_app_is_made_again(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        _ask(client, profile_id, headers)
        owui.users.clear()

        body = _ask(client, profile_id, headers).json()

        assert body["created"] is True
        assert _linked(profile_id) in owui.users

    def test_never_changes_an_administrators_password(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        admin = owui.add_user("Owner", "o@example.com", "secret", role="admin")
        auth_manager.db.execute_write(
            "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?",
            (admin["id"], profile_id),
        )

        response = _ask(client, profile_id, headers)

        assert response.status_code == 409
        assert admin["password"] == "secret"

    def test_two_requests_at_once_leave_one_account(self, client, owui, owner):
        """The slower one must not leave a login that no profile knows about."""
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        real_answer = owui.answer

        def link_first(method, path, token, body):
            if path == "/api/v1/auths/add":
                auth_manager.db.execute_write(
                    "UPDATE child_profiles SET owui_user_id = ? WHERE profile_id = ?",
                    (f"winner-{profile_id}", profile_id),
                )
            return real_answer(method, path, token, body)

        owui.answer = link_first
        response = _ask(client, profile_id, headers)

        assert response.status_code == 409
        assert _linked(profile_id) == f"winner-{profile_id}"
        assert owui.users == {}

    def test_password_is_not_logged(self, client, owui, owner, caplog):
        caplog.set_level("DEBUG")
        parent_id, headers = _account()
        password = _ask(client, _child(parent_id), headers).json()["password"]
        assert password not in caplog.text


class TestConsentComesFirst:
    def test_no_login_before_consent(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id, consent=False)

        for who in (headers, owner[1]):
            response = _ask(client, profile_id, who)
            assert response.status_code == 409
            assert "consent" in response.json()["detail"]

        assert owui.users == {}
        assert not _linked(profile_id)

    def test_and_no_new_password_for_an_existing_one(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        password = _ask(client, profile_id, headers).json()["password"]
        auth_manager.db.execute_write(
            "UPDATE child_profiles SET coppa_verified = FALSE WHERE profile_id = ?",
            (profile_id,),
        )

        assert _ask(client, profile_id, headers).status_code == 409
        many = client.post(
            "/api/admin/students/passwords",
            json={"profile_ids": [profile_id]},
            headers=owner[1],
        ).json()

        assert many["logins"] == []
        assert "consent" in many["failed"][0]["error"]
        assert owui.users[_linked(profile_id)]["password"] == password

    def test_a_teenager_needs_none(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id, age=13, consent=False)
        assert _ask(client, profile_id, headers).status_code == 200


class TestWhoMayCreateOne:
    def test_not_another_parent(self, client, owui, owner):
        parent_id, _ = _account()
        _, stranger = _account()
        assert _ask(client, _child(parent_id), stranger).status_code == 403
        assert owui.users == {}

    def test_not_a_parent_who_signed_up_alone(self, client, owui, owner, monkeypatch):
        """Where anyone can register, a child could register as a parent."""
        from config import system_config

        monkeypatch.setattr(system_config, "PARENT_REGISTRATION_ENABLED", True)
        parent_id, headers = _account()

        response = _ask(client, _child(parent_id), headers)

        assert response.status_code == 409
        assert "person who runs snflwr.ai" in response.json()["detail"]
        assert owui.users == {}

    def test_the_owner_may_even_then(self, client, owui, owner, monkeypatch):
        from config import system_config

        monkeypatch.setattr(system_config, "PARENT_REGISTRATION_ENABLED", True)
        parent_id, _ = _account()
        assert _ask(client, _child(parent_id), owner[1]).status_code == 200

    def test_not_for_a_deactivated_child(self, client, owui, owner):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        ProfileManager(auth_manager.db).deactivate_profile(profile_id)
        response = _ask(client, profile_id, headers)
        assert response.status_code == 409
        assert owui.users == {}


class TestSaysWhatToDo:
    def test_owner_has_never_signed_in_to_the_admin_page(self, client, owui):
        parent_id, headers = _account()
        response = _ask(client, _child(parent_id), headers)
        assert response.status_code == 409
        assert "/admin" in response.json()["detail"]

    def test_the_owner_is_no_administrator_of_the_chat_page(self, client, owui, owner):
        owui.administrators.clear()
        parent_id, headers = _account()
        response = _ask(client, _child(parent_id), headers)
        assert response.status_code == 409
        assert "/admin" in response.json()["detail"]

    def test_an_administrator_without_an_account_there_does_not_get_in_the_way(
        self, client, owui, owner
    ):
        _account("admin")
        parent_id, headers = _account()
        assert _ask(client, _child(parent_id), headers).status_code == 200

    def test_chat_is_not_running(self, client, owui, owner):
        owui.stop()
        parent_id, headers = _account()
        response = _ask(client, _child(parent_id), headers)
        assert response.status_code == 503
        assert "not answering" in response.json()["detail"]


class TestDashboardShowsWhoCanSignIn:
    def test_profile_list_says_who_has_a_login(self, client, owui, owner):
        parent_id, headers = _account()
        with_login = _child(parent_id, "Maya")
        without = _child(parent_id, "Leo")
        _ask(client, with_login, headers)

        profiles = client.get(
            f"/api/profiles/parent/{parent_id}", headers=headers
        ).json()["profiles"]

        assert {p["profile_id"]: p["has_chat_login"] for p in profiles} == {
            with_login: True,
            without: False,
        }

    def test_chat_address_for_this_computer_only_when_it_differs(self, monkeypatch):
        from config import system_config

        monkeypatch.setattr(system_config, "OPEN_WEBUI_URL", "https://10.0.0.5:3443")
        monkeypatch.setenv("WEBUI_PORT", "3000")
        assert child_login.chat_addresses() == {
            "chat_url": "https://10.0.0.5:3443",
            "chat_url_this_computer": "http://localhost:3000",
        }
        monkeypatch.setattr(system_config, "OPEN_WEBUI_URL", "http://localhost:3000")
        assert child_login.chat_addresses()["chat_url_this_computer"] is None
        monkeypatch.setattr(system_config, "OPEN_WEBUI_URL", "https://chat.school.org")
        monkeypatch.delenv("WEBUI_PORT")
        assert child_login.chat_addresses()["chat_url_this_computer"] is None


class TestOwnerUsesTheDashboard:
    """Home installs make one owner account, in chat. It has to open the parent
    dashboard too, or the owner needs a second account to add a child."""

    @pytest.fixture
    def owner_email(self, client, owui):
        email = f"{uuid.uuid4().hex}@example.com"
        owui.add_user("Owner", email, OWNER_PASSWORD, role="admin")
        response = client.post(
            "/api/admin/login", json={"email": email, "password": OWNER_PASSWORD}
        )
        assert response.status_code == 200
        return email

    def _sign_in(self, client, email, password=OWNER_PASSWORD):
        return client.post(
            "/api/auth/login", json={"email": email, "password": password}
        )

    def test_signs_in_and_adds_a_child_with_a_login(self, client, owui, owner_email):
        response = self._sign_in(client, owner_email)
        assert response.status_code == 200, response.text
        session = response.json()["session"]
        headers = {"Authorization": f"Bearer {response.json()['token']}"}

        created = client.post(
            "/api/profiles/",
            json={
                "parent_id": session["parent_id"],
                "name": "Maya",
                "age": 14,
                "grade_level": "9th",
            },
            headers=headers,
        ).json()

        assert _ask(client, created["profile_id"], headers).status_code == 200

    def test_wrong_password_is_refused_like_any_other(self, client, owui, owner_email):
        wrong = self._sign_in(client, owner_email, "Wrong-pass-123!")
        unknown = self._sign_in(client, "nobody@example.com")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["detail"] == unknown.json()["detail"]

    def test_no_longer_an_administrator_in_chat(self, client, owui, owner_email):
        next(iter(owui.users.values()))["role"] = "user"
        assert self._sign_in(client, owner_email).status_code == 401

    def test_chat_is_not_running(self, client, owui, owner_email):
        owui.stop()
        assert self._sign_in(client, owner_email).status_code == 503


class TestDeletingAChild:
    def test_consent_withdrawn_by_a_parent_removes_the_chat_account(
        self, client, owui, owner
    ):
        parent_id, headers = _account()
        profile_id = _child(parent_id)
        _ask(client, profile_id, headers)

        response = client.post(
            "/api/parental-consent/revoke",
            json={"profile_id": profile_id, "reason": "no longer needed"},
            headers=headers,
        )

        assert response.status_code == 200, response.text
        assert response.json()["chat_account_removed"] is True
        assert owui.deleted == ["maya@snflwr.local"]


class TestProvisionFamily:
    def test_children_get_the_same_easy_login(self, owui):
        owui.add_user("Maya", "maya@snflwr.local", "another family's")

        result = provision_family(
            auth_manager.db,
            owui.url,
            OWNER_TOKEN,
            ParentInput(name="Sam Lee", email=f"{uuid.uuid4().hex}@example.com"),
            [
                ChildInput(name="Maya", birthdate="2009-03-02", grade="9th"),
                ChildInput(name="Maya Rose", birthdate="2010-03-02", grade="8th"),
            ],
        )

        assert [c.owui_email for c in result.children] == [
            "maya2@snflwr.local",
            "maya3@snflwr.local",
        ]
        assert all(re.fullmatch(r"[a-z]+", c.owui_password) for c in result.children)
        for child in result.children:
            assert owui.users[child.owui_user_id]["password"] == child.owui_password


@pytest.mark.parametrize("name", ["docker-compose.home.yml", "docker-compose.yml"])
def test_open_webui_can_end_sign_ins(name):
    """Open WebUI ends old sign-ins on a password change only if it has Redis."""
    compose = yaml.safe_load((COMPOSE / name).read_text())
    services = compose["services"]
    chat, store = services["open-webui"], services["chat-sessions"]

    assert "REDIS_URL=redis://chat-sessions:6379/0" in chat["environment"]
    assert chat["depends_on"]["chat-sessions"] == {"condition": "service_healthy"}
    # It has no password, so nothing but Open WebUI may reach it.
    (network,) = store["networks"]
    assert compose["networks"][network]["internal"] is True
    members = {n for n, s in services.items() if network in (s.get("networks") or [])}
    assert members == {"open-webui", "chat-sessions"}
    assert "ports" not in store
    # An entry that is lost or pushed out lets an old sign-in work again.
    assert "--save 15 1" in store["command"]
    assert "--maxmemory-policy noeviction" in store["command"]
    volume = store["volumes"][0].split(":")[0]
    assert volume in compose["volumes"]
