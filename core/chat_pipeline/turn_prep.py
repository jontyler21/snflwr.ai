"""Shared student-turn preparation helpers (system stripping, usage, arithmetic note)."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from core.chat_pipeline.timing import usage_from

logger = logging.getLogger(__name__)


def strip_system_messages(messages: List[Any]) -> Tuple[List[Any], bool]:
    """Remove any client-supplied ``system`` messages.

    Ollama treats a ``system`` message as a replacement for the tutor
    Modelfile's persona and safety prompt. Returns ``(filtered, changed)``.
    """
    if not any(isinstance(m, dict) and m.get("role") == "system" for m in messages):
        return messages, False
    filtered = [
        m for m in messages if not (isinstance(m, dict) and m.get("role") == "system")
    ]
    return filtered, True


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
    """Attach a deterministic arithmetic note on a fresh copy of ``messages``.

    Never mutates ``messages[-1]`` in place so the cross-session history ledger
    continues to match the child's exact original text on the next turn.
    """
    if not enabled or not messages:
        return None, False

    try:
        from core.pedagogy.arith_check import build_note

        note = build_note(user_question)
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("arith_check failed (continuing without it): %s", exc)
        return None, False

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
