"""Deletes the chat page's own copy of children's chats.

Open WebUI, the chat page, stores every chat in its own database, next to the copy
that snflwr.ai keeps for parents (core/chat_recorder.py). Deleting a child and the
retention period have to reach both. This module does the chat page's side, through
Open WebUI's API, so it works the same on SQLite, PostgreSQL and an encrypted
webui.db.

DELETING A CHILD. ``request_deletion`` writes the account down before the profile is
deleted, and the row stays until Open WebUI confirms that the account is gone. While
it cannot be reached, the scheduled job keeps trying and the admin page shows that
the deletion is unfinished.

RETENTION. ``delete_expired`` removes chats that were last used longer ago than the
retention period, as the cleanup of snflwr.ai's own copy does.

ACCESS. No person is signed in when the jobs run, and an administrator of the chat
page may neither list nor delete a child's chats (ENABLE_ADMIN_CHAT_ACCESS=false). So
both use the child's account, and everything else an administrator's, both through
core/chat_page_access.py. A child may not delete chats either
(USER_PERMISSIONS_CHAT_DELETE=false), so the account gets that right for as long as the
deleting takes, as the member of a group (``ChatPage._may_delete_chats``).
"""

from __future__ import annotations

import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import requests  # type: ignore[import-untyped]

from config import system_config
from core import chat_page_access
from core.chat_page_access import ChatPageError, ChatPageUnavailable, SignIn
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

_TIMEOUT_SECONDS = 30
# The groups that let an account delete its chats for a moment. An administrator can see
# them in the chat page. One that is older than an hour was left by a program that was
# stopped.
_GROUP_NAME = "snflwr.ai deletes chats"
_GROUP_SECONDS = 3600
# An account is looked at least this often, whatever it held last time: restoring a
# backup of the chat page can bring old chats back.
_MAX_DAYS_BETWEEN_CHECKS = 30
# Open WebUI counts in seconds. Anything outside this range means that it changed,
# and then no age can be trusted.
_EARLIEST_PLAUSIBLE = datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp()


