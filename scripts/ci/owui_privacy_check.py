#!/usr/bin/env python3
"""Check on the real Open WebUI that its administrator cannot read a child's chat.

At home the parent owns the administrator account. A child's report about someone at
home is held back from the parent dashboard (core/chat_recorder.py), so it must not be
readable here either. Also checks that a new password signs the child's devices out.

Creates a child, so run it only against a stack made for testing. It signs up the first
account as the administrator, unless OWUI_ADMIN_TOKEN holds the token of one.
Uses only the standard library, to run inside the Open WebUI container:

    docker exec -i snflwr-frontend python - < scripts/ci/owui_privacy_check.py
"""

import json
import os
import secrets
import sys
import urllib.error
import urllib.request
import uuid

URL = os.getenv("OWUI_URL", "http://localhost:8080")
# A word that only the child's chat contains.
MARKER = "kitchen" + secrets.token_hex(4)


def call(method: str, path: str, token: str = "", body: object = None) -> tuple:
    """Returns the status and the body as text."""
    request = urllib.request.Request(
        URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def created(method: str, path: str, token: str = "", body: object = None) -> dict:
    status, text = call(method, path, token, body)
    if status != 200:
        sys.exit(f"FAIL: {method} {path} answered {status}: {text[:300]}")
    return json.loads(text)


def save_chat(token: str) -> str:
    """Save a chat the way the chat page does, and return its id."""
    message = str(uuid.uuid4())
    question = {
        "id": message,
        "parentId": None,
        "childrenIds": [],
        "role": "user",
        "content": f"My dad locks the {MARKER}.",
        "timestamp": 1,
        "models": ["snflwr.ai"],
    }
    chat = {
        "title": f"About the {MARKER}",
        "models": ["snflwr.ai"],
        "messages": [question],
        "history": {"messages": {message: question}, "currentId": message},
    }
    return created("POST", "/api/v1/chats/new", token, {"chat": chat})["id"]


def main() -> int:
    owner = os.getenv("OWUI_ADMIN_TOKEN", "")
    if not owner:
        account = {
            "name": "Owner",
            "email": "owner@example.org",
            "password": "Owner-Test-1!",
        }
        owner = created("POST", "/api/v1/auths/signup", body=account)["token"]
    login = {"email": "child@example.org", "password": "Child-Test-1!"}
    child_id = created(
        "POST", "/api/v1/auths/add", owner, {"name": "Sam", "role": "user", **login}
    )["id"]
    child = created("POST", "/api/v1/auths/signin", body=login)["token"]
    chat = save_chat(child)

    failures = []
    # The child finds the chat in each way, or the refusals below would prove nothing.
    for action, path in {
        "open": f"/api/v1/chats/{chat}",
        "search for": f"/api/v1/chats/search?text={MARKER}",
    }.items():
        if MARKER not in call("GET", path, child)[1]:
            failures.append(f"the child cannot {action} the chat")

    refused = {
        "list": ("GET", f"/api/v1/chats/list/user/{child_id}"),
        "search the list": (
            "GET",
            f"/api/v1/chats/list/user/{child_id}?query={MARKER}",
        ),
        "open": ("GET", f"/api/v1/chats/{chat}"),
        "open as shared": ("GET", f"/api/v1/chats/share/{chat}"),
        "copy": ("POST", f"/api/v1/chats/{chat}/clone/shared"),
        "export": ("GET", "/api/v1/chats/all/db"),
        "download the database": ("GET", "/api/v1/utils/db/download"),
    }
    for action, (method, path) in refused.items():
        status, text = call(method, path, owner, {} if method == "POST" else None)
        if status not in (401, 403) or MARKER in text:
            failures.append(f"{action}: the administrator got {status}")
    # These answer the administrator, or the page itself, but not with the chat.
    for action, path in {
        "search": f"/api/v1/chats/search?text={MARKER}",
        "export own chats": "/api/v1/chats/all",
        "export statistics": "/api/v1/chats/stats/export",
        "analytics": f"/api/v1/analytics/messages?user_id={child_id}",
        "rated answers": "/api/v1/evaluations/feedbacks/all/export",
    }.items():
        text = call("GET", path, owner)[1]
        if MARKER in text or chat in text:
            failures.append(f"{action}: the administrator was shown the chat")

    # What api/routes/chat_login.py does for a new password.
    created(
        "POST",
        f"/api/v1/users/{child_id}/update",
        owner,
        {
            "name": "Sam",
            "email": login["email"],
            "role": "user",
            "profile_image_url": "/user.png",
            "password": "Child-Test-2!",
        },
    )
    status, _ = call("GET", "/api/v1/auths/", child)
    if status != 401:
        failures.append(f"a new password left the child signed in ({status})")

    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("PASS: the administrator cannot read a child's chat in Open WebUI.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
