#!/usr/bin/env python3
"""Check on the real Open WebUI that snflwr.ai can still do its work there.

Deleting a child's chats, the retention period and closing a login until a parent
consents all go through core/chat_page_access.py and core/chat_page_copy.py, which use
Open WebUI's sign-in and API. A new version of it can change either. The unit tests use a
stand-in and would not notice, so this runs the same code against the real program.

Creates a child there and deletes it again, so run it only against a stack made for
testing. An administrator of snflwr.ai has to be one of the chat page already:

    docker exec -i -u snflwr snflwr-api python - < scripts/ci/owui_access_check.py
"""

import secrets
import sys
import time
import uuid
from typing import Any

import requests

sys.path.insert(0, "/app")

# pylint: disable=wrong-import-position
from config import system_config  # noqa: E402
from core import chat_page_access  # noqa: E402
from core.chat_page_copy import ChatPage  # noqa: E402
from storage.database import DatabaseManager  # noqa: E402

URL = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")


def check(ok: object, what: str) -> None:
    if not ok:
        sys.exit(f"FAIL: {what}")
    print(f"ok: {what}")


def call(method: str, path: str, token: str = "", **options: Any):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, URL + path, headers=headers, timeout=30, **options)


def answer(method: str, path: str, token: str, **options: Any):
    response = call(method, path, token, **options)
    if response.status_code != 200:
        sys.exit(f"FAIL: {method} {path}: {response.status_code} {response.text[:300]}")
    return response.json()


def save_chat(token: str, **where: Any) -> str:
    """Save a chat the way the chat page does, and return its id."""
    message = str(uuid.uuid4())
    question = {
        "id": message,
        "parentId": None,
        "childrenIds": [],
        "role": "user",
        "content": "Why is the sky blue?",
        "timestamp": int(time.time()),
        "models": ["snflwr.ai"],
    }
    chat = {
        "title": "About the sky",
        "models": ["snflwr.ai"],
        "messages": [question],
        "history": {"messages": {message: question}, "currentId": message},
    }
    return answer("POST", "/api/v1/chats/new", token, json={"chat": chat, **where})[
        "id"
    ]


def main() -> int:
    db = DatabaseManager()
    email = f"check-{secrets.token_hex(6)}@example.org"
    password = f"Check-{secrets.token_urlsafe(18)}-1!"

    owner = chat_page_access.sign_in_administrator(db)
    check(owner, "snflwr.ai signs in as the administrator")
    child = answer(
        "POST",
        "/api/v1/auths/add",
        owner.token,
        json={"name": "Check", "email": email, "password": password, "role": "user"},
    )["id"]

    with ChatPage(db) as page:
        kid = chat_page_access.sign_in(child, email)
        check(kid and kid.user_id == child, "snflwr.ai signs in as a child")
        check(kid.role == "user", "a child is no administrator there")
        signin = {"email": email, "password": password}
        check(
            call("POST", "/api/v1/auths/signin", json=signin).status_code == 200,
            "the child's own password still works",
        )

        note = {"file": ("note.txt", b"Leaves are green.", "text/plain")}
        check(
            call("POST", "/api/v1/files/", kid.token, files=note).status_code == 401,
            "only an administrator adds files",
        )
        page_to_read = {"url": "https://example.org/", "collection_name": "check"}
        check(
            call(
                "POST", "/api/v1/retrieval/process/web", kid.token, json=page_to_read
            ).status_code
            == 401,
            "only an administrator adds web pages",
        )

        signed_in = answer("POST", "/api/v1/auths/signin", "", json=signin)
        check(
            signed_in["permissions"]["chat"]["stt"] is False,
            "a child has no microphone until somebody allows it",
        )
        recording = {"file": ("Recording.webm", b"not a sound", "audio/webm")}
        heard = call("POST", "/api/v1/audio/transcriptions", kid.token, files=recording)
        check(
            heard.status_code == 403 and "switched on" in heard.text,
            "what such a child records is refused, by snflwr.ai's own lines",
        )

        folder = answer("POST", "/api/v1/folders/", kid.token, json={"name": "Science"})
        save_chat(kid.token)
        save_chat(kid.token, folder_id=folder["id"])
        archived = save_chat(kid.token)
        answer("POST", f"/api/v1/chats/{archived}/archive", kid.token)
        tagged = save_chat(kid.token)
        answer("POST", f"/api/v1/chats/{tagged}/tags", kid.token, json={"name": "sky"})

        page.set_role(child, "pending")
        check(
            call("GET", "/api/v1/chats/", kid.token).status_code in (401, 403),
            "a closed login can't read its chats",
        )
        page.set_role(child, "user")
        check(
            call("GET", "/api/v1/chats/", kid.token).status_code == 200,
            "a login that is opened again finds its chats",
        )

        kept, oldest = page.delete_chats_before(child, time.time() - 86400)
        check(kept == 0 and oldest, "the retention period leaves today's chats")
        deleted, oldest = page.delete_chats_before(child, time.time() + 60)
        check(deleted == 4 and oldest is None, "the retention period deletes old chats")

        last = save_chat(kid.token, folder_id=folder["id"])
        check(
            call("DELETE", f"/api/v1/chats/{last}", kid.token).status_code == 401,
            "a child can't delete a chat, also after old ones were deleted",
        )
        check(
            "snflwr.ai deletes chats"
            not in str(answer("GET", "/api/v1/groups/", owner.token)),
            "nothing is left of the right to delete old chats",
        )
        page.delete_account(child)
        check(page.account(child) == {}, "a deleted child's account is gone")
        check(
            chat_page_access.sign_in(child, email) is None,
            "nobody can sign in to it any more",
        )

    made_up = {"token": "made-up"}
    check(
        call(
            "POST", "/api/v1/auths/oauth/oidc/token/exchange", json=made_up
        ).status_code
        in (400, 401, 403),
        "a made-up grant lets nobody in",
    )
    check(
        "oidc" not in str(call("GET", "/api/config").json()["oauth"]["providers"]),
        "the sign-in page offers no other way to sign in",
    )
    chat_page_access.sign_out(owner)
    check(
        call("GET", "/api/v1/users/", owner.token).status_code in (401, 403),
        "snflwr.ai's sign-in is over when its work is done",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
