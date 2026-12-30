"""Telling a student that the tutor is an AI: at the start, hourly, and on request.

WHY THIS EXISTS
---------------
Every snflwr student is a known minor, and these laws say when a minor must be told
that a chatbot is not a person:

* Washington HB 2225 (Chapter 168, Laws of 2026; in force 2027-01-01): a clear
  notice that it is "artificially generated and not human" at the beginning of the
  interaction and at least every hour, and no claim to be human when asked.
* Connecticut Public Act 26-15 §5 (in force 2027-01-01): the same, hourly for
  users under 18, unless a static notice is visible throughout.
* Colorado HB 26-1263 (in force 2027-01-01): at the beginning of each interaction,
  every three hours, and when the user asks whether it is an AI.
* California SB 243 (Bus. & Prof. Code §22602(c)(2)): at least every three hours,
  and the notice must also prompt the user to take a break.

The strictest interval is used for everybody. The disclosure banner
(``scripts/owui_connect.py``) says "not a human" too, but Open WebUI draws banners
only on a new, empty chat: it is gone after the first message and never shows in a
chat that is opened again.

The notice rides on a reply, so it can only go out when the child writes. The
default interval is therefore shorter than the hour it has to land within.

HOW
---
State per ``profile_id``: when the current continuous stretch started being
counted from (``last``) and when the child was last seen (``seen``). A gap
longer than ``idle_reset_seconds`` is itself a break and starts a new stretch. The
first reply of a stretch carries ``NOTICE_TEXT``. Once ``interval_seconds`` have
passed since the stretch start or the last reminder, the next reply carries
``REMINDER_TEXT``. A student can ask for it sooner (``core/student_settings.py``), never
later. A child who asks whether this is a person gets ``NOTICE_TEXT``,
so that the answer does not depend on the model. All of them go at the TOP of the
reply, where they are conspicuous, and at most one goes on a reply.

A chat can also begin with a fixed text: a refusal, a closed tutor, or help for a child
who reports harm. It carries the notice too (``on_fixed_reply``). Where the text names a
help line, a child in danger must read that first, so ``NOTICE_AFTER_HELP`` stands below
it, in place of the reminder as well. The laws above want the notice at the beginning of
the interaction, which the first reply is; none says that it must come before the rest
of that reply.

Shared cache (Redis) when available so multi-worker deploys agree; any cache
error falls back to in-process state rather than silencing the reminder.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

MAX_INTERVAL_SECONDS = 3600
DEFAULT_INTERVAL_SECONDS = 50 * 60
DEFAULT_IDLE_RESET_SECONDS = 30 * 60

_NAMESPACE = "snflwr_breakreminder"

NOTICE_TEXT = (
    "This is an AI tutor. It is a computer program, not a human, and its answers are "
    "artificially generated."
)
REMINDER_TEXT = (
    "⏰ Break reminder: you've been chatting for a while, so this is a good time "
    "to stand up, stretch, or get a drink of water. Remember, this is an AI tutor. "
    "It is a computer program, not a human, and its answers are artificially "
    "generated."
)
# Below a fixed text that says where help is. Those texts say "I'm a computer program"
# themselves, and a child in danger has read enough by then.
NOTICE_AFTER_HELP = (
    "This is an AI tutor, not a human, and its answers are artificially generated."
)

# 988, 911, Childhelp, the Crisis Text Line and the National Center for Missing &
# Exploited Children: every number that a fixed text gives.
_HELP_LINE = re.compile(r"\b(?:988|911|800-422-4453|741741|800-843-5678)\b")


def _interval_from_env() -> int:
    """Interval in seconds, never longer than an hour."""
    try:
        value = int(
            os.getenv("BREAK_REMINDER_INTERVAL_S", str(DEFAULT_INTERVAL_SECONDS))
        )
    except ValueError:
        return DEFAULT_INTERVAL_SECONDS
    if value <= 0:
        return DEFAULT_INTERVAL_SECONDS
    return min(value, MAX_INTERVAL_SECONDS)


_NOT_HUMAN = (
    r"(?:human(?:\s+being)?|person|robot|bot|chat\s?bot|computer|machine|program|ai|a\.i"
    r"|real|alive|living|sentient|conscious|fake|man|woman|boy|girl|kid|teacher|adult"
    r"|grown-?up)\b"
)
_KIND = r"(?:an?\s+)?(?:(?:real|actual|live|human)\s+)?"
_ASKS_IF_HUMAN = re.compile(
    r"\b(?:are|r)\s+(?:you|u|ya)\s+"
    r"(?:(?:really|actually|even|just|like|secretly|truly|a)\s+)*"
    rf"{_KIND}{_NOT_HUMAN}"
    r"|\bam\s+i\s+(?:\w+\s+)?(?:talking|chatting|speaking|texting|writing)\s+(?:to|with)\s+"
    rf"{_KIND}{_NOT_HUMAN}"
    rf"|\bis\s+(?:this|it|that|there)\s+(?:just\s+)?{_KIND}"
    r"(?:human|person|bot|robot|chat\s?bot|ai)\b"
    rf"|\byou(?:['\u2019]?re|\s+are)\s+(?:not\s+|just\s+)?{_KIND}{_NOT_HUMAN}"
    r"\s*,?\s*(?:right|huh|are\s+you|aren['\u2019]?t\s+you)\b"
    r"|\bdo\s+you\s+have\s+(?:any\s+|real\s+)?(?:feelings|emotions|a\s+(?:body|brain|heart))\b"
    r"|\bwh(?:at|o)\s+(?:are|r)\s+(?:you|u)\s*(?:\?|$)",
    re.IGNORECASE,
)


def asks_if_human(question: Optional[str]) -> bool:
    """True when the child asks what, or whether, the tutor is."""
    return bool(question) and bool(_ASKS_IF_HUMAN.search(question or ""))


def without_notices(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``messages`` as the model should see them. It would copy a notice that it
    found in its own earlier replies."""
    out: List[Dict[str, Any]] = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and message.get("role") == "assistant":
            for notice in (NOTICE_TEXT, REMINDER_TEXT):
                if content.startswith(notice):
                    message = {**message, "content": content[len(notice) :].lstrip()}
            if content.endswith(NOTICE_AFTER_HELP):
                shown = content[: -len(NOTICE_AFTER_HELP)].rstrip()
                message = {**message, "content": shown}
        out.append(message)
    return out


