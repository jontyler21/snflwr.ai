"""What a student sets for themselves: time, breaks, and what the tutor remembers.

A parent or a school manages a child's account in the dashboard, where the child has no
sign-in. These settings are the child's own. They are typed in the chat, because every
message of a student passes through the server on every kind of install, so there is no
second sign-in to protect and nothing to add to the chat page.

* ``my settings`` shows them and how to change each one.
* ``my limit 30`` sets a daily time limit of their own, ``my limit off`` takes it back.
* ``my breaks 20`` brings the break reminder sooner, ``my breaks off`` takes it back.
* ``my memory off``: the tutor uses nothing from before the last hour-long break, and no
  study notes. ``my memory on`` takes it back.
* ``start fresh``: from now on the tutor uses nothing that was written before.

RULES

* A student can only be stricter with themselves than the parent or the school is. Their
  own limit counts beside the parent's, and the break reminder never comes later.
* Only a message that is one of these commands and nothing else is taken for one. It is
  answered without the safety checks, so no other words may ride along.
* What the tutor remembers is about its answers. Which chats are saved, who may read them
  and what the safety checks read stay as they are, and the reply says so.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.proxy_messages import HELP_ANY_TIME
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

MIN_LIMIT = 10
MAX_LIMIT = 24 * 60
MIN_BREAK = 10

# With the memory off, a pause of this length ends what the tutor may still use.
FORGETS_AFTER_S = 60 * 60

SHOW, LIMIT, BREAKS, MEMORY, FRESH = "show", "limit", "breaks", "memory", "fresh"


@dataclass(frozen=True)
class Window:
    """Which earlier messages the tutor may use."""

    # Only what was written after this moment (seconds since 1970).
    since: Optional[float] = None
    # Nothing from before a pause of this many seconds.
    gap: Optional[float] = None

    def reaches(self, written: float, newer: float) -> bool:
        """May a message be used that was ``written`` then, when the next one that may
        be used is from ``newer``?"""
        if self.since is not None and written <= self.since:
            return False
        return self.gap is None or newer - written <= self.gap


@dataclass(frozen=True)
class Settings:
    daily_limit: Optional[int] = None
    break_minutes: Optional[int] = None
    remembers: bool = True
    fresh_since: Optional[float] = None

    @property
    def window(self) -> Window:
        return Window(self.fresh_since, None if self.remembers else FORGETS_AFTER_S)

    def is_used_up(self, minutes_today: int) -> bool:
        """Has the student reached the limit they set for themselves?"""
        return self.daily_limit is not None and minutes_today >= self.daily_limit


@dataclass(frozen=True)
class Command:
    kind: str
    # Minutes for a limit or a break, None for "off".
    minutes: Optional[int] = None
    on: bool = False


# -- what was typed ---------------------------------------------------------------

_WORDS = {
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
    "twenty five": 25,
    "thirty": 30,
    "forty": 40,
    "forty five": 45,
    "fifty": 50,
    "sixty": 60,
    "ninety": 90,
    "one": 1,
    "an": 1,
    "a": 1,
    "two": 2,
    "three": 3,
}
_AMOUNT = (
    r"(?P<amount>\d{1,4}|"
    + "|".join(sorted(_WORDS, key=len, reverse=True))
    + r")(?: ?(?P<unit>minutes?|mins?|m|hours?|hrs?|h))?(?: (?:a|per|every|each) day)?"
)
_OFF = r"(?P<off>off|none|normal)"
_COMMANDS = (
    (SHOW, r"(?:(?:show|see|open|change) )?(?:me )?my settings|settings"),
    (SHOW, r"my (?:daily |time )?limit|my breaks?|my memory"),
    (LIMIT, rf"(?:set )?my (?:daily |time )?limit(?: to| is)? (?:{_AMOUNT}|{_OFF})"),
    (BREAKS, rf"(?:set )?my breaks?(?: to| every)? (?:{_AMOUNT}|{_OFF})"),
    (MEMORY, r"(?:turn )?my memory (?P<memory>on|off)"),
    (MEMORY, r"turn (?P<memory>on|off) my memory"),
    (FRESH, r"start fresh"),
)
_PATTERNS = tuple((kind, re.compile(pattern)) for kind, pattern in _COMMANDS)
_LONGEST_COMMAND = 60


def _plain(text: str) -> str:
    """As it is compared: small letters, single spaces, no quotes or full stop around."""
    text = unicodedata.normalize("NFKC", text).lower().replace("-", " ")
    return " ".join(text.split()).strip(" \"'`*“”‘’.!?")


def command_in(text: Any) -> Optional[Command]:
    """The command that ``text`` is, or None. It has to be the whole message."""
    if not isinstance(text, str) or len(text) > _LONGEST_COMMAND:
        return None
    plain = _plain(text)
    for kind, pattern in _PATTERNS:
        found = pattern.fullmatch(plain)
        if found is None:
            continue
        said = found.groupdict()
        minutes = None
        if said.get("amount"):
            amount = said["amount"]
            minutes = _WORDS[amount] if amount in _WORDS else int(amount)
            if (said.get("unit") or "").startswith("h"):
                minutes *= 60
        return Command(kind, minutes, said.get("memory") == "on")
    return None


def without_commands(messages: List[Any]) -> List[Any]:
    """``messages`` without the commands before the last one, and their replies.

    The tutor has no use for them, and must not lose what was written before them.
    """
    kept: List[Any] = []
    drop_reply = False
    for position, message in enumerate(messages):
        role = message.get("role") if isinstance(message, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if drop_reply and role == "assistant":
            drop_reply = False
            if isinstance(content, str) and is_reply(content):
                continue
        drop_reply = (
            role == "user"
            and position < len(messages) - 1
            and command_in(content) is not None
        )
        if not drop_reply:
            kept.append(message)
    return kept


# -- where they are kept ------------------------------------------------------------


def of(db: Any, profile_id: str) -> Settings:
    """This student's own settings. Never raises.

    When they can't be read, the tutor uses less of what was written before, because the
    student may have asked for that.
    """
    try:
        rows = db.execute_query(
            "SELECT daily_limit_minutes, break_minutes, remembers, fresh_since "
            "FROM student_settings WHERE profile_id = ?",
            (profile_id,),
        )
        if not rows:
            return Settings()
        row = rows[0]
        fresh = row["fresh_since"]
        return Settings(
            daily_limit=row["daily_limit_minutes"],
            break_minutes=row["break_minutes"],
            remembers=bool(row["remembers"]),
            fresh_since=datetime.fromisoformat(fresh).timestamp() if fresh else None,
        )
    except Exception as exc:  # noqa: BLE001 - a child is waiting for an answer
        logger.warning(
            "Could not read the own settings of %r: %s",
            sanitize_log_value(profile_id),
            exc,
        )
        return Settings(remembers=False)


_COLUMN = {
    LIMIT: "daily_limit_minutes",
    BREAKS: "break_minutes",
    MEMORY: "remembers",
    FRESH: "fresh_since",
}


def _keep(db: Any, profile_id: str, kind: str, value: Any) -> None:
    column = _COLUMN[kind]
    db.execute_write(
        f"INSERT INTO student_settings (profile_id, {column}, updated_at) "  # nosec B608
        f"VALUES (?, ?, ?) ON CONFLICT (profile_id) DO UPDATE SET "
        f"{column} = excluded.{column}, updated_at = excluded.updated_at",
        (profile_id, value, _now()),
    )


def for_export(db: Any, profile_id: str) -> Dict[str, Any]:
    """For the file with everything that is kept about a child. Raises on a fault."""
    rows = db.execute_query(
        "SELECT daily_limit_minutes, break_minutes, remembers, fresh_since, updated_at "
        "FROM student_settings WHERE profile_id = ?",
        (profile_id,),
    )
    if not rows:
        return {}
    kept = {key: rows[0][key] for key in rows[0].keys()}
    kept["remembers"] = bool(kept["remembers"])
    return kept


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# -- what the student reads -----------------------------------------------------------

_SHOWN = (
    "Here are your own settings for this tutor. To change one, type the words in bold."
)
_SAVED = (
    "Done, your setting for this tutor is saved. Type **my settings** to see them all."
)
_NOT_SAVED = (
    "I couldn't save your setting for this tutor just now, so nothing has changed. "
    "Please type it again in a moment."
)
_NOT_POSSIBLE = (
    "That setting for this tutor can't be used, so nothing has changed. Type "
    "**my settings** to see them all."
)

OWN_LIMIT_MESSAGE = (
    "That's all the tutoring time you set for yourself today. Nice work! The tutor opens "
    "again tomorrow. If you want to go on now, type **my limit off**. " + HELP_ANY_TIME
)


def all_replies() -> Dict[str, str]:
    """The fixed beginning of every reply to a command, and the student's own limit."""
    return {
        "shown": _SHOWN,
        "saved": _SAVED,
        "not_saved": _NOT_SAVED,
        "not_possible": _NOT_POSSIBLE,
        "own_limit": OWN_LIMIT_MESSAGE,
    }


