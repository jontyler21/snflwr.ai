"""Keeps a child who still needs a parent's consent out of the chat page.

The tutor doesn't answer a child under 13 without consent (core/coppa_gate.py). But Open
WebUI, the chat page, saves a message before it asks for an answer, so such a child must
not be able to write there at all. New logins are made only after consent
(api/routes/chat_login.py). An account that exists already, because the child's age was
corrected or because it was made by an earlier version, is handled here:

* It is CLOSED: Open WebUI's role "pending" ends its access at once, on every device. The
  child sees a page that says whom to ask, with the help lines (scripts/owui_connect.py).
* What was written there WITHOUT CONSENT is deleted. That is every chat, when the tutor
  never answered this child. When it did, the chats are from a time when it was allowed,
  and they stay until the parent decides or the wait for consent ends (core/retention.py).
* It is OPENED again as soon as consent is there, or the age is corrected to 13 or more.

A row in closed_chat_logins has one of these states:

    found     the chat page was not asked about the account yet
    closing   it is open, and we are about to close it
    closed    we closed it, so we open it again
    not_ours  somebody else had closed it, so it stays as it is

A thread of the API (api/closed_logins_worker.py) calls ``update`` twice a minute. That
costs one look at the database unless there is something to do.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from core.chat_page_copy import ChatPage, ChatPageError, ChatPageUnavailable
from core.child_deletion import WAITS_FOR_CONSENT
from core.coppa_gate import NEEDS_CONSENT
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

FOUND, CLOSING, CLOSED, NOT_OURS = "found", "closing", "closed", "not_ours"

_OPEN, _SHUT = "user", "pending"  # Open WebUI's words for the two roles

# An adult can have a profile for the account they sign in with. That account is theirs.
_A_CHILDS_ACCOUNT = "COALESCE(owui_user_id, '') <> '' AND owui_user_id <> parent_id"


def update(
    db: Any,
    *,
    check_all: bool = False,
    still_working: Callable[[], None] = lambda: None,
) -> None:
    """Close and open accounts until the chat page agrees with the consents.

    ``check_all`` also looks at accounts that are closed already, because an
    administrator or a restored backup can open one. ``still_working`` is called before
    each account.

    Raises ChatPageUnavailable when the chat page can't be reached. What went wrong with
    one account is kept in its row and doesn't stop the others.
    """
    _forget_unlinked(db)
    known = _known(db)
    waiting = _waiting(db)
    to_close = [
        user_id
        for user_id in waiting
        if check_all or known.get(user_id) not in (CLOSED, NOT_OURS)
    ]
    to_open = [user_id for user_id in known if user_id not in waiting]
    if not to_close and not to_open:
        return
    with ChatPage(db) as chat_page:
        for user_id, change in [(u, _close) for u in to_close] + [
            (u, _open) for u in to_open
        ]:
            still_working()
            try:
                change(db, chat_page, user_id, known.get(user_id))
            except ChatPageError as exc:
                _failed(db, user_id, str(exc))
                if isinstance(exc, ChatPageUnavailable):
                    raise  # the others would fail too
            except (AttributeError, KeyError, TypeError, ValueError):
                logger.exception("Unexpected answer from the chat page")
                _failed(db, user_id, "The chat page gave an unexpected answer.")


def overdue(db: Any, longer_than: timedelta) -> List[Dict[str, Any]]:
    """Accounts that should be closed for ``longer_than`` and are not."""
    rows = db.execute_query(
        "SELECT owui_user_id, since, last_error FROM closed_chat_logins "
        "WHERE state IN (?, ?) AND since < ? ORDER BY since",
        (FOUND, CLOSING, (_now() - longer_than).isoformat()),
    )
    return [dict(row) for row in rows]


def _waiting(db: Any) -> List[str]:
    rows = db.execute_query(
        "SELECT DISTINCT owui_user_id FROM child_profiles "
        f"WHERE {_A_CHILDS_ACCOUNT} AND {NEEDS_CONSENT}"  # nosec B608 - fixed text
    )
    return [row["owui_user_id"] for row in rows]


def _known(db: Any) -> Dict[str, str]:
    rows = db.execute_query("SELECT owui_user_id, state FROM closed_chat_logins")
    return {row["owui_user_id"]: row["state"] for row in rows}


def _forget_unlinked(db: Any) -> None:
    """The profile is deleted, and core/chat_page_copy.py deletes the account."""
    db.execute_write(
        "DELETE FROM closed_chat_logins WHERE owui_user_id NOT IN (SELECT owui_user_id "
        "FROM child_profiles WHERE owui_user_id IS NOT NULL)"
    )


def _close(db: Any, chat_page: ChatPage, user_id: str, state: Optional[str]) -> None:
    if state is None:
        state = FOUND
        db.execute_write(
            "INSERT INTO closed_chat_logins (owui_user_id, state, since) "
            "VALUES (?, ?, ?) ON CONFLICT (owui_user_id) DO NOTHING",
            (user_id, FOUND, _now().isoformat()),
        )
    role = chat_page.account(user_id).get("role")
    if role == "admin":
        raise ChatPageError(
            "A child who needs a parent's consent is an administrator of the chat page. "
            'Follow "If a student became an administrator" in '
            "docs/guides/ADMIN_BOOTSTRAP.md."
        )
    if role != _OPEN:
        # Also when the account is gone. ``closing`` means that we closed it and were
        # stopped before we could write that down.
        if state in (FOUND, CLOSING):
            _set_state(db, user_id, CLOSED if state == CLOSING else NOT_OURS)
        return
    _set_state(db, user_id, CLOSING)
    if _only_unanswered_chats(db, user_id):
        try:
            chat_page.empty_account(user_id)
        except ChatPageError as exc:
            # Closing matters more. The chats go with the account when the wait for
            # consent ends.
            logger.warning(
                "Chats written without consent are still in the chat page for %r: %s",
                sanitize_log_value(user_id),
                exc,
            )
    if user_id not in _waiting(db):
        return  # consent came in the meantime: the next run opens it
    chat_page.set_role(user_id, _SHUT)
    _set_state(db, user_id, CLOSED)
    logger.info(
        "Closed a chat login until a parent consents (%r)", sanitize_log_value(user_id)
    )


def _open(db: Any, chat_page: ChatPage, user_id: str, state: Optional[str]) -> None:
    if state in (CLOSING, CLOSED):
        if chat_page.account(user_id).get("role") == _SHUT:
            chat_page.set_role(user_id, _OPEN)
            logger.info(
                "Opened a chat login after consent (%r)", sanitize_log_value(user_id)
            )
    db.execute_write(
        "DELETE FROM closed_chat_logins WHERE owui_user_id = ?", (user_id,)
    )


def _only_unanswered_chats(db: Any, user_id: str) -> bool:
    """Whether nothing in the account can be from a time when the child could chat.

    snflwr.ai keeps a copy of each chat with an answer, and a record of each message
    that was reported. Both exist only for a child who was let through to the tutor.
    """
    profiles = db.execute_query(
        f"SELECT profile_id, CASE WHEN {WAITS_FOR_CONSENT} "  # nosec B608 - fixed text
        "THEN 1 ELSE 0 END AS never_consented FROM child_profiles "
        "WHERE owui_user_id = ?",
        (user_id,),
    )
    if not profiles or not all(row["never_consented"] for row in profiles):
        return False
    return not any(
        db.execute_query(
            f"SELECT 1 FROM {table} WHERE profile_id = ? LIMIT 1",  # nosec B608
            (row["profile_id"],),
        )
        for row in profiles
        for table in ("conversations", "safety_incidents")
    )


def _set_state(db: Any, user_id: str, state: str) -> None:
    db.execute_write(
        "UPDATE closed_chat_logins SET state = ?, last_error = NULL "
        "WHERE owui_user_id = ?",
        (state, user_id),
    )


def _failed(db: Any, user_id: str, error: str) -> None:
    db.execute_write(
        "UPDATE closed_chat_logins SET last_error = ? WHERE owui_user_id = ?",
        (error, user_id),
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)
