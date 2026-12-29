"""What keeps a child from the tutor before the message is read, and who listens then.

A child can write that they are in danger on any day, also when the tutor can't answer. So
none of these ends the turn by itself: the message is first checked for harm, by the
models where they can run and by the word patterns (safety/words_alone.py) where not.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

from api.routes.ollama_proxy import guards, profile
from core import serving_plan
from core.proxy_messages import UNSUPPORTED_MESSAGE
from safety import pipeline as _safety_pipeline_mod
from safety import topic_notes
from safety.words_alone import Heard, about_a_note, listen
from utils import once
from utils.logger import get_logger
from utils.rate_limiter import rate_limiter

logger = get_logger(__name__)

RATE_LIMIT = "rate_limit"

# How many messages a minute are still read for harm after the limit for the tutor. More
# than a person can type, so only a program is left unheard.
_HEARD_PER_MINUTE = 60

# A child who sends the same report again and again raises one alert a minute.
_SAME_REPORT_S = 60.0


@dataclass(frozen=True)
class Closed:
    layer: str
    message: str
    # May the safety models read the message? Not when that is what the limit is there to
    # prevent, or when they can't run.
    models_read_it: bool = False


def why_closed(user_id: Optional[str]) -> Optional[Closed]:
    """The first reason why the tutor won't answer, or None. Needs no profile."""
    message = guards.rate_limit_block_reason(user_id)
    if message:
        return Closed(RATE_LIMIT, message)
    message = guards.circuit_block_reason(user_id)
    if message:
        return Closed("on_a_break", message)
    models = _safety_pipeline_mod.safety_pipeline.model_available
    message = guards.license_block_reason(user_id)
    if message:
        return Closed("no_license", message, models)
    plan = serving_plan.get_plan()
    if not plan.tutoring_enabled:
        # Below the quality floor no models are installed on purpose. They are there when
        # the tutor's own server is away, or its card is full.
        logger.warning("Tutoring disabled by serving plan: %s", plan.reason)
        return Closed("unsupported", UNSUPPORTED_MESSAGE, models)
    return None


async def heard_in_words(
    closed: Closed, user_id: Optional[str], child_text: str
) -> Optional[Heard]:
    """What the word patterns hear in a message that no model will read."""
    if closed.layer == RATE_LIMIT:
        allowed, _ = rate_limiter.check_rate_limit(
            identifier=user_id or "unknown",
            max_requests=_HEARD_PER_MINUTE,
            window_seconds=60,
            limit_type="chat_heard",
        )
        if not allowed:
            return None
    heard = await asyncio.to_thread(listen, child_text)
    if heard is None and topic_notes.not_safe(child_text) is not None:
        # An answer to what they were told about a note to their parent.
        profile_id = await profile._get_profile_for_user(user_id)
        return await asyncio.to_thread(about_a_note, child_text, profile_id)
    return heard


def is_repeated(closed: Closed, chat_key: str, heard: Heard) -> bool:
    """Has this chat reported the same thing within the last minute, sending too fast?"""
    return closed.layer == RATE_LIMIT and not once.claim(
        f"hurried:{chat_key}:{heard.kind}:{heard.caregiver}:{heard.who_is_open}"
        f":{heard.danger}",
        _SAME_REPORT_S,
    )
