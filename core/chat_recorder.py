"""Saves a child's chats for their parent to read.

The proxy that Open WebUI talks to (api/routes/ollama_proxy/chat.py) hands over
each turn once the child has their reply. This module picks the child's session,
keeps one conversation per session, and writes through ConversationStore, which
encrypts the text and indexes it for search. Retention and deletion act on those
same tables. The caller checks consent first: nothing here runs for a child whose
parent has not agreed.

CHATS THE PARENT MUST NOT SEE. A child who reports harm by someone at home could be
put in danger if that person read it. Such a turn is not saved, what was saved
earlier in the same chat is removed (the lead-in gives it away), and the rest of
that chat is never saved. The caller decides which turns these are. While it is only
unknown who did it, the same goes until it is known (``hold_chat``).

WHEN SAVING FAILS the child still gets the answer, because a crisis reply must not
depend on a database write. The save is tried once more, then logged and recorded
for the operator, who is alerted at once if a safety check had acted on the turn.
Safety incidents are written separately (safety/incident_logger). A chat that could not
be removed is tried again for hours, and nothing more of it is saved meanwhile.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.session_manager import Session, session_manager
from safety import topic_notes
from storage.conversation_store import conversation_store
from utils.logger import get_logger
from utils.page_requests import is_page_request
from utils.try_again import try_again

logger = get_logger(__name__)

# In every data export, the same for every family. Saying it only where a chat was left
# out would tell the parent that there is one.
EXPORT_NOTE = (
    "This file has the chats that snflwr.ai saved for you. It may not be complete. "
    "snflwr.ai may leave out a chat when showing it could put a child at risk. This "
    "note is in every export and does not mean that it happened here."
)


@dataclass(frozen=True)
class ChatTurn:
    """What the child wrote and what they were then shown."""

    profile_id: str
    chat_key: str  # from chat_key()
    turn_key: str  # from turn_key()
    question: str
    reply: str
    model: Optional[str] = None
    reply_tokens: Optional[int] = None
    question_filtered: bool = False  # a safety check stopped the message
    reply_filtered: bool = False  # a safety check replaced the reply
    # False for a turn refused by the daily limit, which uses no tutoring time.
    counts: bool = True
    # The session to save into. By default the child's current one.
    session_id: Optional[str] = None
    asked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    reply_id: str = field(default_factory=lambda: secrets.token_hex(16))

    @property
    def is_page_request(self) -> bool:
        return is_page_request(self.question)


def chat_key(profile_id: str, chat_id: Optional[str], messages: List[Any]) -> str:
    """Identify one chat on the page. Without the page's own id for it, the child's
    first message stands in, which every later request in that chat repeats."""
    name = chat_id or json.dumps(_written(messages)[:1], default=str)
    return _hash(f"{profile_id}\0{name}")


def turn_key(messages: List[Any]) -> str:
    """Identify a turn by everything the child has written in the chat.

    Asking for another answer resends exactly the same messages, so the question is
    stored once in a session. Typing the same words again adds one.
    """
    return _hash(json.dumps(_written(messages), default=str))


def _written(messages: List[Any]) -> List[Any]:
    return [
        [m.get("content"), m.get("images")]
        for m in messages
        if isinstance(m, dict) and m.get("role") == "user"
    ]


def _is_late(turn: ChatTurn) -> bool:
    """Was this written long ago, and only checked now (safety/unchecked.py)?"""
    return datetime.now(timezone.utc) - turn.asked_at > session_manager.idle_after


def _hash(text: str) -> str:
    return conversation_store.encryption.hmac_token(text)[:32]


class ChatRecorder:
    def __init__(self) -> None:
        self._unfinished: Set["asyncio.Future[Any]"] = set()
        # Chats that a database fault kept on the parent's page: the child, the session and
        # the message that the chat waits for, or None when it is withheld for good.
        self._to_remove: Dict[str, Tuple[str, Optional[str], Optional[str]]] = {}

    # -- public API --------------------------------------------------------

    def in_background(self, save: Callable[..., Any], *args: Any) -> None:
        """Run one of the methods below in a thread. Call it from the event loop."""
        work = asyncio.get_running_loop().run_in_executor(None, save, *args)
        self._unfinished.add(work)
        work.add_done_callback(self._unfinished.discard)

    async def finish(self, timeout: float) -> None:
        """Wait for what runs in the background, before the database closes.

        Call it once the disclosure queue has stopped: its last verdicts start saves,
        and may remove a chat that the parent must not see.
        """
        await asyncio.sleep(0)  # the verdicts' callbacks run now
        for key in list(self._to_remove):
            self.in_background(self._finish_removal, key)
        if not self._unfinished:
            return
        _, left = await asyncio.wait(set(self._unfinished), timeout=timeout)
        if left:
            logger.error("Stopping before %d chat(s) were saved or removed", len(left))

    def save_turn(self, turn: ChatTurn) -> bool:
        """Save a turn. Never raises. Returns False if it could not be saved."""
        return self._attempt(
            lambda: self._store(turn),
            alert=turn.question_filtered or turn.reply_filtered,
        )

    def withhold_chat(
        self, profile_id: str, key: str, session_id: Optional[str] = None
    ) -> bool:
        """Remove a chat from what the parent can see, for good. Never raises.

        ``session_id`` names a session that was started for this chat. It goes too if
        nothing else is in it.
        """
        return self._keep_out(key, (profile_id, session_id, None))

    def hold_chat(
        self,
        profile_id: str,
        key: str,
        message_id: str,
        session_id: Optional[str] = None,
    ) -> bool:
        """Do the same until ``release_chat`` is called for this message."""
        return self._keep_out(key, (profile_id, session_id, message_id))

    def release_chat(self, key: str, message_id: str) -> None:
        """The chat waits for this message no longer. Raises if that can't be stored.

        It stays withheld for good, or while another message still holds it. What was
        removed doesn't come back. What is written from now on is saved again.
        """
        waiting = self._to_remove.get(key)
        if waiting is not None and waiting[2] == message_id:
            self._to_remove.pop(key, None)
        db = conversation_store.db
        with db.all_or_nothing():
            db.execute_write(
                "DELETE FROM chats_on_hold WHERE message_id = ?", (message_id,)
            )
            db.execute_write(
                "DELETE FROM withheld_chats WHERE chat_key = ? AND NOT for_good "
                "AND NOT EXISTS (SELECT 1 FROM chats_on_hold WHERE chat_key = ?)",
                (key, key),
            )

    def _keep_out(
        self, key: str, chat: Tuple[str, Optional[str], Optional[str]]
    ) -> bool:
        # Reported like any other failed save: at home the operator is the parent.
        if self._attempt(lambda: self._withhold(key, *chat), alert=False):
            self._to_remove.pop(key, None)
            return True
        waiting = self._to_remove.get(key)
        if waiting is None:
            self._to_remove[key] = chat
        elif waiting[2] != chat[2]:
            # For good, because only one message can be kept here.
            self._to_remove[key] = (*chat[:2], None)
        if waiting is None:
            try_again(lambda _tried: self._finish_removal(key))
        return False

    def discard_empty_session(self, profile_id: str, session_id: str) -> bool:
        """Delete a session in which nothing is saved. Never raises."""
        return self._attempt(
            lambda: self._remove(profile_id, None, session_id), alert=False
        )

    def is_withheld(self, key: str) -> bool:
        """Raises if the database cannot be read."""
        if key in self._to_remove:
            self._finish_removal(key)
            return True
        return bool(
            conversation_store.db.execute_query(
                "SELECT 1 FROM withheld_chats WHERE chat_key = ? "
                "UNION ALL SELECT 1 FROM chats_on_hold WHERE chat_key = ?",
                (key, key),
            )
        )

    def is_withheld_for_good(self, key: str) -> bool:
        """Not only until it is known who did it. Raises if the database can't be read."""
        waiting = self._to_remove.get(key)
        return (waiting is not None and waiting[2] is None) or bool(
            conversation_store.db.execute_query(
                "SELECT 1 FROM withheld_chats WHERE chat_key = ? AND for_good", (key,)
            )
        )

    def is_held_by_another(self, key: str, message_id: str) -> bool:
        """Is the chat withheld for more than this message? Raises like the others."""
        waiting = self._to_remove.get(key)
        if waiting is not None and waiting[2] != message_id:
            return True
        return self.is_withheld_for_good(key) or bool(
            conversation_store.db.execute_query(
                "SELECT 1 FROM chats_on_hold WHERE chat_key = ? AND message_id <> ?",
                (key, message_id),
            )
        )

    def _finish_removal(self, key: str) -> bool:
        """Try once more to remove a chat. True when nothing is left to do."""
        chat = self._to_remove.get(key)
        if chat is None:
            return True
        try:
            self._withhold(key, *chat)
        except Exception as exc:  # noqa: BLE001 - it is tried again later
            logger.warning("Could not save a chat turn yet: %s", type(exc).__name__)
            return False
        if self._to_remove.get(key) == chat:  # and not withheld for good meanwhile
            self._to_remove.pop(key, None)
        return key not in self._to_remove

    # -- storage -----------------------------------------------------------

    def _store(self, turn: ChatTurn) -> None:
        if self.is_withheld(turn.chat_key):
            return
        # Not get_profile(), which can answer from its cache for a deleted child.
        child = conversation_store.db.execute_query(
            "SELECT parent_id FROM child_profiles WHERE profile_id = ?",
            (turn.profile_id,),
        )
        if not child:
            return  # deleted while the tutor was answering: keep nothing
        session = self._session(turn, child[0]["parent_id"])
        conversation_id = self._conversation(session, turn.profile_id)

        stored = conversation_store.add_message(
            conversation_id=conversation_id,
            # Kept, so that nobody can hide a message by writing it like one of the
            # page's requests, but not presented as the child's question.
            role="system" if turn.is_page_request else "user",
            content=turn.question,
            safety_filtered=turn.question_filtered,
            # Another answer to the same question is saved below it. After a break it
            # goes into a new session, and there the question is needed again.
            message_id=f"{turn.chat_key}-{_hash(turn.turn_key + session.session_id)}",
            timestamp=turn.asked_at,
        )
        if stored is not None and not turn.is_page_request:
            self._count_questions(session.session_id, turn.profile_id, 1)
        if turn.reply:
            conversation_store.add_message(
                conversation_id=conversation_id,
                role="assistant",
                content=turn.reply,
                model_used=turn.model,
                tokens_used=turn.reply_tokens,
                safety_filtered=turn.reply_filtered,
                message_id=f"{turn.chat_key}-{turn.reply_id}",
                # Messages are shown in order of time. A child can ask again before
                # a slow answer is saved, and each answer belongs under its question.
                timestamp=turn.asked_at + timedelta(microseconds=1),
            )
        if _is_late(turn):
            session_manager.include(session, turn.asked_at)
            self._put_in_time(conversation_id, turn.profile_id)
        elif turn.counts:
            session_manager.record_activity(session)
        if self.is_withheld(turn.chat_key):
            # Withheld by another turn of the same chat while this one was saving.
            self._remove(turn.profile_id, turn.chat_key, None)

    def _session(self, turn: ChatTurn, parent_id: Optional[str]) -> Session:
        if _is_late(turn):
            # Today's session would show the parent a chat at a time when there was none.
            session = session_manager.session_at(turn.profile_id, turn.asked_at)
            if session is None:
                session = session_manager.add_past_session(
                    turn.profile_id, parent_id, turn.asked_at
                )
                self._profiles().increment_session_count(turn.profile_id)
            return session
        session = None
        if turn.session_id:
            session = session_manager.get_session(turn.session_id)
            if session and session.profile_id != turn.profile_id:
                session = None  # another child's: never mix two children's chats
        session = session or session_manager.get_active_session(turn.profile_id)
        if not turn.counts:
            # Refused by the daily limit: belongs with today's tutoring, and must
            # not start a session of its own.
            recent = session_manager.get_profile_sessions(turn.profile_id, limit=1)
            session = session or (recent[0] if recent else None)
        elif session and session_manager.end_if_timed_out(session.session_id):
            session = None
        if session:
            return session
        session = session_manager.create_session(
            profile_id=turn.profile_id,
            parent_id=parent_id,
            session_type="student",
            # That count would hide chats from parents, not limit them. The daily
            # time limit is what stops a child.
            enforce_daily_count=False,
        )
        self._profiles().increment_session_count(turn.profile_id)
        return session

    @staticmethod
    def _conversation(session: Session, profile_id: str) -> str:
        rows = conversation_store.db.execute_query(
            "SELECT conversation_id FROM conversations WHERE session_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (session.session_id,),
        )
        if rows:
            return rows[0]["conversation_id"]
        return conversation_store.create_conversation(
            session_id=session.session_id, profile_id=profile_id
        ).conversation_id

    def _put_in_time(self, conversation_id: str, profile_id: str) -> None:
        """A turn that is saved long after it was written is no sign of use now."""
        db = conversation_store.db
        db.execute_write(
            "UPDATE conversations SET updated_at = (SELECT MAX(timestamp) "
            "FROM messages WHERE conversation_id = ?) WHERE conversation_id = ?",
            (conversation_id, conversation_id),
        )
        self._set_last_active(profile_id)

    def _set_last_active(self, profile_id: str) -> None:
        conversation_store.db.execute_write(
            "UPDATE child_profiles SET last_active = "
            "(SELECT MAX(updated_at) FROM conversations WHERE profile_id = ?) "
            "WHERE profile_id = ?",
            (profile_id, profile_id),
        )
        self._profiles().invalidate_profile_cache(profile_id)

    def _count_questions(self, session_id: str, profile_id: str, change: int) -> None:
        conversation_store.db.execute_write(
            "UPDATE sessions SET questions_asked = COALESCE(questions_asked, 0) + ? "
            "WHERE session_id = ?",
            (change, session_id),
        )
        if not self._profiles().increment_question_count(profile_id, change):
            raise ChatNotSaved("The questions of a child could not be counted")

    def _withhold(
        self,
        key: str,
        profile_id: str,
        session_id: Optional[str],
        message_id: Optional[str],
    ) -> None:
        db = conversation_store.db
        if message_id is None:
            db.execute_write(
                "INSERT INTO withheld_chats (chat_key, profile_id, for_good) "
                "VALUES (?, ?, TRUE) "
                "ON CONFLICT (chat_key) DO UPDATE SET for_good = TRUE",
                (key, profile_id),
            )
        else:
            with db.all_or_nothing():
                db.execute_write(
                    "INSERT INTO chats_on_hold (message_id, chat_key, profile_id) "
                    "VALUES (?, ?, ?) ON CONFLICT (message_id) DO NOTHING",
                    (message_id, key, profile_id),
                )
                db.execute_write(
                    "INSERT INTO withheld_chats (chat_key, profile_id, for_good) "
                    "VALUES (?, ?, FALSE) ON CONFLICT (chat_key) DO NOTHING",
                    (key, profile_id),
                )
        # Nor does a note about something that this child asked go out now.
        topic_notes.stop(db, profile_id)
        # Committed before the chat is removed: a turn that is being saved meanwhile
        # looks for it at the end, and then removes itself.
        self._remove(profile_id, key, session_id)

    def _remove(
        self, profile_id: str, key: Optional[str], session_id: Optional[str]
    ) -> None:
        """Delete a chat, and a session that is empty without it.

        In one transaction. If only the messages were gone, trying again would find
        nothing to do, and the counts would show the parent that something is missing.
        """
        db = conversation_store.db
        with db.all_or_nothing():
            # One removal at a time for each child, so that each sees what is left.
            db.execute_write(
                "UPDATE child_profiles SET last_active = last_active "
                "WHERE profile_id = ?",
                (profile_id,),
            )
            if key:
                self._delete_messages(profile_id, key)
            if session_id:
                self._delete_if_empty(session_id, profile_id)
        self._profiles().invalidate_profile_cache(profile_id)

    def _delete_messages(self, profile_id: str, key: str) -> None:
        """Delete a chat's messages and every trace of them in counts and times."""
        db = conversation_store.db
        rows = db.execute_query(
            "SELECT m.message_id, m.role, c.conversation_id, c.session_id "
            "FROM messages m JOIN conversations c "
            "ON c.conversation_id = m.conversation_id "
            "WHERE c.profile_id = ? AND m.message_id LIKE ?",
            (profile_id, f"{key}-%"),
        )
        conversations = {r["conversation_id"]: r["session_id"] for r in rows}
        for row in rows:
            # The search index goes with the message (ON DELETE CASCADE).
            deleted = db.execute_write(
                "DELETE FROM messages WHERE message_id = ?", (row["message_id"],)
            )
            # Not counted twice when two threads remove the same chat at once.
            if deleted and row["role"] == "user":
                self._count_questions(row["session_id"], profile_id, -1)
        for conversation_id, session_id in conversations.items():
            (left,) = db.execute_query(
                "SELECT COUNT(*) AS n, MIN(timestamp) AS first, "
                "MAX(timestamp) AS last FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            )
            if left["n"]:
                # A long session around one short question would show that something
                # is missing, so both now span what is left.
                db.execute_write(
                    "UPDATE conversations SET message_count = ?, updated_at = ?, "
                    "created_at = CASE WHEN created_at < ? THEN ? ELSE created_at END "
                    "WHERE conversation_id = ?",
                    (
                        left["n"],
                        left["last"],
                        left["first"],
                        left["first"],
                        conversation_id,
                    ),
                )
                session_manager.set_span(session_id, left["first"], left["last"])
            else:
                self._delete_if_empty(session_id, profile_id)
        if conversations:
            self._set_last_active(profile_id)

    def _delete_if_empty(self, session_id: str, profile_id: str) -> None:
        """Delete a session in which nothing is saved, with its conversation."""
        if conversation_store.db.execute_write(
            "DELETE FROM sessions WHERE session_id = ? AND profile_id = ? "
            "AND NOT EXISTS (SELECT 1 FROM messages m JOIN conversations c "
            "ON c.conversation_id = m.conversation_id WHERE c.session_id = ?)",
            (session_id, profile_id, session_id),
        ):
            if not self._profiles().increment_session_count(profile_id, -1):
                raise ChatNotSaved("The sessions of a child could not be counted")

    @staticmethod
    def _profiles():
        from core.authentication import auth_manager
        from core.profile_manager import ProfileManager

        return ProfileManager(auth_manager.db)

    # -- failures ----------------------------------------------------------

    def _attempt(self, action, *, alert: bool) -> bool:
        try:
            action()
            return True
        except Exception as exc:  # noqa: BLE001 - a dropped connection, a busy file
            logger.warning("Could not save a chat turn, trying again: %s", type(exc))
        try:
            action()
            return True
        except Exception as exc:  # noqa: BLE001 - the child has the answer
            self._report(exc, alert=alert)
            return False

    @staticmethod
    def _report(exc: Exception, *, alert: bool) -> None:
        """Tell the operator. Never includes what the child wrote.

        Nor the stack trace, which would tell a removal from a save: at home the
        operator is the parent.
        """
        failure = ChatNotSaved(f"The database refused a chat turn ({_reason(exc)})")
        logger.error("A chat turn could not be saved for the parent: %s", failure)
        try:
            from utils.error_tracking import error_tracker

            # "critical" alerts on the first occurrence, "error" on repetition.
            error_tracker.capture_exception(
                failure,
                severity="critical" if alert else "error",
                context={"operation": "save_chat_turn"},
            )
        except Exception as report_exc:  # noqa: BLE001
            logger.error("Could not record the failed chat save: %s", report_exc)


class ChatNotSaved(Exception):
    """A chat turn is missing from what the parent sees, or was not removed from it."""


def _reason(exc: Exception) -> str:
    """The type and the first line, without the tables that a removal writes to."""
    reason = f"{type(exc).__name__}: {(str(exc).splitlines() or [''])[0]}"
    for table in ("withheld_chats", "chats_on_hold", "planned_topic_notes"):
        reason = reason.replace(table, "chats")
    return reason


chat_recorder = ChatRecorder()
