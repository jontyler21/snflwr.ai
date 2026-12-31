"""Brings the logins and chats of children from Open WebUI to our own student page.

An install does this once, when it changes from Open WebUI to the student page
(student_page/README.md). Both have to run. Open WebUI keeps everything it has, so the
change can be taken back.

For each child with a chat login:

* The student page gets an account with the same sign-in name and the same id, so the
  parent's settings, limits and saved chats go on without a gap.
* The child gets A NEW PASSWORD. Open WebUI gives nobody the old one.
* The chats of the last 180 days are copied. Older ones would be deleted anyway.
* A login that waits for a parent's consent (core/closed_logins.py) is closed there too.

It can be run again at any time. What is there already stays as it is.

NOBODY SEES A CHAT HERE. A child may have written about someone who can read the output of
this program. So it never tells what a chat holds or is called, nor how many there are:
the dashboard may show a parent fewer (core/chat_recorder.py).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote

import requests  # type: ignore[import-untyped]

from config import safety_config
from core import child_login
from core.chat_page_copy import ChatPage, ChatPageError, ChatPageUnavailable
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

_TIMEOUT_SECONDS = 60
# Up to this age the tutor also uses the simplest words (core/chat_pipeline/turn_prep.py).
_YOUNG_UP_TO = 10
_OPEN, _SHUT = "user", "pending"  # Open WebUI's words for the two roles


class StudentPageError(Exception):
    """The student page did not do what was asked. The text is for the operator."""


class StudentPageUnavailable(StudentPageError):
    """The student page cannot be reached or does not let us in, for any account."""


@dataclass
class Moved:
    """What happened to one child's login."""

    user_id: str
    name: str = ""
    # Only when the account is new.
    password: Optional[str] = None
    # Why something is missing, or None when all is there.
    problem: Optional[str] = None