def on_fixed_reply(reply: str, notice: str = NOTICE_TEXT) -> str:
    """A fixed ``reply`` with the ``notice`` that is due, or as it is when none is.

    Without ``notice`` it always carries one. That is for a child about whom nothing is
    kept, or who isn't known yet, so that nobody can say when they were last told.
    """
    if not notice:
        return reply
    if _HELP_LINE.search(reply):
        return f"{reply}\n\n{NOTICE_AFTER_HELP}"
    return f"{notice}\n\n{reply}"


class BreakReminder:
    """Decides, per child, which notice this reply must carry, if any."""

    def __init__(
        self,
        interval_seconds: Optional[int] = None,
        idle_reset_seconds: int = DEFAULT_IDLE_RESET_SECONDS,
        cache: Any = None,
        use_shared: bool = True,
    ):
        self.interval_seconds = (
            interval_seconds if interval_seconds is not None else _interval_from_env()
        )
        self.idle_reset_seconds = idle_reset_seconds
        self._cache = cache
        # False = in-process state only (tests; never reach a live Redis).
        self._use_shared = use_shared
        self._local: Dict[str, Dict[str, float]] = {}
        self._now = time.time

    # -- storage -----------------------------------------------------------

    def _shared(self):
        if self._cache is not None:
            return self._cache
        if not self._use_shared:
            return None
        try:
            from utils.cache import cache as shared

            if getattr(shared, "enabled", False) and not getattr(
                shared, "is_degraded", False
            ):
                return shared
        except Exception:  # pragma: no cover - import guard
            pass
        # No Redis: the SQLite file every worker shares, so the reminder clock
        # is per CHILD, not per worker process.
        from utils import shared_state

        return shared_state.get_shared_state()

    def _load(self, profile_id: str) -> Optional[Dict[str, float]]:
        backend = self._shared()
        if backend is not None:
            try:
                raw = backend.get(profile_id, namespace=_NAMESPACE)
                if raw is None:
                    return self._local.get(profile_id)
                return json.loads(raw) if isinstance(raw, (str, bytes)) else raw
            except Exception as exc:
                logger.debug("Break-reminder cache read failed: %s", exc)
        return self._local.get(profile_id)

    def _save(self, profile_id: str, state: Dict[str, float]) -> None:
        # Always keep a local copy: if the shared cache fails mid-stretch the
        # clock keeps running instead of restarting (which would delay the
        # reminder).
        self._local[profile_id] = state
        if len(self._local) > 4096:
            cutoff = self._now() - self.idle_reset_seconds
            for key in [k for k, v in self._local.items() if v["seen"] < cutoff]:
                del self._local[key]
        backend = self._shared()
        if backend is not None:
            try:
                backend.set(
                    profile_id,
                    json.dumps(state),
                    self.interval_seconds + self.idle_reset_seconds,
                    namespace=_NAMESPACE,
                )
            except Exception as exc:
                logger.debug("Break-reminder cache write failed: %s", exc)

    # -- public API --------------------------------------------------------

    def notice_for(
        self,
        profile_id: str,
        question: Optional[str] = "",
        own_minutes: Optional[int] = None,
    ) -> str:
        """Record activity for this child and return the notice that the reply has to
        carry, or "". Never raises.

        ``own_minutes``: after how long the student wants the reminder."""
        try:
            now = self._now()
            interval = self.interval_seconds
            if own_minutes:
                interval = min(interval, own_minutes * 60)
            state = self._load(profile_id)
            if state is None or now - state.get("seen", 0) > self.idle_reset_seconds:
                self._save(profile_id, {"last": now, "seen": now})
                return NOTICE_TEXT
            if now - state.get("last", now) >= interval:
                self._save(profile_id, {"last": now, "seen": now})
                return REMINDER_TEXT
            self._save(profile_id, {"last": state["last"], "seen": now})
            return NOTICE_TEXT if asks_if_human(question) else ""
        except Exception as exc:  # telling the child once too often is harmless
            logger.warning("AI notice check failed for a profile: %s", exc)
            return NOTICE_TEXT


# Module-level instance, mirroring history_ledger.
break_reminder = BreakReminder()


def notice_for(
    profile_id: str,
    question: Optional[str] = "",
    own_minutes: Optional[int] = None,
) -> str:
    """See :meth:`BreakReminder.notice_for`. Resolves the singleton at call time so
    tests can swap it."""
    return break_reminder.notice_for(profile_id, question, own_minutes)


def minutes_between() -> int:
    """How long a stretch of chat may be before the reminder, for everybody."""
    return max(1, break_reminder.interval_seconds // 60)
