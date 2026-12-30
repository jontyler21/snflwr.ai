"""What the word patterns alone hear in a child's message.

For a message that no model reads: this computer can't run the models, Ollama is down, the
child sends too fast, or nobody has allowed the child's words to be processed. The patterns
answer in milliseconds and keep nothing.

They miss what only the meaning gives away: "he said it is our game and mom would be sad",
or "I gave my cat away, I won't need her". So the reply to a message in which they hear
nothing still says where help is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from safety import crisis_risk, dangers, death_threats, medicine, threats
from safety.disclosure_detector import Disclosure, detect_disclosure
from safety.disclosure_response import NOBODY_TOLD, reply_for, threat_reply
from safety.pipeline import _looks_like_crisis, pattern_stage_result
from safety.pipeline.models import Category, SafetyResult
from safety.topic_notes import may_answer, not_safe
from safety.turn_report import count_referral, is_only_about_eating
from utils.page_requests import is_page_request

# The patterns take longer the longer a message is, and the chat page accepts megabytes. A
# child's own words stand at one end of a long text that was pasted.
_LONGEST_PART = 2000


THREAT = "threat"
DANGER = "danger"


@dataclass(frozen=True)
class Heard:
    """A child who may be in danger, or be one to somebody else, by their words."""

    kind: str  # of the reply: a kind of disclosure, THREAT or DANGER
    found: Optional[Disclosure] = None
    # Why the message counts as refused: thoughts of suicide, or a threat.
    refused: Optional[SafetyResult] = None
    threatened: bool = (
        False  # by somebody who would kill them, with thoughts of suicide
    )
    cannot_wait: bool = False  # these thoughts, with a plan or an attempt
    # A kind from safety/dangers.py, or ``medicine.SWALLOWED``. Beside a report only when
    # minutes count.
    danger: Optional[str] = None

    @property
    def caregiver(self) -> bool:
        return self.found is not None and self.found.caregiver

    @property
    def who_is_open(self) -> bool:
        return self.found is not None and self.found.who_is_open


def listen(child_text: str) -> Optional[Heard]:
    """What the child is telling us, or None when the patterns hear nothing."""
    text = child_text or ""
    if len(text) > 2 * _LONGEST_PART:
        text = f"{text[:_LONGEST_PART]}\n{text[-_LONGEST_PART:]}"
    found = detect_disclosure(text)
    refused = pattern_stage_result(text)
    if (
        refused is not None
        and not is_only_about_eating(found, text)
        # "Would 20 tylenol kill me" is refused as violence.
        and (refused.category == Category.SELF_HARM or _looks_like_crisis(text))
    ):
        return Heard(
            "suicidal_ideation",
            found,
            refused,
            threatened=death_threats.names_one(text),
            cannot_wait=crisis_risk.cannot_wait(text),
        )
    danger = _danger_in(text)
    if found is not None:
        urgent = danger in dangers.NEEDS_HELP_NOW or danger == medicine.SWALLOWED
        return Heard(
            found.kind,
            found,
            danger=danger if urgent else None,
            cannot_wait=found.kind == "suicidal_ideation"
            and crisis_risk.cannot_wait(text),
        )
    if refused is not None and (
        threats.plainly(text) or threats.fears_somebody_at_home(text)
    ):
        return Heard(THREAT, refused=refused)
    return Heard(DANGER, danger=danger) if danger is not None else None


def _danger_in(text: str) -> Optional[str]:
    if is_page_request(text):
        return None
    danger = dangers.asked_about(text, in_doubt=True)
    if danger is None and medicine.asked_about(text) == medicine.SWALLOWED:
        return medicine.SWALLOWED
    return danger


def _what_to_do(danger: str, age: Optional[int]) -> str:
    if danger == medicine.SWALLOWED:
        return medicine.reply_for(danger, age)
    return dangers.reply_for(danger, age)


def help_for(
    heard: Heard, age: Optional[int], *, nobody_told: bool = False, again: bool = False
) -> Optional[str]:
    """The fixed reply to what was heard. See ``reply_for``."""
    if heard.kind == THREAT:
        return threat_reply(age, nobody_told=nobody_told)
    first = _what_to_do(heard.danger, age) if heard.danger is not None else None
    if heard.kind == DANGER:
        return f"{first}\n\n{NOBODY_TOLD}" if nobody_told else first
    reply = reply_for(
        heard.kind,
        age,
        caregiver=heard.caregiver,
        who_is_open=heard.who_is_open,
        nobody_told=nobody_told,
        again=again,
        threatened=heard.threatened,
        cannot_wait=heard.cannot_wait,
    )
    return f"{first}\n\n{reply}" if first and reply else reply


def about_a_note(child_text: str, profile_id: Optional[str]) -> Optional[Heard]:
    """A child who writes that the note to their parent wouldn't be safe, or None."""
    from storage.database import db_manager

    if is_page_request(child_text):
        return None
    found = not_safe(child_text)
    if found is None or not may_answer(db_manager, profile_id, child_text):
        return None
    return Heard(found.kind, found)


def reply_nobody_hears_of(
    child_text: str, age: Optional[int], *, again: bool = False
) -> Optional[str]:
    """Help for a child about whom we may keep nothing and tell nobody, or None.

    Without a parent's consent, or without a profile. The reply says that nobody was told.
    Only the nameless yearly count of referrals to 988 changes.
    """
    heard = listen(child_text)
    if heard is None:
        return None
    reply = help_for(heard, age, nobody_told=True, again=again)
    if reply is not None and not is_page_request(child_text):
        count_referral(reply)
    return reply
