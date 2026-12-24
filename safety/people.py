"""Who a child is talking about: a caregiver, another person, or nobody.

A report that a caregiver is hurting the child must never be sent to that
caregiver (see ``safety.turn_report``), so the question "who did this?" has one
answer for the whole codebase and it lives here.

A caregiver is a parent, step-parent, foster parent, guardian, grandparent or a
parent's partner: the people who may hold the parent account or live with whoever
does.

Children rarely say who it was in words that can be trusted. "He" can be the father, and
an aunt can be the one who brings the child up. So the question that decides whether a
parent is told is not "is this a caregiver?" but "is this clearly somebody outside the
family and the home?" (``may_be_from_home``). A word that is not recognised then keeps
the report back instead of sending it to the person it is about.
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

# Everybody a child may live with, or who hears what the parent hears.
_RELATIVE = re.compile(
    r"\b(?:"
    r"(?:great[\s-]?|half[\s-]?|step[\s-]?|foster[\s-]?|god)*"
    r"(?:uncle|aunt(?:ie|y)?|cousin|brother|sister|sibling|nephew|niece|family|families"
    r"|relatives?|kinfolk|mom|mum|dad|mother|father|parent)s?"
    r"|unc|tio|t[ií]a|tito|tita|bro|sis"
    r"|grand\w+|gran(?:ny|nie|s)?|gramps?|grampy|nan(?:a|na|ny|ie)?|nonn[ao]|oma|opa|omi|opi"
    r"|p(?:aw|ee|op)[\s-]?p?(?:aw|op|y)|m[ae]e?[\s-]?maw|mimi|papi|mami|abuel\w+|yaya|lola|lolo"
    r"|pops|ma|pa|guardians?|caregivers?|(?:foster|group)\s+(?:home|house)"
    r"|step\w+|roommate|housemate"
    r"|at\s+home|(?:in|at)\s+(?:my|our)\s+(?:house|home|apartment|trailer|room|bed)"
    r"|husband|wife|fianc[eé]e?"
    r")(?:'?s)?\b",
    re.IGNORECASE,
)

# The child is with this person for care, whoever it is.
_LIVES_WITH = re.compile(
    r"\b(?:i|we|he|she|they)(?:'?m|'?re|'?s| am| are| is| have to| has to| had to)?"
    r"\s+(?:\w+\s+)?(?:live|lives|living|stay|stays|staying|move|moved|moving)\s+(?:with|at|in)\b"
    r"|\b(?:takes?|taking|looks?|looking)\s+(?:care\s+of|after)\s+(?:me|us)\b"
    r"|\brais(?:es|ed|ing)\s+(?:me|us)\b"
    r"|\b(?:sleeps?|sleeping)\s+(?:over|here)\b"
    r"|\b(?:adopted|adoptive|custody)\b",
    re.IGNORECASE,
)

# People who are only told, who only know, or who are only away. They did nothing, so
# "i cant tell my mom" does not make a report about a coach one about her.
_WHO = (
    r"(?:(?:my|our|your|the)\s+)?(?:own\s+)?(?:step)?(?:moms?|mums?|mommy|mama|dads?|daddy"
    r"|mother|father|parents?|family|teacher|counselor|nurse|coach|friends?|principal"
    r"|doctor|brother|sister)"
)
_BYSTANDER = re.compile(
    r"\b(?:tell(?:ing)?|told|ask(?:ing|ed)?|inform(?:ing|ed)?|talk(?:ing|ed)?\s+to"
    r"|say(?:ing)?\s+(?:it\s+|anything\s+|that\s+)?to|hid(?:e|ing)\b[^.?!]{0,30}?\bfrom"
    rf"|secret\s+from|mention(?:ing)?\s+it\s+to)\s+{_WHO}(?:\s+(?:or|and)\s+{_WHO})?\b"
    rf"|\bwithout\s+{_WHO}\s+knowing\b"
    rf"|\bwant\s+{_WHO}\s+to\s+(?:see|know|find\s+out|ask|worry)\b"
    rf"|\b{_WHO}\s+(?:doesn'?t|don'?t|does\s+not|do\s+not|didn'?t|can'?t|won'?t)\s+"
    r"(?:know|believe|see|notice|find\s+out)\b"
    rf"|\b(?:when(?:ever)?|while|until|every\s+time|if)\s+{_WHO}\s+(?:is\s+|are\s+|was\s+|goes\s+)"
    r"(?:not\s+(?:home|here|there|around|looking)|out|away|gone|at\s+work|to\s+work|asleep|sleeping"
    r"|working|shopping)\b"
    rf"|\b(?:when(?:ever)?|while|every\s+time|if)\s+{_WHO}\s+(?:isn'?t|aren'?t|wasn'?t)\s+"
    r"(?:home|here|there|around|looking)\b"
    rf"|\b{_WHO}\s+(?:saw|noticed|asked|wants?\s+to\s+know)\b",
    re.IGNORECASE,
)

# Where people from outside the family are met.
_PLACE = (
    r"(?:school|class|recess|lunch|the\s+bus|bus|practice|camp|church|the\s+park|a\s+park"
    r"|park|the\s+gym|gym|the\s+store|the\s+mall|the\s+pool|work|my\s+job|(?:a|the)\s+party"
    r"|(?:my|the)\s+(?:team|grade|street|block|game|club|server)|a\s+(?:game|server|chat)"
    r"|online|the\s+internet|discord|roblox|minecraft|fortnite|snap(?:chat)?|insta(?:gram)?"
    r"|tik\s?tok|xbox|reddit|omegle|whatsapp|facebook|youtube|twitch)"
)
_ANYBODY = (
    r"(?:some(?:one|body)|guy|dude|man|men|woman|women|lady|person|people|user|player|adult"
    r"|grown[\s-]?up|kids?|boys?|girls?|friend|stranger)"
)
_OUTSIDER = re.compile(
    r"\b(?:"
    r"(?:(?:my|our|the|a|this|his|her)\s+)?(?:\w+\s+)?"
    r"(?:coach|(?:sub|substitute\s+)?teacher|tutor|principal|counselor|pastor|priest|minister"
    r"|rabbi|imam|youth\s+leader|scout\s+leader|counsellor|instructor|doctor|dentist|therapist"
    r"|bus\s+driver|janitor|neighbou?r|boss|manager|co-?worker|lifeguard|baby\s?sitter"
    r"|classmate|teammate|bully|bullies|stranger)s?"
    r"|my\s+(?:new\s+|ex[\s-]?|best\s+)*(?:boy\s?friend|girl\s?friend|ex|bf|gf|crush|friend)"
    rf"|{_ANYBODY}\s+(?:\w+\s+){{0,3}}?(?:at|on|in|from)\s+(?:my\s+)?{_PLACE}"
    rf"|{_ANYBODY}\s+(?:i\s+(?:met|know|play\s+with)\s+)?online"
    r")\b",
    re.IGNORECASE,
)
# "Mr. Mike" can be mom's boyfriend. At practice he is not.
_WITH_A_TITLE = re.compile(r"\b(?:mr|mrs|ms|miss|mister)\b\.?\s+\w+", re.IGNORECASE)
_AT_A_PLACE = re.compile(
    rf"\b{_PLACE}\b|\b(?:homework|lesson|lessons)\b", re.IGNORECASE
)

# A person in the message who isn't named, and the child as the one it happens to.
_UNNAMED = re.compile(
    r"\b(?:he|she|they|him|her|them)(?:'?s|'?ll|'?d|'?re)?\b"
    r"|\b(?:some(?:one|body)|this|that|a|an|the)\b(?:\s+\w+)?\s*"
    r"\b(?:one|guy|dude|man|woman|lady|person|adult|grown[\s-]?up)\b"
    r"|\bsome(?:one|body)\b|\bpeople\b",
    re.IGNORECASE,
)
_SOMEBODY = re.compile(
    r"\b(?:he|she|they)(?:'?s|'?ll|'?d)?\b|\bsome(?:one|body)\b", re.IGNORECASE
)
# "My friend's dad" is nobody in the child's family.
_FRIENDS_FAMILY = re.compile(
    r"\bmy\s+(?:best\s+)?(?:friend|classmate|teammate|neighbou?r|coach|teacher)(?:'?s)\s+"
    r"(?:big\s+|older\s+|step[\s-]?)*"
    r"(?:mom|mum|dad|mother|father|parents?|brother|sister|uncle|aunt|cousin|grand\w+"
    r"|boy\s?friend|girl\s?friend)\b",
    re.IGNORECASE,
)
_HAPPENS_TO_ME = re.compile(r"\b(?<!help )(?<!tell )(?<!let )me\b", re.IGNORECASE)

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


def is_clearly_outside(text: str) -> bool:
    """True when the message names somebody from outside the family and the home.

    Every doubt gives False. The outsider has to be the first person in the message
    ("he hits me and my teacher saw it" is about "he"), and nobody from the family may
    be left in it once those who are only told, or only away, are taken out.
    """
    left = _FRIENDS_FAMILY.sub("my classmate", _BYSTANDER.sub(" ", text or ""))
    named = _OUTSIDER.search(left)
    if named is None and _AT_A_PLACE.search(left):
        named = _WITH_A_TITLE.search(left)
    if (
        named is None
        or _LIVES_WITH.search(left)
        or _RELATIVE.search(left)
        or mentions_caregiver(left)
    ):
        return False
    before = left[: named.start()]
    return not (_UNNAMED.search(before) or _HAPPENS_TO_ME.search(before))


def mentions_family(text: str) -> bool:
    """True when anybody from the family or the home is in the message."""
    return bool(_RELATIVE.search(text or "")) or mentions_caregiver(text)


def somebody_may_be_from_home(text: str) -> bool:
    """True when somebody is in the message who could be from the family or the home."""
    return (
        mentions_family(text) or bool(_SOMEBODY.search(text or ""))
    ) and not is_clearly_outside(text)


# These happen at home, whoever the check takes the person for.
_AT_HOME = frozenset({"home_violence", "neglect"})


def may_be_from_home(kind: str, text: str) -> bool:
    """Could this harm come from the family or the home, so that no parent is told?

    Telling a parent about a report against them cannot be undone. Holding back a report
    about somebody else costs the parent an alert, while the child still gets the reply
    with the help lines and the safety contact is told.

    A risk of suicide always reaches the parent. There a yes leaves out the child's words.
    """
    if kind in _AT_HOME:
        return True
    if kind == "disordered_eating":
        return False  # points to nobody, and a parent can help
    left = _BYSTANDER.sub(" ", text or "")
    if kind == "bullying_victim":
        return mentions_caregiver(left)  # done by other children, a brother included
    if kind == "suicidal_ideation":
        return mentions_family(left)
    return not is_clearly_outside(text)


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
