"""Open WebUI (the chat page) as snflwr.ai sees it, for tests.

Follows the account rules of version 0.11.3 (routers/auths.py, routers/users.py):
the first account to sign up becomes its administrator and closes sign-up, only
an administrator can add accounts, and nobody else can change or delete the first
account.
"""

import itertools
import json as jsonlib
import threading
from urllib.parse import urlparse

import requests

from tests.fake_chat_page import EXCHANGE, exchange


class FakeOpenWebUI:
    def __init__(self, monkeypatch):
        self.users = []
        self._ids = itertools.count(1)
        self._sign_up = threading.Lock()
        self.reachable = True
        self.linked = {}  # an account of snflwr.ai -> its id here
        # What /auths/add gives a new account instead of the role it was asked for.
        self.forced_role = None
        for method in ("get", "post", "delete"):
            monkeypatch.setattr(requests, method, self._handler(method.upper()))

    def add(self, email, role="user", password="SecureP@ss123!", name="Someone"):
        user = {
            "id": self.new_id(),
            "email": email,
            "role": role,
            "name": name,
            "password": password,
        }
        self.users.append(user)
        return user

    def new_id(self):
        return f"owui-{next(self._ids)}"

    def user(self, email):
        return next((u for u in self.users if u["email"] == email), None)

    def roles(self):
        return {u["email"]: u["role"] for u in self.users}

    def _handler(self, method):
        def handle(url, json=None, headers=None, timeout=None):
            assert timeout, "a chat page that hangs must not hang snflwr.ai"
            if not self.reachable:
                raise requests.exceptions.ConnectionError("chat page is down")
            token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
            caller = next((u for u in self.users if f"jwt-{u['id']}" == token), None)
            status, body = self._answer(method, urlparse(url).path, json, caller)
            response = requests.Response()
            response.status_code = status
            response._content = jsonlib.dumps(body).encode()
            return response

        return handle

    def _answer(self, method, path, body, caller):
        if path == "/api/config":
            return 200, {"onboarding": True} if not self.users else {}
        if path == "/api/v1/auths/signup":
            if len(body["password"].encode()) > 72:
                return 400, {"detail": "Uh-oh! The password you entered is too long."}
            with self._sign_up:
                if self.users:
                    return 403, {"detail": "You do not have permission"}
                return 200, self._signed_in(self._new(body, "admin"))
        if path == "/api/v1/auths/signin":
            user = self.user(body["email"].lower())
            if not user or user["password"] != body["password"]:
                return 400, {"detail": "The email or password provided is incorrect."}
            return 200, self._signed_in(user)
        if path == EXCHANGE:
            ids = {user["email"]: user["id"] for user in self.users}
            status, found = exchange(body, ids, self.linked)
            if status != 200:
                return status, {"detail": found}
            return 200, self._signed_in(next(u for u in self.users if u["id"] == found))
        if caller is None:
            return 401, {"detail": "Not authenticated"}
        if path == "/api/v1/auths/":
            return 200, self._signed_in(caller)
        if path == "/api/v1/auths/signout":
            return 200, {"status": True}
        if caller["role"] != "admin":
            return 401, {"detail": "You do not have permission"}
        if path == "/api/v1/auths/add":
            if self.user(body["email"].lower()):
                return 400, {"detail": "Uh-oh! This email is already registered."}
            role = self.forced_role or body.get("role", "pending")
            return 200, self._signed_in(self._new(body, role))
        if path == "/api/v1/users/all":
            return 200, {"users": [self._public(u) for u in self.users]}
        return self._one_user(method, path, body, caller)

    def _one_user(self, method, path, body, caller):
        user_id = path.removeprefix("/api/v1/users/").removesuffix("/update")
        user = next((u for u in self.users if u["id"] == user_id), None)
        if method == "GET":
            return (200, self._public(user)) if user else (400, {"detail": "no user"})
        if user and user is self.users[0]:
            if user is not caller or method == "DELETE" or body.get("role") != "admin":
                return 403, {"detail": "This action is prohibited"}
        if user is None:
            return 400, {"detail": "no user"}
        if method == "DELETE":
            self.users.remove(user)
            return 200, True
        user.update({k: v for k, v in body.items() if v is not None})
        return 200, self._public(user)

    def _new(self, body, role):
        return self.add(body["email"].lower(), role, body["password"], body["name"])

    @staticmethod
    def _public(user):
        return {k: v for k, v in user.items() if k != "password"}

    def _signed_in(self, user):
        return {**self._public(user), "token": f"jwt-{user['id']}"}
