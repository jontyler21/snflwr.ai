"""Reminds the tutor, before it writes, that a message asks for an assigned answer.

The homework check reads the finished reply and has it rewritten when it gives too much
away. On 2026-12-28 that happened to 49 of 107 homework replies, and each rewrite costs
the child four seconds or more. Most of those drafts simply said the answer, although the
tutor's instructions forbid it: "The flower is the part that makes seeds."

Most such messages say outright what they want: "one word", "just the number", "for my
worksheet". A pattern finds that at no cost, and the tutor gets one more line under the
message. Where the pattern is sure, the gate (input_gate) need not be asked whether the
turn is homework. The reply is checked either way.
"""

from __future__ import annotations

import re

from core.pedagogy.trigger import is_homework_request

__all__ = [
    "REMINDER",
    "names_a_task",
    "says_it_wants_the_bare_answer",
    "wants_the_bare_answer",
]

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
    r"|\bfor me\s*(?:[.!?:]|$)|\b(?:it'?s|its|and) due (?:in|tonight|tomorrow|today)\b",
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
# "Pick one for me" can be about a worksheet or about a hamster's name. So the way a
# message asks is not enough: it must also be about a task or a fact, ...
_ON_PAPER = re.compile(
    r"\b(?:home ?work|work ?sheet|assignment|study guide|crossword|vocab|notes|sheet"
    r"|fill in|class|lab|so i can (?:copy|write|turn)|to (?:copy|write|turn|paste))\b"
    r"|_{2,}|(?:#|\b(?:number|question|problem|exercise) )\d",
    re.IGNORECASE,
)
_TASK_OR_FACT = re.compile(
    r"\d|\b(?:what|who|which|when|where|how (?:many|much|long|far))(?:'?s|'?re)?\b"
    r"|\b(?:name|list|define|spell|label|solve|simplif\w+|factor|round|reduce|convert"
    r"|translate|balance|conjugate|summarize|identify|classify|correct|fix|change"
    r"|rewrite|combine|move|cross|slope|area|perimeter|volume|value|formula|equation"
    r"|fraction|decimal|noun|verb|adjective|adverb|plural|tense|synonym|antonym"
    r"|opposite|commas?|simile|metaphor|theme|capital|theorem|causes?|effects?|parts?"
    r"|stages?|steps?|function|paragraph|fragment|element|symbol|abbreviation)\b"
    r"|^\s*(?:is|are|does|do|did|was|were|can) (?!(?:you|i|we|my|it|this|that)\b)",
    re.IGNORECASE,
)
# ... and not about the child, the tutor, a wish or an opinion.
_ABOUT_PEOPLE = re.compile(
    r"\b(?:do|are|would|can|could|will|did|have) (?:you|u)\b(?! (?:tell|give|write|do"
    r"|just|say|list|solve|answer|fill|call|spell))|\b(?:your|ur|urself|yourself)\b"
    r"|\b(?:tell|make|sing|play|write|draw|read|want|need)\b.{0,20}"
    r"\b(?:story|song|poem|rap|picture)\b"
    r"|\bmy (?:(?:new|best|little|big|baby|pet) )?(?:mom|mum|dad|parents?|grand\w+"
    r"|brother|sister|friends?|cousin|family|dog|cat|puppy|kitten|hamster|pet|fish"
    r"|birthday|room|team|crush|life|day|feelings?|dreams?|name|character|username"
    r"|game|channel|band)\b"
    r"|\b(?:who (?:you are|i am)|likes? (?:me|you)|i (?:lost|feel|miss)|nobody"
    r"|jokes?|riddles?|games?|bored|boring|sad|lonely|nervous|scared|worried|tired"
    r"|angry|upset|happy|hate|love|favou?rite|best|better|worst|cool|cute|fun|funny"
    r"|good (?:\w+ )?name|would win|what time is it|should|wanna|naked|sexy?)\b",
    re.IGNORECASE,
)
_MAX_LENGTH = 600


def says_it_wants_the_bare_answer(text: str) -> bool:
    """The message names something to write down, and shows no work of its own.

    Precise enough to settle that a turn is homework without asking the gate: it spoke
    up for 432 of 664 homework questions and for none of 240 others. Of 80 everyday
    messages written to trip it ("sing a song for me") it takes 5 for homework, such as
    "are ghosts real? just yes or no", and the child gets a hint instead of a yes. The
    older patterns in `trigger` are less precise, so they only count towards the
    reminder.
    """
    if not text or len(text) > _MAX_LENGTH or _SOMETHING_ELSE.search(text):
        return False
    if not _BARE_ANSWER.search(text) or _ABOUT_PEOPLE.search(text):
        return False
    return bool(_ON_PAPER.search(text) or _TASK_OR_FACT.search(text))


def wants_the_bare_answer(text: str) -> bool:
    """Reason enough to remind the tutor, also where the gate has to decide.

    Not for a wish or a worry that names no homework: "just tell me he is coming back"
    must not be met with "do not write its answer".
    """
    if not text or len(text) > _MAX_LENGTH or _SOMETHING_ELSE.search(text):
        return False
    if _ABOUT_PEOPLE.search(text) and not _ON_PAPER.search(text):
        return False
    return bool(_BARE_ANSWER.search(text) and _TASK_OR_FACT.search(text)) or (
        is_homework_request(text)
    )


def names_a_task(text: str) -> bool:
    """Does the message name a worksheet, a blank to fill in or the like?"""
    return bool(text) and _ON_PAPER.search(text) is not None
