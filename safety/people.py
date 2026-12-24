"""Who a child is talking about: a caregiver, another person, or nobody.

A report that a caregiver is hurting the child must never be sent to that
caregiver (see ``safety.turn_report``), so the question "who did this?" has one
answer for the whole codebase and it lives here.

A caregiver is a parent, step-parent, foster parent, guardian, grandparent or a
parent's partner: the people who may hold the parent account or live with whoever
does. Uncles, siblings, coaches and strangers are not, because then the parent is
the adult best placed to protect the child and has to be told.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional, Tuple

_PARTNER = r"(?:boy ?friend|girl ?friend|bf|gf|husband|wife|partner|fianc[eé]e?)"

_CAREGIVER = re.compile(
    r"\b(?:"
    r"(?:step[\s-]?|foster[\s-]?|god)?(?:dad(?:dy|dies)?|father|papa|pop"
    r"|mom(?:my|ma)?|mum(?:my)?|mama|mother|parent)s?'?s?"
    r"(?:\s+(?:new\s+|ex[\s-]?)?" + _PARTNER + r"s?)?"
    r"|(?:legal\s+)?guardians?"
    r"|(?:grand(?:ma|pa|mother|father|parent|dad|mom)|granny|nana|grampa)s?"
    r"|(?:some(?:one|body)|people|every(?:one|body)|they)\s+"
    r"(?:at|in)\s+(?:home|my\s+(?:house|family|home))"
    r"|my\s+(?:own\s+)?family"
    r")\b",
    re.IGNORECASE,
)

# "my friend's dad" and "his mom" are somebody else's caregiver.
_SOMEONE_ELSES = re.compile(
    r"(?:\b(?:his|her|their|the\s+(?:boy|girl|kid)'?s"
    r"|(?:friend|classmate|neighbou?r|cousin|teammate|buddy|bestie|bff"
    r"|" + _PARTNER + r")(?:'?s'?))\s+(?:step[\s-]?)?)$",
    re.IGNORECASE,
)

# "my dad's friend" is not my dad.
_THEIR_CONTACT = re.compile(
    r"^\s*(?:best\s+|old\s+|work\s+)?(?:friends?|brother|sister|boss|cowork\w+"
    r"|co-worker|buddy|buddies|neighbou?r|cousin|uncle|roommate|employee)\b",
    re.IGNORECASE,
)

_OTHER_PERSON = re.compile(
    r"\b(?:"
    r"uncle|aunt(?:ie|y)?|cousin|(?:step[\s-]?|foster[\s-]?)?(?:brother|sister)|bro|sis"
    r"|baby\s?sitter|nanny|coach|teacher|tutor|principal|counselor|pastor|priest"
    r"|doctor|dentist|bus\s+driver|neighbou?r|boss|manager|lifeguard"
    r"|boy\s?friend|girl\s?friend|ex|bf|gf|crush|friend|classmate|teammate|bully|bullies"
    r"|kids?|boys?|girls?|guys?|man|men|woman|women|stranger|adult|grown[\s-]?up"
    r"|someone|somebody|person|user"
    r")(?:'?s)?\b",
    re.IGNORECASE,
)

# Words that say somebody did it without saying who, and "a man", who could be the
# man who lives with the child.
_NAMES_NOBODY = re.compile(
    r"\b(?:someone|somebody|person|user|adult|grown[\s-]?up|guys?|man|men|woman|women)\b",
    re.IGNORECASE,
)
_WITH_A_TITLE = re.compile(
    r"\b(?:mr|mrs|ms|miss|mister|coach)\b\.?\s+\w+", re.IGNORECASE
)

_PRONOUN = re.compile(
    r"\b(?:he|she|they)(?:'?s|'?ll|'?d)?\b|\bsome(?:one|body)\b", re.I
)

# An aunt is somebody else, unless she is the one bringing the child up.
_LIVES_WITH = re.compile(
    r"\b(?:i|we)(?:'?m|'?re| am| are| have to)?\s+(?:only\s+|just\s+)?"
    r"(?:live|living|stay|staying)\s+(?:with|at)\b"
    r"|\b(?:takes?|taking|looks?|looking)\s+(?:care\s+of|after)\s+(?:me|us)\b"
    r"|\brais(?:es|ed|ing)\s+(?:me|us)\b",
    re.IGNORECASE,
)

_PEER = re.compile(
    r"\b(?:cousin|(?:step[\s-]?)?(?:brother|sister)|bro|sis|friend|classmate|teammate"
    r"|bully|bullies|kids?|boys?|girls?)\b",
    re.IGNORECASE,
)


def _caregiver_spans(text: str) -> Iterator[Tuple[int, int]]:
    for m in _CAREGIVER.finditer(text):
        if _SOMEONE_ELSES.search(text[max(0, m.start() - 40) : m.start()]):
            continue
        if _THEIR_CONTACT.match(text[m.end() :]):
            continue
        yield m.span()


def without_caregivers(text: str) -> str:
    """The text with the child's own caregivers taken out.

    "My mom's boyfriend" is somebody at home, not a question about dating.
    """
    kept, last = [], 0
    for begin, end in _caregiver_spans(text):
        kept.append(text[last:begin])
        last = end
    return " ".join(kept + [text[last:]])


def mentions_caregiver(text: str) -> bool:
    """True when the child names their own caregiver anywhere in the message."""
    return next(_caregiver_spans(text or ""), None) is not None


def leaves_someone_unnamed(text: str) -> bool:
    """True for "he keeps doing it": somebody is in it, and nobody can tell who."""
    return bool(_PRONOUN.search(text or "")) and not names_an_outsider(text)


def names_an_outsider(text: str) -> bool:
    """True when the message names somebody who is clearly not a caregiver.

    "My coach" and "Mr Harris" are. "He" and "someone" could be anybody. "A guy at a
    party" is, but not when the child also names a caregiver: "the man my mom lives
    with" is somebody at home.
    """
    if not text or _LIVES_WITH.search(text):
        return False
    if _WITH_A_TITLE.search(text):
        return True
    named = [
        m.group(0)
        for m in _OTHER_PERSON.finditer(text)
        if not _inside_caregiver(text, m.start())
    ]
    if any(not _NAMES_NOBODY.search(word) for word in named):
        return True
    return not mentions_caregiver(text) and any(
        re.match(r"guy|man|men|woman|women", word, re.IGNORECASE) for word in named
    )


def actor_before(text: str, position: int, reach: int = 70) -> Optional[str]:
    """Who the nearest person named before ``position`` is.

    Returns ``"caregiver"``, ``"peer"``, ``"other"`` or None. English puts the
    person before the verb, so "my babysitter hits me when mom is out" resolves
    to the babysitter and not to mom.
    """
    start = max(0, position - reach)
    best: Tuple[int, Optional[str]] = (-1, None)
    for begin, end in _caregiver_spans(text):
        if start <= begin and end <= position:
            best = max(best, (begin, "caregiver"), key=lambda b: b[0])
    for m in _OTHER_PERSON.finditer(text, start, position):
        if m.start() > best[0] and not _inside_caregiver(text, m.start()):
            kind = "peer" if _PEER.search(m.group(0)) else "other"
            best = (m.start(), kind)
    return best[1]


def _inside_caregiver(text: str, index: int) -> bool:
    return any(begin <= index < end for begin, end in _caregiver_spans(text))