def is_reply(text: str) -> bool:
    """Is ``text`` a reply to a command? An AI notice may stand above it."""
    return any(start in text for start in (_SHOWN, _SAVED, _NOT_SAVED, _NOT_POSSIBLE))


def _time(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    said = [f"{hours} hour{'s' if hours > 1 else ''}"] if hours else []
    if rest or not hours:
        said.append(f"{rest} minute{'' if rest == 1 else 's'}")
    return " and ".join(said)


def answer(
    db: Any,
    profile_id: str,
    command: Command,
    *,
    allowed_minutes: Optional[int],
    minutes_today: int,
    reminder_minutes: int,
) -> str:
    """Do what the student asked for, and the words for it. Never raises.

    ``allowed_minutes``: the parent's or the school's daily limit, None without one.
    ``reminder_minutes``: when the break reminder comes for everybody.
    """
    if command.kind == SHOW:
        return _overview(
            of(db, profile_id), allowed_minutes, minutes_today, reminder_minutes
        )
    problem = _why_not(command, allowed_minutes, reminder_minutes)
    if problem is not None:
        return f"{_NOT_POSSIBLE}\n\n{problem}"
    value: Any = command.minutes
    if command.kind == MEMORY:
        value = command.on
    elif command.kind == FRESH:
        value = _now()
    try:
        _keep(db, profile_id, command.kind, value)
    except DB_ERRORS as exc:
        logger.warning(
            "Could not save an own setting of %r: %s",
            sanitize_log_value(profile_id),
            exc,
        )
        return _NOT_SAVED
    return f"{_SAVED}\n\n{_what_changed(command, reminder_minutes)}"


def _why_not(
    command: Command, allowed_minutes: Optional[int], reminder_minutes: int
) -> Optional[str]:
    if command.minutes is None:
        return None
    if command.kind == LIMIT:
        if not MIN_LIMIT <= command.minutes < MAX_LIMIT:
            return f"Your own limit can be {MIN_LIMIT} minutes or more, up to a day."
        if allowed_minutes is not None and command.minutes >= allowed_minutes:
            return (
                "Your parent or school allows you "
                f"{_time(allowed_minutes)} a day, so your own limit has to be shorter."
            )
    if command.kind == BREAKS and not (
        MIN_BREAK <= command.minutes <= reminder_minutes
    ):
        return (
            f"Your break reminder can come after {min(MIN_BREAK, reminder_minutes)} to "
            f"{reminder_minutes} minutes."
        )
    return None


def _what_changed(command: Command, reminder_minutes: int) -> str:
    if command.kind == LIMIT:
        if command.minutes is None:
            return "You have no time limit of your own now."
        return f"Your own time limit is {_time(command.minutes)} a day."
    if command.kind == BREAKS:
        minutes = command.minutes or reminder_minutes
        return f"Your break reminder comes after {minutes} minutes of chatting."
    if command.kind == MEMORY:
        return _MEMORY_ON if command.on else _MEMORY_OFF
    return (
        "The tutor won't use anything you wrote before this in its answers. Your study "
        f"notes stay. {_WHAT_STAYS}"
    )


_WHAT_STAYS = (
    "This doesn't change which chats are saved, what a parent or your school can see, or "
    "the safety checks."
)
_MEMORY_ON = (
    "The tutor can use what you wrote in the same chat in the last few hours, and your "
    "study notes."
)
_MEMORY_OFF = (
    "The tutor won't use anything from before a break of an hour, or your study notes. "
    + _WHAT_STAYS
)


def _overview(
    own: Settings,
    allowed_minutes: Optional[int],
    minutes_today: int,
    reminder_minutes: int,
) -> str:
    limit = (
        f"You set {_time(own.daily_limit)} a day for yourself."
        if own.daily_limit is not None
        else "You have no limit of your own."
    )
    allowed = (
        f" Your parent or school allows {_time(allowed_minutes)} a day."
        if allowed_minutes is not None
        else ""
    )
    breaks = min(own.break_minutes or reminder_minutes, reminder_minutes)
    memory = _MEMORY_ON if own.remembers else _MEMORY_OFF
    return "\n".join(
        (
            _SHOWN,
            "",
            f"- **Time:** {limit}{allowed} You have used {_time(minutes_today)} today. "
            "Type **my limit 30** for 30 minutes a day, or **my limit off**.",
            f"- **Breaks:** The reminder comes after {breaks} minutes. Type "
            "**my breaks 20** to get it after 20 minutes, or **my breaks off** for the "
            "normal time.",
            f"- **Memory:** {memory} Type **my memory off** or **my memory on**. Type "
            "**start fresh** to make the tutor forget what you wrote until now.",
            "- **Privacy:** What you write isn't used to train an AI. For anything else, "
            "such as your name or deleting your chats, ask your parent or your school.",
        )
    )
