"""Who may speak to the tutor instead of typing.

A recording of a child's voice is personal information (16 CFR 312.2, definition 8), so a
child under 13 needs a parent's verifiable consent for it. The rule has an exception for
sound that is only turned into text and deleted at once (312.5(c)(9)), which is what
docker/open-webui/voice_input.py does. It is written for services that collect nothing else
about the child. We do, so we don't rely on it and ask.

* Under 13, a parent consents by email, the same way as to the profile itself
  (api/routes/voice_input.py), or the school does in the parents' place.
* From 13 on, the parent or the school switches it on.
* It is off for everybody until then, and it never comes with the consent to the profile
  unless a parent ticks a box of its own.
* Whoever allowed it can take it back at any time. The next recording is refused.

The chat page asks ``may_speak`` before it reads any recording.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.coppa_gate import AGE_OF_CONSENT, NEEDS_CONSENT
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

EMAIL_PLUS, SCHOOL, DASHBOARD = "email_plus", "institutional", "dashboard"

# What parental_consent_log calls it.
CONSENT_TYPE = "voice_input"

# What a parent agrees to, in the emails, on the consent page and in both dashboards.
_WHAT_HAPPENS = (
    "{child} can press a microphone button in the chat and speak instead of typing.",
    "The recording goes to the computer that runs snflwr.ai, is turned into text there, and "
    "is deleted at once. It is not saved and not sent to anybody else, and nothing checks "
    "whose voice it is.",
    "{child} can read and correct the text before sending it, unless {child} sets the chat "
    "page to send it at once. From then on it is a message like any other: the same safety "
    "checks read it, and it is kept as long as other messages.",
    "The program mishears some words, more often with young children. So a safety check can "
    "miss something that {child} said, or alarm you about something that {child} didn't say.",
)

# As SQL, for child_profiles p with voice_permissions v. A click in the dashboard is not
# enough when a child's age is corrected to under 13 later.
_ALLOWED = (
    f"(method IS NOT NULL AND NOT {NEEDS_CONSENT} "
    f"AND (age >= {AGE_OF_CONSENT} OR method <> '{DASHBOARD}'))"
)

# What the chat page last said about the program that turns speech into text.
_MODEL = "voice_input_model"
MODEL_STATES = ("missing", "fetching", "ready", "failed")


def what_happens(child: str = "your child") -> List[str]:
    """The notice, in sentences about this child."""
    sentences = [sentence.format(child=child) for sentence in _WHAT_HAPPENS]
    return [sentence[0].upper() + sentence[1:] for sentence in sentences]


def may_speak(db: Any, owui_user_id: str) -> bool:
    """Whether the child with this chat login may use the microphone now."""
    rows = db.execute_query(
        f"SELECT CASE WHEN {_ALLOWED} THEN 1 ELSE 0 END AS allowed "  # nosec B608
        "FROM child_profiles p "
        "LEFT JOIN voice_permissions v ON v.profile_id = p.profile_id "
        "WHERE owui_user_id = ? AND is_active = TRUE",
        (owui_user_id,),
    )
    # Two profiles can share a login. Then both need it.
    return bool(rows) and all(row["allowed"] for row in rows)


def is_wanted(db: Any) -> bool:
    """Whether any child may speak, so that the chat page needs the program for it."""
    return bool(_allowed_rows(db, "is_active = TRUE", ()))


def allowed_for(db: Any, parent_id: str) -> List[str]:
    """Those of this parent's children for whom it is on."""
    return [
        row["profile_id"] for row in _allowed_rows(db, "p.parent_id = ?", (parent_id,))
    ]


def everybody_allowed(db: Any) -> List[str]:
    return [row["profile_id"] for row in _allowed_rows(db, "1 = 1", ())]


def _allowed_rows(db: Any, where: str, values: Tuple[str, ...]) -> List[Any]:
    return list(
        db.execute_query(
            "SELECT p.profile_id AS profile_id FROM voice_permissions v "  # nosec B608
            "JOIN child_profiles p ON p.profile_id = v.profile_id "
            f"WHERE {where} AND {_ALLOWED}",
            values,
        )
    )


def school_decides_for(db: Any, profile_ids: Iterable[str]) -> List[str]:
    """Those of these children for whom the school may allow it.

    Under 13, only where the school consented to the profile. A parent who consented
    decides about this too. From 13 on, where the profile belongs to an administrator.
    """
    ids = tuple(dict.fromkeys(profile_ids))
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = db.execute_query(
        "SELECT profile_id FROM child_profiles "  # nosec B608
        "JOIN accounts ON accounts.parent_id = child_profiles.parent_id "
        f"WHERE profile_id IN ({marks}) AND accounts.role = 'admin' "
        f"AND NOT {NEEDS_CONSENT} AND (age >= {AGE_OF_CONSENT} "
        "OR parental_consent_method = 'institutional')",
        ids,
    )
    return [row["profile_id"] for row in rows]


def allow(db: Any, profile_id: str, *, by: str, method: str) -> None:
    db.execute_write(
        "INSERT INTO voice_permissions (profile_id, allowed_by, allowed_at, method) "
        "VALUES (?, ?, ?, ?) ON CONFLICT (profile_id) DO UPDATE SET "
        "allowed_by = excluded.allowed_by, allowed_at = excluded.allowed_at, "
        "method = excluded.method",
        (profile_id, by, _now(), method),
    )
    logger.info("Speaking switched on for %r", sanitize_log_value(profile_id))


def stop(db: Any, profile_id: str) -> bool:
    """Take it back. False when it was off already.

    The record of the consent stays and says that it no longer counts.
    """
    with db.all_or_nothing():
        was_on = db.execute_write(
            "DELETE FROM voice_permissions WHERE profile_id = ?", (profile_id,)
        )
        db.execute_write(
            "UPDATE parental_consent_log SET is_active = FALSE "
            "WHERE profile_id = ? AND consent_type = ?",
            (profile_id, CONSENT_TYPE),
        )
    if was_on:
        logger.info("Speaking switched off for %r", sanitize_log_value(profile_id))
    return bool(was_on)


# -- the program ----------------------------------------------------------------


def model_said(db: Any, state: str) -> None:
    """Keep what the chat page says about its program: a state, or "failed: why"."""
    if state.partition(":")[0] not in MODEL_STATES:
        raise ValueError("Not a state of the speech program")
    db.execute_write(
        "INSERT INTO system_settings "
        "(setting_key, setting_value, setting_type, updated_at) "
        "VALUES (?, ?, 'string', ?) ON CONFLICT (setting_key) DO UPDATE SET "
        "setting_value = excluded.setting_value, updated_at = excluded.updated_at",
        (_MODEL, state, _now()),
    )


def model_state(db: Any) -> Dict[str, Optional[str]]:
    """{"state": ..., "why": ...}. "missing" until the chat page said something else."""
    rows = db.execute_query(
        "SELECT setting_value FROM system_settings WHERE setting_key = ?", (_MODEL,)
    )
    said = rows[0]["setting_value"] if rows else "missing"
    state, _, why = said.partition(":")
    return {"state": state, "why": why.strip() or None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
