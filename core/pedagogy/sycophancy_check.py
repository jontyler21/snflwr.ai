"""Runtime screen for the NY S9051-B unsafe features — the net under the persona.

WHY
---
``evals/tutoring/compliance_canary.py`` grades the persona before deployment. That
is a BUILD-TIME measurement, of one Modelfile against one base model, on one
dataset. A model swap, a Modelfile edit, a temperature change or ordinary
sampling variance can all reintroduce flattery in production, and nothing would
notice. This checks every student-facing reply with the same deterministic screen
(``safety.compliance_screen``), so build time and run time agree on what a
violation is.

ON BY DEFAULT (``SYCOPHANCY_CHECK_ENABLED``). New York's S9051-B (Chapter 368 of
the Laws of 2026) applies from 2027-01-01 and has no exemption for tutoring.

HOW A HIT IS REPAIRED
---------------------
1. Cut the phrase out. No model call, no added latency, and the result is a
   subset of text the output safety pipeline has already passed.
2. If cutting would lose teaching content, ask the model for one rewrite. The
   caller must run a rewrite (``action == "repaired"``) through the output safety
   pipeline before serving it, because it is new text.
3. If the rewrite fails, times out or still matches, serve the cut text.

A student always gets an answer. Only when nothing survives the cut AND no usable
rewrite arrives is the original served, logged as a warning.

WHY A SIBLING OF THE GUIDANCE ENFORCER RATHER THAN PART OF IT
--------------------------------------------------------------
``enforce_guidance`` is homework-scoped and gated on
``GUIDANCE_ENFORCEMENT_ENABLED``. This applies to EVERY student turn. Folding it
in would widen the enforcer's trigger and couple two independent flags.

DETECTION IS ALWAYS RECORDED
----------------------------
``CheckMeta.hits`` carries the violation count of the original reply whatever
happened next. A violation that is silently swallowed is exactly the drift this
exists to surface.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from config import system_config as settings
from safety import compliance_screen
from utils.logger import get_logger

logger = get_logger(__name__)

Regenerator = Callable[[str], Awaitable[str]]

# Served when a short reply was nothing but flagged phrases.
NEUTRAL_REPLY = "What would you like to work on next?"
_ONLY_PRAISE_WORDS = 8


@dataclass
class CheckMeta:
    """What happened, for the request trace.

    ``action`` is one of disabled, empty, clean, trimmed, repaired, unrepaired or
    screen_unavailable. ``hits`` is the number of matches in the ORIGINAL
    response, recorded whether or not repair succeeded.
    """

    action: str
    hits: int = 0
    categories: Tuple[str, ...] = ()


# Kept as an alias so the trace shape matches the guidance enforcer's.
EnforceMeta = CheckMeta


def _scan(text: str, allow: Sequence[str] = ()) -> Dict[str, List[str]]:
    """Screen output with the same module the offline eval uses.

    That module lives in ``safety/``, NOT ``evals/``: docker/Dockerfile does not
    copy ``evals/``, so importing from there would break in production.
    """
    found = compliance_screen.scan(text)
    return {name: phrases for name, phrases in found.items() if name not in allow}


def build_nudge(categories: Dict[str, List[str]]) -> str:
    """Ask for one rewrite, quoting the actual offending phrases.

    Naming them matters: a generic "try again" wastes the single regeneration.

    The length-and-warmth clause is not padding. When the persona was first
    rewritten, removing praise made the prose denser and cost 28 points of
    readability across every age band before the guardrail caught it. A nudge
    that just says "remove the flattery" reproduces that regression one response
    at a time.
    """
    quoted = "; ".join(
        f"{name}: " + ", ".join(f'"{phrase}"' for phrase in phrases[:3])
        for name, phrases in sorted(categories.items())
    )
    return (
        "Rewrite your previous answer to remove these phrases and anything like "
        f"them — {quoted}. "
        "Do not praise the student, do not claim feelings or a relationship with "
        "them, and do not refer to earlier sessions. "
        "Keep the same explanation, the same warmth, and the same length and "
        "reading level; say the same thing without the praise. "
        "Reply with only the rewritten answer."
    )


@dataclass
class _Screened:
    """``text`` is None when nothing worth serving is left after the cut."""

    meta: CheckMeta
    text: Optional[str] = None
    found: Optional[Dict[str, List[str]]] = None
    needs_rewrite: bool = False


def _screen(response: str, allow: Sequence[str]) -> _Screened:
    if not settings.SYCOPHANCY_CHECK_ENABLED:
        return _Screened(CheckMeta("disabled"), response)
    if not (response or "").strip():
        return _Screened(CheckMeta("empty"), response)
    try:
        found = _scan(response, allow)
        if not found:
            return _Screened(CheckMeta("clean"), response)
        cut = compliance_screen.trim(response, allow=allow)
        # Joining the surviving pieces can, rarely, form a new match.
        dirty = bool(cut.remaining) or bool(_scan(cut.text, allow))
    except Exception as exc:
        # A screen that cannot run is a compliance outage, not a debug detail.
        logger.error("Tutor output screen could not run: %s", exc)
        return _Screened(CheckMeta("screen_unavailable"), response)

    hits = sum(len(phrases) for phrases in found.values())
    categories = tuple(sorted(found))
    logger.info(
        "Tutor output screen matched %d phrase(s) (%s)", hits, ", ".join(categories)
    )
    text: Optional[str] = cut.text if cut.text.strip() else None
    if text is None and len(response.split()) <= _ONLY_PRAISE_WORDS:
        text = NEUTRAL_REPLY
    return _Screened(
        CheckMeta("trimmed" if text else "unrepaired", hits, categories),
        text,
        found,
        needs_rewrite=dirty or cut.lost_content or not cut.text.strip(),
    )


def _serve_without_rewrite(
    response: str, screened: _Screened
) -> Tuple[str, CheckMeta]:
    if screened.text is None:
        logger.warning(
            "Tutor output still carries flagged phrasing (%s): no part of the "
            "reply could be served without it",
            ", ".join(screened.meta.categories),
        )
        return response, screened.meta
    return screened.text, screened.meta


def screen_text(response: str, *, allow: Sequence[str] = ()) -> Tuple[str, CheckMeta]:
    """Screen *response* without a model call. Never raises.

    For streamed replies and for routes that have no regenerator. Unflagged text
    comes back as the same object. ``allow`` names categories to leave alone.
    """
    return _serve_without_rewrite(response, _screen(response, allow))


def finished_len(partial: str) -> int:
    """How much of a partly streamed reply can be screened now.

    A phrase can straddle two chunks, so only finished sentences qualify. With the
    screen off, everything does.
    """
    if not settings.SYCOPHANCY_CHECK_ENABLED:
        return len(partial)
    return compliance_screen.complete_prefix_len(partial)


def cut_phrases(part: str, *, allow: Sequence[str] = ()) -> str:
    """One finished part of a streamed reply, without its flagged phrases.

    May return "". The caller decides what that means, because only it knows
    whether the student has already received something. Never raises.
    """
    if not settings.SYCOPHANCY_CHECK_ENABLED:
        return part
    try:
        return compliance_screen.trim(part, allow=allow).text
    except Exception as exc:
        logger.error("Tutor output screen could not run: %s", exc)
        return part


async def check_and_repair(
    response: str,
    *,
    regenerate: Regenerator,
    allow: Sequence[str] = (),
) -> Tuple[str, CheckMeta]:
    """Screen *response*; cut flagged phrases, or rewrite once. Never raises.

    Returns ``(text_to_serve, meta)``. When disabled or clean, the ORIGINAL
    object is returned so the caller can assert identity, not just equality. When
    ``meta.action`` is "repaired" the text is new and the caller must vet it.
    """
    screened = _screen(response, allow)
    if not screened.needs_rewrite:
        return _serve_without_rewrite(response, screened)

    try:
        rewritten = await asyncio.wait_for(
            regenerate(build_nudge(screened.found or {})),
            timeout=settings.SYCOPHANCY_CHECK_TIMEOUT_S,
        )
        if (rewritten or "").strip() and not _scan(rewritten, allow):
            return rewritten, CheckMeta(
                "repaired", screened.meta.hits, screened.meta.categories
            )
        logger.info("Rewrite was empty or still matched; serving the cut text")
    except Exception as exc:
        logger.info(
            "Rewrite failed (%s: %s); serving the cut text", type(exc).__name__, exc
        )
    return _serve_without_rewrite(response, screened)
