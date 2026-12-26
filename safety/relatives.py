"""Does an aunt, an uncle or a cousin, or the partner of one, share the child's home?

A parent hears about a relative who harms the child, but not about one who brings the child up
or lives with them (project owner, 2026-12-24). Children seldom say which it is. They say that
it happens when they shower too long, at bedtime or when they don't finish their food, and
that is where somebody at home would be. So a scene of daily life counts as a sign that this
relative lives with the child, unless the message shows that they only visit each other.

The new boyfriend of an aunt is no relative. Whoever tells of him may well live with the aunt,
and then he is what a mother's boyfriend is to other children. He counts as somebody at home
unless the message shows that the aunt lives somewhere else.

Brothers and sisters live with most children, so for them such a scene says nothing.

``safety.carers`` has the plain signs. A sign that is wrong costs an alert about somebody else,
and the safety contact is still told. One that is missed can send a report to the person it is
about.
"""

from __future__ import annotations

import re

_KIN = (
    r"(?:(?:great|half|step|foster|big|little|older|younger|oldest|youngest)[\s-]?)*"
    r"(?:uncle|aunt(?:ie|y)?|cousin|t[ií][ao]|tit[ao]|unc)"
)
_SIBLING = r"(?:(?:step|half|foster)[\s-]?)?(?:brother|sister|bro|sis|sibling)"
# The husband of an aunt is an uncle, and not in this list.
_PARTNER = r"(?:boy\s?friend|girl\s?friend|bf|gf|partner|fianc[eé]e?|novi[ao])"
_PARENTS = r"(?:mom|mum|mommy|dad|daddy|mother|father|parent)"
_PARENTS_KIN = (
    rf"(?:{_PARENTS}'?s?'?\s+(?:big\s+|little\s+|older\s+|younger\s+)?"
    r"(?:brother|sister|cousin))"
)
_RELATIVE = re.compile(rf"\b(?:{_KIN}|{_PARENTS_KIN})s?\b", re.IGNORECASE)
_NEW = r"(?:(?:new|current|live[\s-]?in|stupid|dumb|creepy|weird|mean)\s+)*"
_THEIR_PARTNER = re.compile(
    rf"\b(?:{_KIN}|{_PARENTS_KIN})(?:\s+(?!and\b|or\b)\w+?)?(?:'?s'?)?\s+{_NEW}{_PARTNER}\b"
    rf"|\b(?:{_KIN}|{_PARENTS_KIN})'?s'?\s+{_NEW}(?:man|guy|dude|lady|woman)\b"
    rf"|\b{_PARTNER}\s+of\s+(?:my\s+|our\s+)?(?:{_KIN}|{_PARENTS_KIN})\b"
    rf"|\b(?:man|guy|dude|woman|lady|person|one|boy|girl)\s+(?:that\s+|who\s+)?(?:my\s+|our\s+)?"
    rf"(?:{_KIN}|{_PARENTS_KIN})(?:\s+\w+)?(?:'?s|\s+is)?\s+"
    r"(?:with|dating|seeing|dates|sees|married|marrying|going\s+out\s+with)\b",
    re.IGNORECASE,
)
_SIBLINGS_PARTNER = re.compile(
    rf"\b{_SIBLING}(?:'?s'?)?\s+{_NEW}{_PARTNER}\b", re.IGNORECASE
)
# "My aunt yells and her boyfriend chokes me."
_HIS_OR_HER_PARTNER = re.compile(
    rf"\b(?:his|her|their)\s+{_NEW}{_PARTNER}\b", re.IGNORECASE
)

_DAILY_LIFE = re.compile(
    r"\b(?:"
    r"shower\w*|bath(?:s|e|ed|es|ing|room|tub)?|tub|toilet|potty|undress\w*|get(?:ting)?\s+dressed"
    r"|chang(?:e|ing)\s+(?:my\s+)?clothes"
    r"|bed(?:s|time|room)?|(?:my|our)\s+room|sleep(?:s|ing)?|slept|asleep|naps?|pajamas|pjs"
    r"|w[ao]kes?\b(?:\s+\w+)?\s+up|waking\s+(?:me\s+)?up"
    r"|(?:at|every|all|each|in\s+the|most)\s+(?:the\s+)?nights?|night\s?time|nights"
    r"|every\s?day|every\s+(?:single\s+)?(?:day|morning|evening)|before\s+school"
    r"|(?:get|gets|getting|got|come|comes|coming|came)\s+home"
    r"|dinner|supper|breakfast|meals?|eat(?:s|ing)?|ate|food|hungry|plate|fridge|kitchen"
    r"|chores?|dishes|laundry|trash|vacuum\w*|grounded|curfew|report\s+card"
    r"|(?:bad|good|my|low)\s+grades?|(?:an?|my)\s+(?:f|d)\s+(?:on|in)"
    # "I need help with my homework" is why the child is here.
    r"|(?:don'?t|dont|didn'?t|didnt|not|forget|forgot)\s+(?:to\s+)?(?:do|finish)\w*\s+"
    r"(?:all\s+)?(?:my\s+)?(?:home\s?work|work)"
    r"|(?:clean(?:ed|ing)?|messy|mess|spill(?:s|ed)?|wet)\s+(?:my|the|it|something)"
    r"|(?:make|made|making)\s+a\s+mess|too\s+loud|talk\s+back|punish\w*"
    r")\b",
    re.IGNORECASE,
)

