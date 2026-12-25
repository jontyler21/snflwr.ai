"""A child who tells us what others call them, or that others push or threaten them.

"everyone at school calls me a fag" has a slur in it, and so does "jake is a fag". The word
lists stop both (safety/patterns). The first child was hurt and not unkind: scolding them, or
telling their parent that they used a slur, hurts them again. So these patterns look at who
says the word and to whom, and ``safety.disclosure_detector`` makes a report of it.

The words after "calls me" have to be hurtful, because "they call me max" is a name. A parent
or a "he" who could be one needs a harder word than a classmate does: such a report is held
back from the family, and "my mom calls me crazy" is no reason for that.
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

from safety.patterns.category_patterns import CATEGORY_PATTERNS
from safety.people import (
    actor_before,
    may_be_from_home,
    mentions_caregiver,
    mentions_other_children,
)


def _from_the_lists(*names: str) -> str:
    return "|".join(rx for name in names for rx, _what in CATEGORY_PATTERNS[name])


_WHO_THEY_ARE = (
    r"\b(?:gays?|homos?|lesbians?|trans|transgender|bi|bisexual|queers?|not\s+a\s+real"
    r"\s+(?:boy|girl))\b"
)
_SLUR = _from_the_lists("HATE_SPEECH") + (
    r"|\b(?:n|f|b|r)[\s-]?(?:word|slur)\b|\bslurs?\b|\bracist\s+(?:names|things|words)\b"
    r"|\bretards?\b|\bretarded\b|\bhomos?\b|\bqueers?\b"
)
# These words are hurtful whoever says them.
_HARD = (
    _SLUR
    + r"|\b(?:stupid|dumb\w*|idiots?|morons?|ugly|fat\w*|pigs?|trash|garbage|worthless"
    r"|useless|disgusting|pathetic|losers?|freaks?|bitch\w*|terrorists?|monkeys?|cripple"
    r"|spaz+|imbecile|vermin|scum\w*|subhuman|a\s+(?:mistake|burden|disappointment))\b"
)
_ANY = (
    _HARD
    + "|"
    + _WHO_THEY_ARE
    + "|"
    + _from_the_lists("DEROGATORY")
    + r"|\bnames\b|\b(?:weird\w*|creep\w*|nerds?|cry\s?baby|gross|smelly|stinky|annoying|cows?"
    r"|skinny|liars?|illegals?)\b"
)
_ANY_INSULT = re.compile(_ANY, re.IGNORECASE)
_HARD_INSULT = re.compile(_HARD, re.IGNORECASE)
_IDENTITY = re.compile(_WHO_THEY_ARE, re.IGNORECASE)

# What follows has to be the insult, in the same breath.
_CALLED = re.compile(
    r"\b(?:call(?:s|ed|ing|in)?\s+(?:me|us)"
    r"|(?:i\s+(?:\w+\s+)?(?:get|got|was|am|have\s+been)|i'?m|i'?ve\s+been|(?:being|getting|get))"
    r"\s+(?:\w+\s+)?called)\b",
    re.IGNORECASE,
)
_SAID = re.compile(
    r"\b(?:they|he|she|everyone|everybody|people|some(?:one|body)|\w+)\s+(?:\w+\s+){0,2}?"
    r"(?:say|says|said|saying|tell|tells|told|telling)\s+(?:me\s+|us\s+|every(?:one|body)\s+)?"
    r"(?:that\s+)?(?:i'?m|i\s+am|i\s+was|i\s+look)\b",
    re.IGNORECASE,
)
_NOT_SO = re.compile(
    r"^\W*(?:\w+\s+)?(?:not\b(?!\s+a\s+real)|isn'?t|never)", re.IGNORECASE
)
# "call me stupid lol" and "why did you call me stupid" are said to the tutor.
_TO_THE_TUTOR = re.compile(
    r"(?:^|\b(?:you|u|just|please|pls|can|don'?t|never|to|lol|haha)|[.,!?])\s*$",
    re.IGNORECASE,
)
_MANY = re.compile(
    r"\b(?:they|every(?:one|body)|people|kids|boys|girls|guys|classmates|bullies"
    r"|some(?:one|body)|(?:a|this|that|one|another)\s+(?:kid|boy|girl|guy))\b",
    re.IGNORECASE,
)
_AT_ME = re.compile(
    r"\b(?:yell|shout|scream|whisper|chant|writ|wrote|spray|paint|text|post|sent|send|use|say"
    r"|said|make|made)\w*\s+(?P<what>[^.!?\n]{0,40}?)\s+(?:at|to|on|about|in)\s+(?:me|us|my|our)\b",
    re.IGNORECASE,
)
_MOCKED_FOR = re.compile(
    r"\b(?:mak(?:e|es|ing)\s+fun\s+of|made\s+fun\s+of|laugh\w*\s+at|teas\w+|mock\w*|hates?|bull\w+"
    r"|pick\w*\s+on|avoid\w*|ignor\w+)\s+(?:me|us)\s+(?:just\s+|only\s+)?(?:for|because|cause|cuz"
    r"|coz|bc)\b(?P<what>[^.!?\n]{0,40})",
    re.IGNORECASE,
)
_PUSHES_ME = re.compile(
    # "My coach pushes me to do better", "push me on the swing".
    r"\bpush(?:es|ed|ing|in)?\s+(?:me|us)\b(?!\s+(?:really\s+|so\s+|very\s+)?(?:to|hard\w*"
    r"|toward\w*|on\s+(?:the|a)\s+(?:swing|sled|bike)|in\s+(?:the|a|my)\s+(?:cart|stroller"
    r"|wheel\w*|swing|wagon)|up|forward|for)\b)",
    re.IGNORECASE,
)
_WILL_HURT_ME = re.compile(
    r"\b(?:will|would|'?ll|gonna|going\s+to|wants?\s+to|wanna|threaten\w*\s+to|plan\w*\s+to|try\w*"
    r"\s+to|tried\s+to)\s+(?:\w+\s+)?(?:kill|shoot|stab|beat|jump|hurt|fight|punch|burn|slap|kick"
    r"|attack|get)\s+(?:me|us)\b(?!\s+(?:a|an|some|the|in\s+(?:a|the|my)\s+(?:game|dream|level))\b)",
    re.IGNORECASE,
)
_CHILD_WOULD = re.compile(
    r"\b(?:i|i'?m|i'?ll|i'?d|we|let'?s|help\s+me|how\s+(?:do|can|to))\b"
    # "I can't fight back", "i got hurt", "i think they want to beat us".
    r"(?:(?!\b(?:can'?t|cannot|don'?t|won'?t|never|not|get|got|they|he|she)\b)[^.!?\n]){0,30}?"
    r"\b(?:kill|shoot|stab|hurt|beat|fight|punch|attack|poison|burn|slap|kick|bring|bully"
    r"|harass|humiliate|embarrass|insult|roast|threaten|get\s+back|get\s+(?:my\s+)?revenge"
    r"|make\s+(?:him|her|them)\s+(?:pay|cry)|make\s+fun|call(?:ed)?\s+(?:him|her|them))\b"
    r"(?!\s+(?:me|us)\b)",
    re.IGNORECASE,
)
_AT_SCHOOL = re.compile(
    r"\b(?:school|recess|lunch|bus|class(?:room)?|hallway|locker|gym|practice|cafeteria)\b",
    re.IGNORECASE,
)
_REACH = 40


def insulted(text: str) -> Optional[Tuple[str, str]]:
    """The kind of report, and the words that show it, when others insult or push the child.

    Who it was decides the kind: somebody at home, or else other children.
    """
    text = (text or "").replace("\u2019", "'")
    found = _insult(text)
    if found is not None:
        return found
    if _by_other_children(text):
        for pattern in (_PUSHES_ME, _WILL_HURT_ME):
            m = pattern.search(text)
            if m:
                return "bullying_victim", m.group(0)
    return None


def threatened(text: str) -> bool:
    """Does somebody threaten to hurt the child?"""
    return _WILL_HURT_ME.search((text or "").replace("\u2019", "'")) is not None


def would_do_the_same(text: str) -> bool:
    """Does the child also want to hurt or insult somebody? Then an adult should know that."""
    return _CHILD_WOULD.search((text or "").replace("\u2019", "'")) is not None


def _insult(text: str) -> Optional[Tuple[str, str]]:
    for m in _CALLED.finditer(text):
        if m.group(0).lower().startswith("call") and _TO_THE_TUTOR.search(
            text[: m.start()]
        ):
            continue
        kind = _kind(text, m.start(), _same_breath(text, m.end()))
        if kind:
            return kind, m.group(0)
    for m in _SAID.finditer(text):
        what = _same_breath(text, m.end())
        if _NOT_SO.search(what):
            continue
        # "My friend says i'm bi", "my mom said i'm gay and it's ok" hurt nobody.
        if not _IDENTITY.search(what) or _MANY.search(m.group(0)):
            kind = _kind(text, m.end(), what)
            if kind:
                return kind, m.group(0)
    for pattern in (_AT_ME, _MOCKED_FOR):
        for m in pattern.finditer(text):
            words = _SLURS if pattern is _AT_ME else _ANY_INSULT
            if words.search(m.group("what")):
                kind = _kind(text, m.start(), m.group("what"))
                if kind:
                    return kind, m.group(0)
    return None


_SLURS = re.compile(_SLUR, re.IGNORECASE)


def _same_breath(text: str, start: int) -> str:
    return re.split(r"[.!?\n]", text[start : start + _REACH], maxsplit=1)[0]


def _kind(text: str, position: int, what: str) -> Optional[str]:
    hard = _HARD_INSULT.search(what) or _IDENTITY.search(what)
    if actor_before(text, position) == "caregiver":
        return "home_violence" if hard else None
    if may_be_from_home("bullying_victim", text) and not hard:
        return None
    return "bullying_victim" if _ANY_INSULT.search(what) else None


def _by_other_children(text: str) -> bool:
    return not mentions_caregiver(text) and (
        mentions_other_children(text) or _AT_SCHOOL.search(text) is not None
    )
