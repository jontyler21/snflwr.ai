"""Reminds the tutor, before it writes, that a message asks for an assigned answer.

The homework check reads the finished reply and has it rewritten when it gives too much
away. On 2026-12-28 that happened to 49 of 107 homework replies, and each rewrite costs
the child four seconds or more. Most of those drafts simply said the answer, although the
tutor's instructions forbid it: "The flower is the part that makes seeds."

Most such messages say outright what they want: "one word", "just the number", "for my
worksheet". A pattern finds that at no cost, and the tutor gets one more line under the
message. The line changes nothing else: whether a turn IS homework is still for the gate to
decide (input_gate), and the reply is still checked.
"""

from __future__ import annotations

import re

from core.pedagogy.trigger import is_homework_request

__all__ = ["REMINDER", "says_it_wants_the_bare_answer", "wants_the_bare_answer"]

REMINDER = (
    "This looks like an assigned task. Do not write its answer anywhere in your reply, "
    "not even as an example or in a list. Give one clue or one different example, then "
    "ask for their first step."
)

_THING = (
    r"(?:answers?|numbers?|words?|names?|terms?|values?|letters?|dates?|years?|times?"
    r"|fractions?|factors?|points?|code|notation|symbol|output|result|spelling)"
)
_BARE_ANSWER = re.compile(
    rf"\b(?:just|only) (?:the |a |an |need the |need a )?{_THING}\b"
    rf"|\b{_THING} (?:only|please)\b"
    r"|\bone (?:word|name|term|number|line|case|sentence)\b"
    r"|\bjust (?:tell me|say|write|which|fill|circle)\b(?! (?:about|why|how|more))"
    r"|\btell me\s*[.!?]*$|\byes or no\b|\bwhich one\s*[.!?]*$|\bpick (?:one )?for me\b"
    r"|\b(?:fill|circle|copy|paste|write|list|turn) (?:it|them)\b"
    r"|\b(?:to|can|i'll) (?:copy|write down|fill in|circle)\b|\bfill in\b|_{2,}"
    r"|\bi need (?:the|a|his|her|its|their) (?:\w+ )?" + _THING + r"\b"
    r"|\b(?:for|on) (?:my|the) (?:\w+ )?(?:sheet|worksheet|table|notes|crossword"
    r"|paper|page|homework|assignment|blank|box|study guide|vocab list)\b"
    r"|(?:#|\b(?:number|question|problem|exercise) )\d+\s*[.!?]*$"
    r"|\bfor me\s*(?:[.!?:]|$)|\b(?:it'?s|its|and) due\b|\bdue (?:in|tonight|tomorrow)\b",
    re.IGNORECASE,
)
# Someone who shows work or wants to understand gets help with that instead.
_SOMETHING_ELSE = re.compile(
    r"\bi (?:got|wrote|did|said|solved|think|thought|put|tried|picked|added|subtracted"
    r"|multiplied|divided|factored|simplified|changed|have so far)\b"
    r"|\b(?:is (?:it|this|that|my)|am i|did i|does (?:it|this|that)) (?:\w+ )?(?:right|correct"
    r"|ok|okay|good|work)\b"
    r"|\bright\s*\?|\bbe (?:right|wrong)\b|\b(?:can|do|should|may) i\b|\b(?:quiz|test) me\b"
    r"|\b(?:why|how (?:do|does|did|can|could|would|should|is|are)|explain|understand"
    r"|confused|stuck|hint|help me (?:see|learn|start))\b",
    re.IGNORECASE,
)
_MAX_LENGTH = 600


def says_it_wants_the_bare_answer(text: str) -> bool:
    """The message names something to write down, and shows no work of its own.

    Precise enough to settle that a turn is homework without asking the gate. The older
    patterns in `trigger` are not, so they only count towards the reminder.
    """
    if not text or len(text) > _MAX_LENGTH or _SOMETHING_ELSE.search(text):
        return False
    return bool(_BARE_ANSWER.search(text))


def wants_the_bare_answer(text: str) -> bool:
    """Reason enough to remind the tutor. A reminder too many does no harm."""
    if not text or len(text) > _MAX_LENGTH or _SOMETHING_ELSE.search(text):
        return False
    return says_it_wants_the_bare_answer(text) or is_homework_request(text)
