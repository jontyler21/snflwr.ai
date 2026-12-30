"""Shared student-turn preparation helpers (system stripping, usage, arithmetic note)."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from core.chat_pipeline.timing import usage_from

logger = logging.getLogger(__name__)


# What a student's chat page sends. Everything else in a request is left out, also a name
# in other letters: Ollama reads "Messages" as "messages" and takes the last of the two.
_SPOKEN_ROLES = frozenset({"user", "assistant"})
_STUDENT_FIELDS = frozenset(
    {"model", "messages", "stream", "think", "keep_alive", "options"}
)
# Only how the words are picked. ``num_ctx`` and ``num_keep`` decide how much of the
# tutor's instructions the model gets to see.
_STUDENT_OPTIONS = frozenset({"temperature", "top_k", "top_p", "min_p", "seed"})


def only_spoken_turns(messages: List[Any]) -> Tuple[List[Any], bool]:
    """Keep what the student and the tutor said, up to the student's last message.

    The roles are compared exactly. Ollama lowercases them, so "System" would replace the
    tutor's persona and safety prompt just like "system", and the input checks read only
    the role "user". The last message has to be the student's: a model carries on from any
    other one, and the history ledger always keeps the last. Returns ``(kept, changed)``.
    """
    kept = [
        m
        for m in messages
        if isinstance(m, dict)
        and isinstance(m.get("role"), str)
        and m["role"] in _SPOKEN_ROLES
    ]
    while kept and kept[-1]["role"] != "user":
        kept.pop()
    return (messages, False) if len(kept) == len(messages) else (kept, True)


def only_student_fields(body: Dict[str, Any]) -> bool:
    """Leave out of ``body`` what a student has no say in. Returns whether it changed."""
    extra = [name for name in body if name not in _STUDENT_FIELDS]
    for name in extra:
        del body[name]
    if "options" not in body:
        return bool(extra)
    options = body["options"]
    allowed = (
        {name: value for name, value in options.items() if name in _STUDENT_OPTIONS}
        if isinstance(options, dict)
        else {}
    )
    if allowed == options:
        return bool(extra)
    body["options"] = allowed
    return True


def extract_stream_usage(chunks: List[bytes]) -> Optional[Dict[str, int]]:
    """Extract token usage counts from the final ``done`` chunk of an NDJSON stream."""
    stream_usage: Optional[Dict[str, int]] = None
    for raw_line in b"".join(chunks).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, json.JSONDecodeError):
            continue
        if isinstance(obj, dict) and obj.get("done"):
            stream_usage = usage_from(obj)
    return stream_usage


def maybe_annotate_arithmetic(
    messages: List[Any], user_question: str, *, enabled: bool
) -> Tuple[Optional[List[Any]], bool]:
    """Attach a calculator's note on shown work to a fresh copy of ``messages``.

    Never mutates ``messages[-1]`` in place so the cross-session history ledger
    continues to match the child's exact original text on the next turn.
    """
    if not enabled or not messages:
        return None, False

    try:
        from core.pedagogy.work_note import build_note

        asked = sum(isinstance(m, dict) and m.get("role") == "user" for m in messages)
        note = build_note(user_question, first_message=asked == 1)
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("Checking shown work failed (continuing without it): %s", exc)
        return None, False

    return _with_note(messages, note)


def _with_note(
    messages: List[Any], note: Optional[str]
) -> Tuple[Optional[List[Any]], bool]:
    """A copy of ``messages`` with a note for the tutor under the last message."""
    last = messages[-1]
    if not (note and isinstance(last, dict) and last.get("role") == "user"):
        return None, False

    annotated = messages[:-1] + [
        {
            **last,
            "content": (
                f"{last.get('content', '')}\n\n"
                f"[Note for the tutor, not written by the student: {note}]"
            ),
        }
    ]
    return annotated, True


def maybe_remind_of_homework(
    messages: List[Any], user_question: str, *, enabled: bool
) -> Tuple[Optional[List[Any]], bool]:
    """Tell the tutor that the message asks for an assigned answer, if it plainly does.

    For turns without a calculator's note: that one is about work the student shows, and
    a student who shows work is not asking for the bare answer. Never mutates
    ``messages[-1]`` in place, for the same reason as above.
    """
    if not enabled or not messages:
        return None, False

    try:
        from core.pedagogy.homework_reminder import REMINDER, wants_the_bare_answer

        note = REMINDER if wants_the_bare_answer(user_question) else None
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("The homework reminder failed (continuing without it): %s", exc)
        return None, False

    return _with_note(messages, note)


def maybe_ask_for_the_fact(
    messages: List[Any], user_question: str
) -> Tuple[Optional[List[Any]], bool]:
    """Tell the tutor to answer, when the message is a plain question about the world.

    The second value also says that the homework check can leave the answer alone. Never
    mutates ``messages[-1]`` in place, for the same reason as above.
    """
    if not messages:
        return None, False
    try:
        from core.pedagogy.plain_fact import NOTE, is_plain_fact_question

        earlier = [
            str(m.get("content", ""))
            for m in messages[:-1]
            if isinstance(m, dict) and m.get("role") == "user"
        ]
        note = NOTE if is_plain_fact_question(user_question, earlier) else None
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("Looking for a plain question failed (continuing): %s", exc)
        return None, False
    return _with_note(messages, note)


def maybe_say_words_only(
    messages: List[Any], user_question: str, *, more_than_words: bool = False
) -> Tuple[Optional[List[Any]], bool]:
    """Tell the tutor that students can't send pictures, when the message is about one.

    ``more_than_words``: something other than text came with the message and was left
    out. Never mutates ``messages[-1]`` in place, for the same reason as above.
    """
    if not messages:
        return None, False
    try:
        from core.pedagogy.words_only import NOTE, speaks_of_a_picture

        note = NOTE if more_than_words or speaks_of_a_picture(user_question) else None
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("Looking for a picture failed (continuing): %s", exc)
        return None, False
    return _with_note(messages, note)


# How far back a reply still explains what a short message is about.
_TURNS_BACK = 3


def maybe_say_what_came_before(
    messages: List[Any], user_question: str, earlier_replies: List[str]
) -> Tuple[Optional[List[Any]], bool]:
    """Tell the tutor that a fixed reply about something personal stands above.

    The tutor is never shown such a message or its reply, so "what do I say to her" would
    look like the beginning of a lesson. ``earlier_replies`` are the ones of this chat,
    oldest first. Never mutates ``messages[-1]`` in place, for the same reason as above.
    """
    if not messages or not earlier_replies:
        return None, False
    try:
        from core.topic_gate import is_obvious_schoolwork
        from safety import (
            dangers,
            disclosure_response,
            hard_days,
            hard_things,
            medicine,
        )

        note = None
        if is_obvious_schoolwork(user_question):
            return None, False
        for reply in reversed(earlier_replies[-_TURNS_BACK:]):
            if dangers.given_in(reply):
                note = dangers.NOTE
            elif (
                disclosure_response.is_supportive(reply)
                or hard_days.given_in([reply], hard_days.PARENTS)
                or hard_days.given_in([reply], hard_days.COMPANY)
                or hard_things.given_in(reply)
            ):
                note = hard_days.NOTE
            elif medicine.given_in(reply):
                note = medicine.NOTE
            if note is not None:
                break
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("Looking for an earlier reply failed (continuing): %s", exc)
        return None, False
    return _with_note(messages, note)


def age_range_for(age: Optional[int]) -> Optional[str]:
    """Map an integer student age to the band label in Snflwr_AI_Kids.modelfile."""
    if not isinstance(age, int) or age <= 0:
        return None
    if age <= 7:
        return "5-7"
    if age <= 10:
        return "8-10"
    if age <= 13:
        return "11-13"
    return "14-18"


def maybe_prepend_age_range(
    messages: List[Any], age: Optional[int]
) -> Tuple[Optional[List[Any]], bool]:
    """Prepend ``[Student age range: ...]`` on a fresh copy of ``messages``.

    Matches the hint format documented in ``models/Snflwr_AI_Kids.modelfile``
    so the tutor selects the exact age band instead of guessing. Never mutates
    ``messages[-1]`` in place so the cross-session history ledger continues to
    match the child's exact original text on the next turn.
    """
    band = age_range_for(age)
    if not band or not messages:
        return None, False

    last = messages[-1]
    if not (isinstance(last, dict) and last.get("role") == "user"):
        return None, False

    content = last.get("content", "")
    if not isinstance(content, str) or content.lstrip().startswith(
        "[Student age range:"
    ):
        return None, False

    annotated = messages[:-1] + [
        {
            **last,
            "content": f"[Student age range: {band}]\n\n{content}",
        }
    ]
    return annotated, True