class StudentPage:
    """The calls to the student page that this needs (student_page/accounts.py)."""

    def __init__(self, url: str, api_key: str) -> None:
        self._url = url.rstrip("/")
        self._http = requests.Session()
        # The key goes to the student page and nowhere else.
        self._http.trust_env = False
        self._http.headers["Authorization"] = f"Bearer {api_key}"

    def __enter__(self) -> "StudentPage":
        return self

    def __exit__(self, *exc: Any) -> None:
        self._http.close()

    def account(self, user_id: str) -> Optional[Dict[str, Any]]:
        response = self._call("GET", user_id, expected=(200, 404))
        return response.json() if response.status_code == 200 else None

    def make_account(self, user_id: str, name: str, password: str, layout: str) -> None:
        wanted = {"name": name, "password": password, "layout": layout}
        self._call("PUT", user_id, wanted, expected=(201,))

    def close_account(self, user_id: str) -> None:
        self._call("PATCH", user_id, {"open": False}, expected=(200,))

    def add_chat(self, user_id: str, chat_id: str, chat: Dict[str, Any]) -> None:
        """Add the chat, unless it is there already."""
        path = f"{user_id}/chats/{quote(chat_id, safe='')}"
        self._call("PUT", path, chat, expected=(200, 201))

    def _call(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        *,
        expected: tuple,
    ) -> requests.Response:
        try:
            response = self._http.request(
                method,
                f"{self._url}/accounts/{path}",
                json=body,
                timeout=_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise StudentPageUnavailable(
                f"The student page did not answer ({type(exc).__name__})."
            ) from exc
        if response.status_code in expected:
            return response
        if response.status_code == 401:
            raise StudentPageUnavailable(
                "The student page does not let us in. Is its INTERNAL_API_KEY the same?"
            )
        raise StudentPageError(
            f"The student page refused ({response.status_code}): {_reason(response)}"
        )


def _reason(response: requests.Response) -> str:
    try:
        return str(response.json()["problem"])
    except (ValueError, KeyError, TypeError):
        return "no reason given"


class _Reader(ChatPage):
    """Reads an account's chats as the child, the only one whom Open WebUI shows them."""

    def __enter__(self) -> "_Reader":
        return self

    def chats_since(self, user_id: str, moment: float) -> Iterator[Dict[str, Any]]:
        for path, order in (
            (
                "/api/v1/chats/",
                {
                    "include_pinned": "true",
                    "include_folders": "true",
                    "sort_by": "updated_at",
                    "sort_dir": "asc",
                },
            ),
            (
                "/api/v1/chats/archived",
                {"order_by": "updated_at", "direction": "asc"},
            ),
        ):
            for chat_id in self._ids_since(user_id, path, order, moment):
                yield self._own(user_id, f"/api/v1/chats/{quote(chat_id, safe='')}")

    def _ids_since(
        self, user_id: str, path: str, order: Dict[str, str], moment: float
    ) -> List[str]:
        # All of them before the first chat is read. A chat that is used meanwhile moves
        # to the end of the list, and another one could be missed.
        found: Dict[str, float] = {}
        page = 1
        while chats := self._own(user_id, path, {"page": page, **order}):
            found.update({chat["id"]: float(chat["updated_at"]) for chat in chats})
            page += 1
        return [chat_id for chat_id, used_at in found.items() if used_at >= moment]


def move_children(db: Any, student_page: StudentPage) -> Iterator[Moved]:
    """Move one child after the other, and tell about each when it is done.

    Raises ChatPageUnavailable or StudentPageUnavailable when one of the two pages can't
    be used at all. What goes wrong with one child does not stop the others.
    """
    with _Reader(db) as chat_page:
        for child in _children(db):
            moved = Moved(child["owui_user_id"])
            try:
                _move(chat_page, student_page, child["age"], moved)
            except (ChatPageUnavailable, StudentPageUnavailable):
                if moved.password:
                    yield moved  # nobody could find out the password later
                raise
            except (ChatPageError, StudentPageError) as exc:
                moved.problem = str(exc)
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                # Without the text of the error, which can hold words of a chat.
                logger.error(
                    "Unexpected data in the chat page for %r: %s",
                    sanitize_log_value(moved.user_id),
                    type(exc).__name__,
                )
                moved.problem = "The chat page gave an unexpected answer."
            yield moved


def _children(db: Any) -> List[Dict[str, Any]]:
    # An adult can have a profile for the account they sign in with. That is no child.
    rows = db.execute_query(
        "SELECT owui_user_id, MIN(age) AS age FROM child_profiles "
        "WHERE COALESCE(owui_user_id, '') <> '' AND owui_user_id <> parent_id "
        "GROUP BY owui_user_id ORDER BY owui_user_id"
    )
    return [dict(row) for row in rows]


def _move(
    chat_page: _Reader, student_page: StudentPage, age: Optional[int], moved: Moved
) -> None:
    user_id = moved.user_id
    there = chat_page.account(user_id)
    if not there:
        moved.problem = "The chat page has no such account any more."
        return
    if there["role"] not in (_OPEN, _SHUT):
        moved.problem = "The account is an administrator of the chat page."
        return
    moved.name = there["email"].removesuffix(f"@{child_login.EMAIL_DOMAIN}")
    if student_page.account(user_id) is None:
        password = child_login.new_password()
        young = age is not None and age <= _YOUNG_UP_TO
        student_page.make_account(
            user_id, moved.name, password, "young" if young else "teen"
        )
        moved.password = password
        if there["role"] == _SHUT:
            student_page.close_account(user_id)
    since = time.time() - safety_config.CONVERSATION_RETENTION_DAYS * 86400
    if there["role"] == _OPEN:
        _copy_chats(chat_page, student_page, moved, since)
        return
    # Only an open account can say what it holds.
    chat_page.set_role(user_id, _OPEN)
    try:
        _copy_chats(chat_page, student_page, moved, since)
    finally:
        chat_page.set_role(user_id, _SHUT)


def _copy_chats(
    chat_page: _Reader, student_page: StudentPage, moved: Moved, since: float
) -> None:
    for chat in chat_page.chats_since(moved.user_id, since):
        messages = messages_of(chat["chat"])
        if not messages:
            continue
        copy = {
            "title": chat["title"],
            "used_at": int(chat["updated_at"]),
            "messages": messages,
        }
        student_page.add_chat(moved.user_id, chat["id"], copy)


def messages_of(chat: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The messages that the child sees in a chat, the first one first.

    Open WebUI keeps every version of an answer, as a tree. What is seen is the way from
    the current message back to the first.
    """
    history = chat.get("history") or {}
    known = history.get("messages") or {}
    way: List[Dict[str, Any]] = []
    seen = set()
    message_id = history.get("currentId")
    while message_id in known and message_id not in seen:
        seen.add(message_id)
        way.append(known[message_id])
        message_id = known[message_id].get("parentId")
    messages = []
    for message in reversed(way):
        text = _text_of(message.get("content")).strip()
        if text and message["role"] in ("user", "assistant"):
            whole = message["role"] == "user" or message.get("done") is not False
            messages.append({"role": message["role"], "text": text, "whole": whole})
    return messages


def _text_of(content: Any) -> str:
    """The words of a message. Next to a picture they are in a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""
