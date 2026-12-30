"""Check a child's message again until the model has answered, also after a restart.

The full safety check (safety/disclosure_queue.py) gives each message a limited time,
because a child is waiting. When the machine is busy or the model is down, that time ends
without an answer. What the word patterns found is filed then, and the message stays in
``messages_to_check`` until the model has read it. What adults are told follows the same
rules as always (safety/turn_report.py), only later.

* **Every message is written down when its check begins**, and removed once the check has
  answered. A process that is killed loses nothing, and a row says nothing about a child.
* **New messages go first.** One process of all checks one old message at a time, and lets
  new ones pass before each question to the model. While children keep writing, it still asks
  a question every ``_PATIENCE_S``, so that nothing waits for ever.
* **Only what is open is asked again.** When harm was found and the question of who did it
  got no answer, the chat is kept from the parent until that is known. If it was nobody at
  home, they get the usual report then.
* **Nothing on the parent's pages says that a message waits.** A message that may be about
  the child's own life is not saved for the parent before the check has read it. That goes
  for every such message, whatever is in it.
* **A deleted child or a missing consent ends it.** The row goes with the profile. Without
  a parent's consent the message is not read and nobody is told. Chats that an
  administrator has deleted don't come back, and the message is still checked.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence
from weakref import WeakSet

from config import safety_config
from core.chat_recorder import ChatTurn, chat_recorder
from core.child_deletion import WAITS_FOR_CONSENT
from core.session_manager import session_manager
from safety.disclosure_health import DisclosureCheckHealth, disclosure_check_health
from safety.disclosure_semantic import (
    DisclosureClassifierUnavailable,
    UnreadableAnswer,
    Verdict,
    classify_disclosure,
)
from safety.turn_report import TurnReport
from storage.conversation_store import conversation_store
from utils import once
from utils.logger import get_logger
from utils.try_again import try_again

logger = get_logger(__name__)

Generate = Callable[[str], Awaitable[str]]

# How often each process looks for messages that wait.
LOOK_EVERY_S = 10.0
# Until then the process that answers the child has the message to itself. Longer than an
# answer takes, for a process that was killed before it could give the message up.
_ANSWER_TAKES = timedelta(minutes=10)
# A message this young that nobody has given up is being checked for a child who waits.
_NEW_FOR = timedelta(seconds=60)
# How long one question lets new messages pass, and how often it looks.
_PATIENCE_S = 30.0
_LOOK_AGAIN_S = 1.0
# Nobody waits for this answer, so it may take long. A call that hangs has to end.
_QUESTION_TIMEOUT_S = 300.0
# How long another report of the chat may still be open (safety/undecided.py).
_CHAT_OPEN_S = 120.0
# A process that checks a message has it for this long, from each question on.
_TAKEN_FOR = timedelta(seconds=2 * (_PATIENCE_S + _QUESTION_TIMEOUT_S))
# After a try without an answer: a minute, two, four and so on.
_FIRST_WAIT = timedelta(minutes=1)
_LONGEST_WAIT = timedelta(hours=1)
# When the model answers, and its answer to this message can't be read. It may say the same
# again, and something else after an update.
_LONGEST_WAIT_UNREADABLE = timedelta(days=1)

_TURN = "check-messages-again"
_CLEAN_UP = "check-messages-again:clean-up"
_ONCE_A_DAY = 24 * 3600

# One thread, so that what is written about a message stays in order.
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="messages-to-check")
_with_us: "WeakSet[KeptMessage]" = WeakSet()


# --- while the child is being answered --------------------------------------------------


class KeptMessage:
    """One message, from the start of its check until the check has answered.

    Uses the lock of its report, which calls ``_changed`` while holding it.
    """

    def __init__(self, report: TurnReport, profile_id: str, before: Sequence[str]):
        self._report = report
        self._before = list(before)
        self._profile_id = profile_id
        self._id = secrets.token_hex(16)
        self._db = conversation_store.db
        self._written_at = _now()
        self._turn: Optional[ChatTurn] = None
        self._turn_over = False
        self._given_up = False
        self._stored = False
        self._gone = False
        self._to_write = False
        self._held = False  # the chat, until this message has its answer

    def begin(self) -> None:
        self._report.message_id = self._id
        self._report.when_changed = self._changed
        _with_us.add(self)
        self._changed()

    def give_up(self) -> None:
        """The queue is done with this message and has no answer. It is checked again."""
        with self._report.lock:
            self._given_up = True
            self._changed()

    def turn_over(self, turn: Optional[ChatTurn] = None) -> bool:
        """The child has the reply. True when ``turn`` is saved later, from here.

        That is so while the check has not answered and the parent has to wait for it.
        """
        with self._report.lock:
            self._turn_over = True
            if turn is not None and self._report.waits_for_check:
                self._turn = turn
            self._changed()
            return turn is not None and self._turn is turn

    def _changed(self) -> None:
        with self._report.lock:
            if not self._to_write:  # else what is about to be written has this too
                self._to_write = True
                _writer.submit(self._write)

    def _write(self) -> None:
        try:
            self._write_now()
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.warning(
                "could not keep a message for its check yet (%s)", type(exc).__name__
            )
            try_again(self._write_again)

    def _write_again(self, _tried: int) -> bool:
        _writer.submit(self._write_now).result()
        return True

    def _write_now(self) -> None:
        with self._report.lock:
            self._to_write = False
            if self._gone:
                return
            answered, turn = self._report.checked, self._turn
            hold = self._report.on_hold and not self._held
            left = self._turn_over and self._given_up
            content: Dict[str, Any] = (
                {} if answered else {"report": self._report.state()}
            )
            if self._before and not answered:
                content["before"] = self._before
            if turn is not None and not answered:
                content["turn"] = _packed(turn)
        if answered:
            if self._held:
                _end_hold(self._profile_id, self._id, self._report)
            _save(self._db, self._id, self._report, turn)
            _delete(self._db, self._id)
            self._gone = True
            return
        if hold:
            _hold_chat(self._profile_id, self._id, self._report)
            self._held = True
        due = _now() if left else self._written_at + _ANSWER_TAKES
        sealed = conversation_store.encryption.encrypt_dict(content)
        if self._stored:
            # Not once somebody else has it.
            self._db.execute_write(
                "UPDATE messages_to_check SET content = ?, due_at = ? "
                "WHERE message_id = ? AND tries = 0",
                (sealed, due.isoformat(), self._id),
            )
            return
        # A child who was deleted meanwhile has no row, and gets none.
        self._gone = not self._db.execute_write(
            "INSERT INTO messages_to_check "
            "(message_id, profile_id, written_at, due_at, content) "
            "SELECT ?, profile_id, ?, ?, ? FROM child_profiles WHERE profile_id = ?",
            (
                self._id,
                self._written_at.isoformat(),
                due.isoformat(),
                sealed,
                self._profile_id,
            ),
        )
        self._stored = not self._gone


def keep(
    report: TurnReport, profile_id: Optional[str], before: Sequence[str] = ()
) -> Optional[KeptMessage]:
    """Keep a message until its check has answered. None when nobody could be told.

    ``before``: what the child told shortly before, which the check reads together with it.
    """
    if not profile_id:
        return None
    message = KeptMessage(report, profile_id, before)
    message.begin()
    return message


async def finish(timeout: float) -> None:
    """Leave what this process still has to the next one that looks. For the shutdown."""
    for message in list(_with_us):
        message.give_up()
        message.turn_over()
    if not await asyncio.to_thread(flush, timeout):
        logger.error("Stopping before every message was kept for its check")


def flush(timeout: float = 10.0) -> bool:
    """Wait for what is being written. False when it takes too long."""
    try:
        _writer.submit(lambda: None).result(timeout)
        return True
    except TimeoutError:
        return False


# --- afterwards --------------------------------------------------------------------------


@dataclass
class _Row:
    message_id: str
    profile_id: str
    tries: int
    content: str
    gone: bool = False


async def keep_checking(
    generate: Generate, health: DisclosureCheckHealth = disclosure_check_health
) -> None:
    """Background task: check what waits, until the server stops."""
    while True:
        await asyncio.sleep(LOOK_EVERY_S)
        try:
            await asyncio.to_thread(_delete_expired)
            await check_waiting(generate, health)
        except Exception as exc:  # noqa: BLE001 - the next round tries again
            logger.warning("could not check messages again (%s)", type(exc).__name__)


async def check_waiting(
    generate: Generate, health: DisclosureCheckHealth = disclosure_check_health
) -> None:
    """Check the messages that are due, one after the other.

    Ends when the model doesn't answer: it may be down, and asking it at once for
    every message that waits would not help it.
    """
    if not await asyncio.to_thread(_is_any_due):
        return
    if not await asyncio.to_thread(once.claim, _TURN, _TAKEN_FOR.total_seconds()):
        return
    try:
        while (row := await asyncio.to_thread(_take)) is not None:
            if not await _check(row, generate, health):
                break
    finally:
        once.release(_TURN)


async def _check(row: _Row, generate: Generate, health: DisclosureCheckHealth) -> bool:
    """Check one message and act on the answer. False when the model may be down."""

    async def ask(prompt: str) -> str:
        await let_new_ones_pass()
        if not await asyncio.to_thread(_keep_hold_of, row):
            row.gone = True
            raise LookupError("the message was deleted")
        return await asyncio.wait_for(generate(prompt), _QUESTION_TIMEOUT_S)

    kept: Dict[str, Any] = {}
    report: Optional[TurnReport] = None
    try:
        kept = json.loads(conversation_store.encryption.decrypt_string(row.content))
        report = TurnReport.restored(kept["report"], row.profile_id, row.message_id)
        verdict = await classify_disclosure(
            report.child_text,
            ask,
            report.hear,
            report.heard,
            before=kept.get("before") or (),
            child_waits=lambda: False,
        )
        health.turn_checked()
        await _wait_for_its_chat(report, verdict)
        # The child may have been deleted, or the consent withdrawn, while it was read.
        if not await asyncio.to_thread(_keep_hold_of, row):
            return True
        # Not in a thread, because open dashboards are told through this loop.
        report.settle(verdict)
        turn = _unpacked(kept["turn"]) if kept.get("turn") else None
        await asyncio.to_thread(_act_on, row, report, turn)
        return True
    except asyncio.CancelledError:
        _writer.submit(_put_back, row, timedelta(0))
        raise
    except UnreadableAnswer as exc:
        logger.warning("a message still waits for its check (%s)", exc.reason)
        await _keep_what_was_heard(row, report, kept)
        wait = _wait_after(row.tries, _LONGEST_WAIT_UNREADABLE)
        await asyncio.to_thread(_put_back, row, wait)
        return True
    except DisclosureClassifierUnavailable as exc:
        if row.gone:
            return True
        logger.warning("a message still waits for its check (%s)", exc.reason)
        health.turn_not_checked(exc.reason)
        await _keep_what_was_heard(row, report, kept)
    except Exception as exc:  # noqa: BLE001 - the others must not wait for this one
        logger.error("a message could not be checked again (%s)", type(exc).__name__)
    await asyncio.to_thread(_put_back, row, _wait_after(row.tries))
    return False


async def _keep_what_was_heard(
    row: _Row, report: Optional[TurnReport], kept: Dict[str, Any]
) -> None:
    """Harm was found just now, and there was no answer to who did it.

    The adults who can be told whoever it was are told now.
    """
    if report is None or report.heard is None or kept["report"]["heard"] is not None:
        return
    report.settle(None)

    def store() -> None:
        if report.on_hold:
            _hold_chat(row.profile_id, row.message_id, report)
        kept["report"] = report.state()
        conversation_store.db.execute_write(
            "UPDATE messages_to_check SET content = ? WHERE message_id = ?",
            (conversation_store.encryption.encrypt_dict(kept), row.message_id),
        )

    await asyncio.to_thread(store)


def _hold_chat(profile_id: str, message_id: str, report: TurnReport) -> None:
    """Keep the chat from the parent until this message has its answer."""
    if report.chat_key is not None:
        chat_recorder.hold_chat(
            profile_id, report.chat_key, message_id, report.session_id
        )
    report.hold_is_stored()


def _end_hold(profile_id: str, message_id: str, report: TurnReport) -> None:
    """The message has its answer, which says what becomes of its chat."""
    if report.chat_key is None:
        return
    if report.for_good:
        chat_recorder.withhold_chat(profile_id, report.chat_key, report.session_id)
    chat_recorder.release_chat(report.chat_key, message_id)


def _act_on(row: _Row, report: TurnReport, turn: Optional[ChatTurn]) -> None:
    db = conversation_store.db
    try:
        _end_hold(row.profile_id, row.message_id, report)
    except Exception as exc:  # noqa: BLE001 - or the message would be acted on twice
        logger.warning("a chat could not be saved yet (%s)", type(exc).__name__)
        key = str(report.chat_key)
        try_again(lambda _tried: _released(key, row.message_id))
    _save(db, row.message_id, report, turn)

    def delete(_tried: int = 0) -> bool:
        _delete(db, row.message_id)
        return True

    try:
        delete()
    except Exception as exc:  # noqa: BLE001 - or the message would be acted on twice
        logger.warning("a checked message is still kept (%s)", type(exc).__name__)
        try_again(delete)


def _released(chat_key: str, message_id: str) -> bool:
    chat_recorder.release_chat(chat_key, message_id)
    return True


def _save(
    db: Any, message_id: str, report: TurnReport, turn: Optional[ChatTurn]
) -> None:
    """Save a turn that has waited for the check, if the parent may see it."""
    if turn is None or report.withheld:
        return
    kept = db.execute_query(
        "SELECT save_chat FROM messages_to_check WHERE message_id = ?", (message_id,)
    )
    if kept and not kept[0]["save_chat"]:
        return
    words = report.words_to_save(turn.question, turn.reply)
    if words is None:
        return
    if words != turn.question:
        turn = replace(turn, question=words, question_filtered=True)
    chat_recorder.save_turn(turn)


async def let_new_ones_pass() -> None:
    """Wait while a child waits for the check, in any process. Not for ever."""
    until = time.monotonic() + _PATIENCE_S
    while time.monotonic() < until and await asyncio.to_thread(_is_any_new):
        await asyncio.sleep(_LOOK_AGAIN_S)


async def _wait_for_its_chat(report: TurnReport, verdict: Verdict) -> None:
    """Another report of the same chat may still turn out to be about somebody at home."""
    until = time.monotonic() + _CHAT_OPEN_S
    while time.monotonic() < until and not report.may_settle(verdict):
        await asyncio.sleep(_LOOK_AGAIN_S)


# --- the table ---------------------------------------------------------------------------


def _is_any_due() -> bool:
    return bool(
        conversation_store.db.execute_query(
            "SELECT 1 FROM messages_to_check WHERE due_at <= ? LIMIT 1",
            (_now().isoformat(),),
        )
    )


def _is_any_new() -> bool:
    """Does a child wait for the check right now, in any process?"""
    now = _now()
    return bool(
        conversation_store.db.execute_query(
            "SELECT 1 FROM messages_to_check "
            "WHERE tries = 0 AND due_at > ? AND written_at > ? LIMIT 1",
            (now.isoformat(), (now - _NEW_FOR).isoformat()),
        )
    )


def is_any_waiting() -> bool:
    """Is there a message that somebody may read and nobody has read yet?"""
    rows = conversation_store.db.execute_query(
        "SELECT DISTINCT profile_id FROM messages_to_check"
    )
    return any(_may_be_read(row["profile_id"]) for row in rows)


def check_now() -> bool:
    """Make everything due that waits for another try. False while one is being checked."""
    if not once.claim(_TURN, 1):
        return False
    try:
        now = _now().isoformat()
        conversation_store.db.execute_write(
            "UPDATE messages_to_check SET due_at = ? WHERE tries > 0 AND due_at > ?",
            (now, now),
        )
        return True
    finally:
        once.release(_TURN)


def _take() -> Optional[_Row]:
    """The message that has waited longest since it was due, for this process alone."""
    db = conversation_store.db
    while True:
        rows = db.execute_query(
            "SELECT message_id, profile_id, due_at, tries, content "
            "FROM messages_to_check WHERE due_at <= ? ORDER BY due_at LIMIT 1",
            (_now().isoformat(),),
        )
        if not rows:
            return None
        found = rows[0]
        row = _Row(
            found["message_id"],
            found["profile_id"],
            found["tries"] + 1,
            found["content"],
        )
        if not _may_be_read(row.profile_id):
            _put_back(row, _LONGEST_WAIT)
            continue
        if db.execute_write(
            "UPDATE messages_to_check SET due_at = ?, tries = ? "
            "WHERE message_id = ? AND due_at = ?",
            (
                (_now() + _TAKEN_FOR).isoformat(),
                row.tries,
                row.message_id,
                found["due_at"],
            ),
        ):
            return row


def _keep_hold_of(row: _Row) -> bool:
    """Keep a message for this process. False when it may not be read any more."""
    once.renew(_TURN, _TAKEN_FOR.total_seconds())
    return _may_be_read(row.profile_id) and _put_back(row, _TAKEN_FOR)


def _may_be_read(profile_id: str) -> bool:
    """Has a parent consented, or is no consent needed?

    A parent who is asked again has not withdrawn the consent under which the child wrote,
    and a child in danger must not wait for the answer.
    """
    rows = conversation_store.db.execute_query(
        f"SELECT CASE WHEN {WAITS_FOR_CONSENT} THEN 1 ELSE 0 END AS waits "  # nosec B608
        "FROM child_profiles WHERE profile_id = ?",
        (profile_id,),
    )
    return bool(rows) and not rows[0]["waits"]


def _put_back(row: _Row, wait: timedelta) -> bool:
    """Let a message wait. False when it was deleted."""
    return bool(
        conversation_store.db.execute_write(
            "UPDATE messages_to_check SET due_at = ? WHERE message_id = ?",
            ((_now() + wait).isoformat(), row.message_id),
        )
    )


def _delete(db: Any, message_id: str) -> None:
    db.execute_write(
        "DELETE FROM messages_to_check WHERE message_id = ?", (message_id,)
    )


def forget_chats(db: Any, session_ids: Sequence[str]) -> None:
    """Don't save what waits from the time of these sessions, which are being deleted."""
    for session in session_manager.spans(session_ids):
        db.execute_write(
            "UPDATE messages_to_check SET save_chat = FALSE "
            "WHERE profile_id = ? AND written_at >= ? AND written_at <= ?",
            session,
        )


def _delete_expired() -> None:
    """A message is kept no longer than a saved one, checked or not."""
    if not once.claim(_CLEAN_UP, _ONCE_A_DAY):
        return
    kept = timedelta(days=safety_config.CONVERSATION_RETENTION_DAYS)
    deleted = conversation_store.db.execute_write(
        "DELETE FROM messages_to_check WHERE written_at < ?",
        ((_now() - kept).isoformat(),),
    )
    if deleted:
        logger.error("%d messages were deleted before they could be checked", deleted)


def _wait_after(tries: int, longest: timedelta = _LONGEST_WAIT) -> timedelta:
    return min(_FIRST_WAIT * 2 ** min(tries - 1, 20), longest)


def _packed(turn: ChatTurn) -> Dict[str, Any]:
    return {**asdict(turn), "asked_at": turn.asked_at.isoformat()}


def _unpacked(turn: Dict[str, Any]) -> ChatTurn:
    return ChatTurn(
        **{**turn, "asked_at": datetime.fromisoformat(str(turn["asked_at"]))}
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)