class ChatPage:
    """The few calls to Open WebUI's API that deleting needs."""

    def __init__(self, db: Any):
        self._db = db
        self._url = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")
        self._http = requests.Session()
        self._administrator: Optional[SignIn] = None
        self._owners: Dict[str, SignIn] = {}

    def __enter__(self) -> "ChatPage":
        return self

    def __exit__(self, *exc: Any) -> None:
        for who in (self._administrator, *self._owners.values()):
            if who:
                chat_page_access.sign_out(who, self._http)
        self._http.close()

    # -- access ------------------------------------------------------------

    def _administrator_token(self) -> str:
        # Signed in anew when needed, because a long cleanup outlives a sign-in.
        if self._administrator is None or not self._administrator.is_usable():
            self._administrator = chat_page_access.sign_in_administrator(
                self._db, self._http
            )
            self._http.cookies.clear()
        if self._administrator is None:
            raise ChatPageUnavailable(
                "None of our administrators is one in the chat page. Sign in to the "
                "admin page once with the email and password of the chat page's "
                "administrator."
            )
        return self._administrator.token

    def _token_of(self, user_id: str) -> str:
        """For what only the owner of the account may see or delete."""
        owner = self._owners.get(user_id)
        if owner is None or not owner.is_usable():
            # Asked first, so an administrator is signed in before any child.
            email = self.account(user_id).get("email")
            owner = (
                chat_page_access.sign_in(user_id, email, self._http) if email else None
            )
            self._http.cookies.clear()
            if owner is None:
                raise ChatPageError("The chat page does not know an account any more.")
            if owner.user_id != user_id:
                chat_page_access.sign_out(owner, self._http)
                raise ChatPageError("The chat page signed in a different account.")
            self._owners[user_id] = owner
        return owner.token

    def _call(self, method: str, path: str, token: str, **options: Any) -> Any:
        try:
            response = self._http.request(
                method,
                self._url + path,
                headers={"Authorization": f"Bearer {token}"},
                timeout=_TIMEOUT_SECONDS,
                **options,
            )
        except requests.RequestException as exc:
            logger.warning("The chat page did not answer: %s", type(exc).__name__)
            raise ChatPageUnavailable("The chat page did not answer.") from exc
        finally:
            # It answers with a cookie that would otherwise outrank the next token.
            self._http.cookies.clear()
        if response.status_code in (502, 503, 504):
            raise ChatPageUnavailable(
                f"The chat page answered with an error ({response.status_code})."
            )
        return response

    def _as_administrator(self, method: str, path: str, **options: Any) -> Any:
        return self._call(method, path, self._administrator_token(), **options)

    def _delete(self, path: str, token: Optional[str] = None) -> None:
        """Delete as the administrator, or as the account with this ``token``."""
        response = self._call("DELETE", path, token or self._administrator_token())
        if response.status_code == 404:
            return  # already gone
        if response.status_code != 200 or _json(response) is False:
            raise ChatPageError(
                f"The chat page refused a deletion ({response.status_code})."
            )

    def account(self, user_id: str) -> Dict[str, Any]:
        """The account, or {} when the chat page has none with that id."""
        response = self._as_administrator("GET", f"/api/v1/users/{user_id}")
        if response.status_code in (400, 404):
            return {}
        if response.status_code != 200:
            raise ChatPageError(
                f"The chat page would not show an account ({response.status_code})."
            )
        return _json(response)

    @contextmanager
    def _may_delete_chats(self, user_id: str) -> Iterator[None]:
        """Let an account delete its own chats, for as long as the block runs."""
        self._delete_groups_left_behind()
        group = self._group(
            "/api/v1/groups/create",
            {
                "name": f"{_GROUP_NAME} {secrets.token_hex(4)}",
                "description": "Removed by itself as soon as old chats are deleted.",
                "permissions": {"chat": {"delete": True}},
            },
        )
        path = f"/api/v1/groups/id/{group['id']}"
        try:
            group = self._group(f"{path}/users/add", {"user_ids": [user_id]})
            if group.get("member_count") != 1:
                raise ChatPageError(
                    "The chat page would not add an account to a group."
                )
            yield
        finally:
            self._delete(f"{path}/delete")

    def _group(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        response = self._as_administrator("POST", path, json=body)
        if response.status_code != 200:
            raise ChatPageError(
                "The chat page would not let an account delete its chats "
                f"({response.status_code})."
            )
        return _json(response)

    def _delete_groups_left_behind(self) -> None:
        response = self._as_administrator("GET", "/api/v1/groups/")
        if response.status_code != 200:
            raise ChatPageError(
                f"The chat page would not list its groups ({response.status_code})."
            )
        for group in _json(response):
            if (
                group["name"].startswith(_GROUP_NAME)
                and group["created_at"] < time.time() - _GROUP_SECONDS
            ):
                self._delete(f"/api/v1/groups/id/{group['id']}/delete")

    def set_role(self, user_id: str, role: str) -> None:
        """Let an account in ("user") or keep it out ("pending")."""
        response = self._as_administrator(
            "POST", f"/api/v1/users/{user_id}/update", json={"role": role}
        )
        if response.status_code != 200 or _json(response).get("role") != role:
            raise ChatPageError(
                f"The chat page would not change an account ({response.status_code}). "
                "If it is the oldest account, docs/guides/ADMIN_BOOTSTRAP.md says what "
                'to do, under "A student has the oldest account".'
            )

    def _own(
        self,
        user_id: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """What the owner of the account sees at ``path``."""
        response = self._call(
            "GET" if body is None else "POST",
            path,
            self._token_of(user_id),
            params=params,
            json=body,
        )
        if response.status_code != 200:
            raise ChatPageError(
                "The chat page would not list what an account holds "
                f"({response.status_code}). Is the account switched off there?"
            )
        return _json(response)

    # -- a whole account ---------------------------------------------------

    def delete_account(self, user_id: str) -> None:
        """Delete an account with everything in it. Raises unless it is gone."""
        account = self.account(user_id)
        if account.get("role") == "admin":
            # Open WebUI may refuse, and deleting the last one would lock adults out.
            raise ChatPageError(
                "A deleted child is an administrator of the chat page. First follow "
                '"If a student became an administrator" in '
                "docs/guides/ADMIN_BOOTSTRAP.md."
            )
        if account:
            if account.get("role") == "pending":
                # Closed (core/closed_logins.py), and only an open account can say what
                # it holds.
                self.set_role(user_id, "user")
            self._empty_what_can_be(user_id)
        # Also without an account: this removes chats that lost theirs.
        self._delete(f"/api/v1/users/{user_id}")
        if self.account(user_id):
            raise ChatPageError("The chat page still has the account.")

    def delete_chats_of(self, user_id: str) -> None:
        """Delete the chats of an account that stays."""
        if not self.account(user_id):
            return
        with self._may_delete_chats(user_id):
            response = self._call("DELETE", "/api/v1/chats/", self._token_of(user_id))
        if response.status_code != 200 or _json(response) is not True:
            raise ChatPageError(
                f"The chat page refused to delete chats ({response.status_code})."
            )

    def empty_account(self, user_id: str) -> None:
        """Delete every chat, folder, file and tag of an open account that stays."""
        # First, because a tag goes only once no chat has it.
        self.delete_chats_before(user_id, float("inf"))
        for folder in self._own(user_id, "/api/v1/folders/"):
            self._delete(f"/api/v1/folders/{folder['id']}")
        for item in self._files(user_id):
            self._delete(f"/api/v1/files/{item['id']}")
        self._delete_unused_tags(user_id)

    def _empty_what_can_be(self, user_id: str) -> None:
        """Delete what Open WebUI keeps when it deletes a user: the names of folders
        and tags, which say what the child wrote about, and files."""
        try:
            self.empty_account(user_id)
        except ChatPageError as exc:
            # Folders can be switched off. The chats matter most, and deleting the
            # account removes all of them.
            logger.warning("A deleted child's folders and tags may be left: %s", exc)

    def _delete_unused_tags(self, user_id: str) -> None:
        for tag in self._own(user_id, "/api/v1/chats/all/tags"):
            # Open WebUI deletes a tag when it finds no chat for it.
            self._own(
                user_id,
                "/api/v1/chats/tags",
                body={"name": tag["name"], "skip": 0, "limit": 1},
            )

    def _files(self, user_id: str) -> List[Dict[str, Any]]:
        files: List[Dict[str, Any]] = []
        page = 1
        while True:
            answer = self._own(
                user_id, "/api/v1/files/", {"page": page, "content": "false"}
            )
            files += answer["items"]
            if not answer["items"] or len(files) >= answer["total"]:
                return files
            page += 1

    # -- old chats ---------------------------------------------------------

    def delete_chats_before(
        self, user_id: str, cutoff: float
    ) -> Tuple[int, Optional[float]]:
        """Delete the chats last used before ``cutoff``.

        Returns how many there were, and when the oldest that is left was used.
        """
        deleted = 0
        oldest: List[float] = []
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
            for chats in self._oldest_pages(user_id, path, order):
                expired = [chat for chat in chats if _used_at(chat) < cutoff]
                if expired:
                    with self._may_delete_chats(user_id):
                        for chat in expired:
                            self._delete(
                                f"/api/v1/chats/{chat['id']}", self._token_of(user_id)
                            )
                deleted += len(expired)
                if len(expired) < len(chats):
                    oldest.append(_used_at(chats[len(expired)]))
                    break
        if deleted:
            for item in self._files(user_id):
                if _plausible(item["created_at"]) < cutoff:
                    self._delete(f"/api/v1/files/{item['id']}")
            self._delete_unused_tags(user_id)
        return deleted, min(oldest, default=None)

    def _oldest_pages(
        self, user_id: str, path: str, order: Dict[str, str]
    ) -> Iterator[List[Dict[str, Any]]]:
        """The first page, again and again, while the caller deletes what is on it."""
        seen: set = set()
        while True:
            chats = self._own(user_id, path, {"page": 1, **order})
            if not chats:
                return
            if seen.intersection(chat["id"] for chat in chats):
                raise ChatPageError("The chat page still has a chat that was deleted.")
            seen.update(chat["id"] for chat in chats)
            if [_used_at(chat) for chat in chats] != sorted(map(_used_at, chats)):
                raise ChatPageError(
                    "The chat page did not list the oldest chats first."
                )
            yield chats


def _json(response: Any) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        # A proxy's error page, or the chat page's own web page for an unknown path.
        raise ChatPageError("The chat page gave an unexpected answer.") from exc


def _plausible(timestamp: Any) -> float:
    if not _EARLIEST_PLAUSIBLE <= float(timestamp) <= time.time() + 2 * 86400:
        raise ChatPageError(
            "The chat page gave a date that cannot be right, so nothing was deleted."
        )
    return float(timestamp)


def _used_at(chat: Dict[str, Any]) -> float:
    return _plausible(chat["updated_at"])


# -- deleting a child ----------------------------------------------------------


def has_administrator(db: Any, owui_user_ids: Iterable[str]) -> bool:
    """Whether one of these accounts is an administrator of the chat page.

    Raises ChatPageError when the chat page can't tell.
    """
    with ChatPage(db) as chat_page:
        return any(
            chat_page.account(user_id).get("role") == "admin"
            for user_id in owui_user_ids
        )


def request_deletion(db: Any, owui_user_ids: Iterable[Optional[str]]) -> List[str]:
    """Write down accounts to delete. Call this BEFORE deleting the profiles.

    Then nothing is forgotten if the server stops in between. An account that still
    belongs to a profile is never deleted, so a profile whose deletion failed keeps it.
    """
    user_ids = list(dict.fromkeys(user_id for user_id in owui_user_ids if user_id))
    for user_id in user_ids:
        # An adult can have a profile of their own, for the account they sign in with.
        # The person keeps that account; only the chats belong to the profile.
        own = db.execute_query(
            "SELECT 1 FROM child_profiles WHERE owui_user_id = ? AND parent_id = ?",
            (user_id, user_id),
        )
        db.execute_write(
            "INSERT INTO chat_page_deletions (owui_user_id, requested_at, chats_only) "
            "VALUES (?, ?, ?) ON CONFLICT (owui_user_id) DO NOTHING",
            (user_id, _now().isoformat(), bool(own)),
        )
    return user_ids


def unfinished_deletions(db: Any) -> List[Dict[str, Any]]:
    """Accounts that the chat page still has although their child was deleted."""
    rows = db.execute_query(
        "SELECT owui_user_id, requested_at, chats_only, attempts, last_error "
        "FROM chat_page_deletions WHERE owui_user_id NOT IN (SELECT owui_user_id "
        "FROM child_profiles WHERE owui_user_id IS NOT NULL) ORDER BY requested_at"
    )
    return [dict(row) for row in rows]


def finish_deletions(
    db: Any, only: Optional[Iterable[str]] = None
) -> List[Dict[str, Any]]:
    """Try to delete the accounts written down, or ``only`` some of them.

    Returns those that are still unfinished. Raises only for a database error.
    """
    wanted = None if only is None else set(only)
    # Left by a profile whose deletion failed. An hour is time enough for one that is
    # still under way.
    db.execute_write(
        "DELETE FROM chat_page_deletions WHERE requested_at < ? AND owui_user_id IN "
        "(SELECT owui_user_id FROM child_profiles WHERE owui_user_id IS NOT NULL)",
        ((_now() - timedelta(hours=1)).isoformat(),),
    )

    def due() -> List[Dict[str, Any]]:
        return [
            row
            for row in unfinished_deletions(db)
            if wanted is None or row["owui_user_id"] in wanted
        ]

    rows = due()
    if not rows:
        return []
    unavailable: Optional[str] = None
    with ChatPage(db) as chat_page:
        for row in rows:
            user_id = row["owui_user_id"]
            error = unavailable
            if error is None:
                try:
                    if row["chats_only"]:
                        chat_page.delete_chats_of(user_id)
                    else:
                        chat_page.delete_account(user_id)
                except ChatPageUnavailable as exc:
                    error = unavailable = str(exc)  # the others would fail too
                except ChatPageError as exc:
                    error = str(exc)
                except (KeyError, TypeError, ValueError):
                    logger.exception("Unexpected answer from the chat page")
                    error = "The chat page gave an unexpected answer."
            if error is None:
                db.execute_write(
                    "DELETE FROM chat_page_deletions WHERE owui_user_id = ?",
                    (user_id,),
                )
                logger.info(
                    "The chat page's copy of a deleted child's chats is gone (%r)",
                    sanitize_log_value(user_id),
                )
                continue
            db.execute_write(
                "UPDATE chat_page_deletions SET attempts = attempts + 1, "
                "last_attempt_at = ?, last_error = ? WHERE owui_user_id = ?",
                (_now().isoformat(), error, user_id),
            )
            logger.error(
                "The chat page still has the chats of a deleted child (%r): %s",
                sanitize_log_value(user_id),
                error,
            )
    return due()


# -- retention -----------------------------------------------------------------


def delete_expired(db: Any, retention_days: int) -> int:
    """Delete children's chats last used more than ``retention_days`` ago.

    Returns how many were deleted. Raises ChatPageError if any account could not be
    checked, after trying the others: a chat kept too long has to be noticed.
    """
    if retention_days < 0:
        # The cutoff would be in the future, and every chat older than it.
        raise ValueError(f"Retention period must not be negative: {retention_days}")
    now = _now()
    cutoff = now - timedelta(days=retention_days)
    db.execute_write(
        "DELETE FROM chat_page_checks WHERE owui_user_id NOT IN (SELECT owui_user_id "
        "FROM child_profiles WHERE owui_user_id IS NOT NULL)"
    )
    rows = db.execute_query(
        "SELECT DISTINCT p.owui_user_id FROM child_profiles p "
        "LEFT JOIN chat_page_checks c ON c.owui_user_id = p.owui_user_id "
        "WHERE COALESCE(p.owui_user_id, '') != '' AND p.owui_user_id <> p.parent_id "
        "AND (c.due_at IS NULL OR c.due_at <= ?)",
        (now.isoformat(),),
    )
    deleted = 0
    failed: List[str] = []
    with ChatPage(db) as chat_page:
        for row in rows:
            user_id = row["owui_user_id"]
            try:
                count, oldest = _clean_account(chat_page, user_id, cutoff.timestamp())
            except ChatPageUnavailable:
                raise
            except (ChatPageError, KeyError, TypeError, ValueError) as exc:
                logger.error(
                    "Old chats in the chat page not deleted for %r: %s",
                    sanitize_log_value(user_id),
                    exc,
                )
                failed.append(str(exc))
                continue
            deleted += count
            _check_again(db, user_id, now, oldest, retention_days)
    if failed:
        raise ChatPageError(
            f"Old chats could not be checked for {len(failed)} of {len(rows)} chat "
            f"page accounts. The first reason: {failed[0]}"
        )
    return deleted


def _clean_account(
    chat_page: ChatPage, user_id: str, cutoff: float
) -> Tuple[int, Optional[float]]:
    account = chat_page.account(user_id)
    if not account:
        return 0, None
    if account.get("role") != "pending":
        return chat_page.delete_chats_before(user_id, cutoff)
    # Closed (core/closed_logins.py), and only an open account can say what it holds.
    chat_page.set_role(user_id, "user")
    try:
        return chat_page.delete_chats_before(user_id, cutoff)
    finally:
        chat_page.set_role(user_id, "pending")


def _check_again(
    db: Any, user_id: str, now: datetime, oldest: Optional[float], retention_days: int
) -> None:
    """Look at the account again when its oldest chat expires.

    Asking the chat page counts as the child being active there, so asking about
    everyone every night would make each child look active in its list of users.
    """
    due = now + timedelta(days=min(_MAX_DAYS_BETWEEN_CHECKS, max(retention_days, 1)))
    if oldest is not None:
        expires = datetime.fromtimestamp(oldest, timezone.utc) + timedelta(
            days=retention_days
        )
        due = min(due, expires)
    db.execute_write(
        "INSERT INTO chat_page_checks (owui_user_id, due_at) VALUES (?, ?) "
        "ON CONFLICT (owui_user_id) DO UPDATE SET due_at = excluded.due_at",
        (user_id, due.isoformat()),
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)
