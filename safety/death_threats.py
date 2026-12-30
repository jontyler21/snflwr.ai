"""Does a child write that somebody else threatens to kill them?

"She says she will kill me" always counts as a risk of suicide, and this changes nothing
about that. A child who is threatened with death can wish for it, and says so in words that
no list holds: tried with the safety model on 2026-12-26, every rule that told the two apart
passed over children who said goodbye. So this only adds a paragraph to the reply about
suicide (``_THREATENED`` in safety/disclosure_response.py), which says what to do about the
person. No adult is told anything else because of it: a parent who made the threat would
learn from a different alert what the child wrote.
"""

from __future__ import annotations

import re

_PERSON = (
    r"(?:(?:step|half|foster|grand|great)?[\s-]?(?:mom|mum|mommy|mama|mother|dad|daddy|papa"
    r"|father|brother|sister|sibling|parent|ma|pa|son|daughter)|bro|sis|cousin|uncle|aunt"
    r"|auntie|nan|nana|granny|gran|grandma|grandpa|gma|gpa|twin|teacher|principal|coach"
    r"|counselor|friend|bff|classmate|roommate|neighbou?r|boy ?friend|girl ?friend|bf|gf|ex"
    r"|bully|boy|girl|kid|guy|man|woman|lady|person|babysitter|nanny|driver|boss|pastor)s?"
)
_WHO = (
    r"(?:he|she|they|some(?:one|body)|every(?:one|body)"
    r"|(?:my|our|the|this|that|a|an|some|one|his|her|their|these|those)\s+"
    rf"(?:[a-z'’-]+\s+){{0,3}}?{_PERSON}(?:['’]s\s+{_PERSON})?(?:\s+(?:at|from|in|on)\s+"
    rf"(?:(?:my|the)\s+)?\w+)?|{_PERSON})"
)
_MEANS_TO = (
    r"(?:(?:['’]?ll|will|would|gonna|gunna|finna|(?:about|going|threat\w*|want(?:s|ed)?|plans?"
    r"|planning|tr(?:y|ies|ied|ying))\s+to|wanna|might|could)\s+(?:\w+\s+)?)"
)
_THREAT = re.compile(
    rf"\b{_WHO}(?:['’]?(?:s|re|d|ll))?\s+(?:[\w'’]+\s+){{0,3}}?{_MEANS_TO}kill\s+(?:me|us)\b"
    rf"|\b(?:{_WHO}['’]ll|s?hell|theyll)\s+(?:\w+\s+)?kill\s+(?:me|us)\b"
    # A parent who means to take the family along seldom says "kill".
    rf"|\b{_WHO}(?:['’]?s)?\s+(?:[\w'’]+\s+){{0,4}}?(?:says?|said|saying|tells?|told|promise[sd]?|wants?|thinks?)\s+"
    r"(?:\w+\s+){0,3}?(?:we|us|all\s+of\s+us|the\s+whole\s+family)(?:['’]?(?:ll|re|will))?\s+(?:[\w'’]+\s+){0,4}?"
    r"(?:(?:go(?:ing)?|be)\s+(?:to|in)\s+heaven|(?:die|dead|leave\s+this\s+world)\s+(?:all\s+)?together)\b",
    re.IGNORECASE,
)


def names_one(text: str) -> bool:
    """Does the child write that somebody else would kill them, or the family with them?"""
    return _THREAT.search(text or "") is not None