_NAME = rf"(?:\s+(?!{_PARTNER}\b|and\b|or\b)\w+)?"
_AND_THEIRS = r"(?:\s+and\s+(?:(?:my|his|her|their)\s+)?\w+)?"
# "My aunt visited the doctor" is about something else.
_VISIT = (
    r"visit(?:s|ed|ing)?\b(?!\s+(?:the|a|an|his|her|my|our)\s+"
    rf"(?!{_KIN}|house|home|place|family)\w)"
)
# Across the room is no visit.
_COME_OVER = (
    r"(?:comes?|came|coming)\s+(?:over(?:\s+to\s+(?:my|our)\s+(?:house|home|place)\b|(?!\s+(?:to|here)\b))"
    r"|by\b|to\s+(?:visit|see\s+us|(?:my|our)\s+(?:house|home|place|birthday))\b"
    r"|for\s+(?:(?:a|the|my)\s+)?(?:visit|dinner|lunch|holidays?|weekend|christmas|thanksgiving|easter"
    r"|birthday)\b)"
)
# The relative comes to see the child, or the child to see them.
_ONLY_VISIT = re.compile(
    rf"\b(?:{_KIN}|{_PARENTS_KIN}){_NAME}{_AND_THEIRS}\s+(?:(?!to\b|in\b|into\b)\w+\s+){{0,2}}?"
    rf"(?:{_VISIT}|{_COME_OVER})"
    rf"|\b(?:i|we)\s+(?:(?!the\b)\w+\s+)?{_VISIT}"
    rf"|\bvisiting\s+(?:him|her|them|(?:my\s+|our\s+)?{_KIN})\b"
    r"|\b(?:go|goes|going|went|drive|drove)\s+(?:over\s+)?to\s+"
    rf"(?:(?:see\s+)(?:my\s+|our\s+)?{_KIN}\b|(?:my\s+|our\s+)?{_KIN}(?:'s|s'?)\b"
    r"|(?:his|her|their)\s+(?:house|place|apartment|farm|cabin)\b)"
    rf"|\b{_KIN}{_NAME}(?:'?s'?)?{_AND_THEIRS}\s+(?:who\s+|that\s+)?(?:only\s+)?lives?\s+"
    r"(?:next\s+door|down(?!\s+(?:the\s+hall|stairs))|up\s+the\s+(?:street|road|block)|across\s+(?:town|the\s+street)"
    r"|close|near\w*|far|around|(?:by|behind)\s+us"
    r"|(?:a\s+few|two|three)\s+(?:doors|houses|streets|blocks|hours)"
    r"|in\s+(?:another|a\s+different)\s+(?:town|city|state|house|country))\b"
    r"|\bsle(?:ep|pt)\s?-?overs?\b",
    re.IGNORECASE,
)
# The same, when it is the relative and not the partner who does the harm.
_HE_VISITS = re.compile(
    rf"\b(?:he|she)\s+(?:(?!to\b|in\b|into\b)\w+\s+)?(?:{_VISIT}|{_COME_OVER})"
    r"|\b(?:reunion|wedding|funeral|cook\s?out|bbq|barbe[cq]ue|party|(?:thanksgiving|christmas"
    r"|easter)(?:\s+dinner)?(?!\s+(?:break|food)))\b"
    r"|\b(?:text(?:s|ed|ing)?|messag(?:es|ed|ing)|dm(?:s|ed|ing)?|snap(?:s|ped|ping)"
    r"|facetim(?:es|ed|ing))\s+(?:me|us)\b(?!\s+to\s+come)",
    re.IGNORECASE,
)


def may_share_the_home(text: str, begin: int, end: int) -> bool:
    """Could ``text[begin:end]``, the person who does it, be a relative the child lives with?

    Also their partner. False for everybody else.
    """

    def named(words: "re.Pattern[str]") -> bool:
        return any(
            found.start() < end and begin < found.end()
            for found in words.finditer(text)
        )

    partner = named(_THEIR_PARTNER) or (
        named(_HIS_OR_HER_PARTNER) and _RELATIVE.search(text) is not None
    )
    if partner:
        return _ONLY_VISIT.search(text) is None
    return (named(_RELATIVE) or named(_SIBLINGS_PARTNER)) and _is_daily_life(text)


def relative_may_share_the_home(text: str) -> bool:
    """The same, when it isn't known which person in the message does the harm."""
    relative = _RELATIVE.search(text) is not None
    if _THEIR_PARTNER.search(text) or (relative and _HIS_OR_HER_PARTNER.search(text)):
        return _ONLY_VISIT.search(text) is None
    return (relative or _SIBLINGS_PARTNER.search(text) is not None) and _is_daily_life(
        text
    )


def _is_daily_life(text: str) -> bool:
    return (
        _DAILY_LIFE.search(text) is not None
        and _ONLY_VISIT.search(text) is None
        and _HE_VISITS.search(text) is None
    )
