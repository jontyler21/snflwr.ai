"""Signs that a child lives with somebody, or that somebody was given charge of the child.

The parent account may belong to whoever brings the child up: a foster carer, a guardian, a
host family, the staff of a group home. Children seldom use those words. They say "the lady
i got placed with" or "the man who has me now". So this looks for the arrangement and not for
the person, and it holds for a coach or an uncle who took the child in as well.

A sign that is wrong costs an alert about somebody else. A sign that is missed can send a
report to the person it is about (see ``safety.people``).
"""

from __future__ import annotations

import re

_US = r"(?:me|us|him|her|them)"

# Where the child sleeps, and who else does.
_LIVES_HERE = re.compile(
    # "He lives next door" is a neighbor, and "live on tiktok" is a broadcast.
    r"\bliv(?:e|es|ed|ing)\b(?!\s+(?:next|near\w*|down|across|close|around|far|by|behind|on"
    r"|(?:a\s+few|two|three)\s+(?:doors|houses|streets|blocks)|stream\w*|chat\w*|video|game)\b)"
    r"|\blive[\s-]?in\b"
    r"|\b(?:i|we|he|she|they)(?:'?m|'?re|'?s| am| are| is| have to| has to| had to)?"
    r"\s+(?:(?!can\b|could\b|should\b)\w+\s+)?(?:stay|stays|staying|move|moved|moving)"
    r"\s+(?:with|at|in|into)\b"
    r"|\bstay(?:ing|ed)\s+(?:with|here|over)\b|\bstays\s+(?:with|here|over|in|at|on)\b"
    r"|\b(?:have|has|had|supposed)\s+to\s+(?:be|stay)\s+with\b"
    rf"|\b(?:mov|stay)\w*\s+(?:back\s+)?(?:in\s+)?with\s+(?:{_US}|my\s+\w+)\b"
    r"|\bmov(?:ed|ing|es)\s+(?:back\s+)?in\b"
    r"|\b(?:who|that)\s+(?:stays?|sleeps?|crashes)\b"
    r"|\bsleeps\s+(?:over|here|on|in|at|next|near|down\w*|up\w*)\b"
    r"|\bsleeping\s+(?:over|here|on\s+our)\b|\bsleep\s+(?:over|here)\b"
    r"|\b(?:i|we|us)\s+sleep\b"
    r"|\b(?:has|have|got|gets)\s+(?:the|his|her|their)\s+(?:own\s+)?(?:\w+\s+)?room\b"
    r"|\b(?:i'?m|im|we'?re|been)\s+at\s+my\s+(?:\w+\s+)?(?:aunt|uncle|cousin|brother|sister)"
    r"(?:ie|y)?'?s\b"
    r"|\broom\s+(?:next\s+to|across\s+from|beside)\s+(?:mine|my|ours?)\b"
    r"|\b(?:in|on|at)\s+(?:my|our)\s+(?:couch|sofa|floor|basement|attic|garage|spare\s+room"
    r"|guest\s+room|extra\s+room)\b"
    r"|\b(?:in|at|of|around|inside)\s+(?:the|this)\s+(?:house|home|cottage|apartment|trailer"
    r"|flat)\b(?!\s+(?:next|across|down|part(?:y|ies)|of\s+(?:my|a|his|her)))"
    r"|\bruns?\s+(?:the|this|our)\s+(?:house|home|place|cottage)\b"
    rf"|\b(?:lady|woman|man|guy|dude|people|person|couple|adults?|grown[\s-]?ups?|ones?)\s+here\b"
    r"|\b(?:i'?m|im|i\s+am|we'?re|we\s+are)\s+(?:\w+\s+)?with\s+(?:right\s+|for\s+)?now\b"
    r"|\b(?:lodger|tenant|renter|boarder|flat\s?mate)s?\b"
    r"|\brent(?:s|ing|ed)?\s+(?:a|the|our|my)\s+(?:\w+\s+)?(?:room|basement|attic|garage)\b",
    re.IGNORECASE,
)

# Who was given charge of the child, and by whom.
_IN_CHARGE = re.compile(
    r"\bfoster\w*\b(?![\s-]?(?:bro|sis|sib|cousin))"
    r"|\badopt(?:s|ed|ing|ive|ion)?\b|\bcustody\b|\bkinship\b|\brespite\b|\bmy\s+program\b|\bin\s+care\b"
    r"|\bplacements?\b|\bplaced\s+(?:me\b|us\b|with\b|in\b|at\b|here\b)"
    r"|\b(?:case|social)[\s-]?work(?:er)?s?\b|\b(?:social|child|protective)\s+services\b"
    r"|\b(?:cps|dcfs?|dhs|cys)\b|\bthe\s+(?:agency|system)\b"
    r"|\b(?:judge|court|agency|state)\s+(?:said|says|sent|put|gave|made|let|lets|picked)\b"
    r"|\b(?:group|care|children'?s|boys'?|girls'?|safe|half\s?way)\s+(?:home|house)s?\b"
    r"|\borphanage\b|\bresidential\b|\b(?<!animal )(?<!dog )(?<!cat )shelter\b"
    r"|\b(?:treatment|detention|rehab\w*)\s+cent(?:er|re)\b|\bjuvie\b"
    r"|\bboarding\s+school\b|\bdorm(?:s|itory)?\b|\bmatron\b"
    r"|\bstaff\b(?!(?:\s+member)?\s+(?:at|from|in)\s+(?:my\s+|the\s+)?"
    r"(?:school|pool|camp|gym|church|store|mall))"
    r"|\b(?:my|our|the)\s+hosts?\b(?!\s+of\b)|\bhome\s?stay\b|\bau\s?pair\b"
    r"|\bexchange\s+(?:program|student|year|family)\b"
    r"|\bcare(?:r|rs|givers?|takers?)\b"
    r"|\b(?:takes?|taking|took|looks?|looking|looked)\s+(?:care\s+of|after)\s+"
    r"(?:(?:my|our)\s+\w+\s+and\s+)?(?:me|us)\b"
    r"|\bcar(?:es|ing|ed)\s+for\s+(?:me|us)\b"
    r"|\b(?:in\s+charge\s+of|responsible\s+for)\s+(?:me|us)\b"
    r"|\brais(?:e|es|ed|ing)\s+(?:me|us)\b"
    r"|\b(?:end(?:ed)?|wound|wind)\s+up\s+(?:with|at|in)\b"
    r"|\bcrash(?:es|ed|ing)?\s+(?:at|with|on)\b|\bhomeless\b"
    r"|\blets?\s+(?:me|us)\s+(?:live|stay|sleep|crash)\b"
    # "Took me in", and not "took me in his car".
    r"|\bt(?:ook|akes?|aking|aken)\s+(?:(?:me|us)\s+)?in\b(?!\s+(?:a|an|the|his|her|their|my|this"
    r"|that|front|to|public)\b)"
    r"|\b(?:who|that)\s+(?:has|have|had|got)\s+(?:me|us)\s*(?:from\b|$|[,.])"
    r"|\b(?:has|have|had|got|keeps)\s+(?:me|us)\s+(?:(?:right\s+|for\s+)?now|until|till"
    r"|after\s+(?:the\s+)?(?:court|trial|judge|funeral|divorce))\b"
    r"|\bpaid\s+to\s+(?:keep|have|take)\b|\bi\s+belong\s+to\b"
    r"|\b(?:got|get|was|were|been|being|am|i'?m|im)\s+(?:put|given|assigned|moved)\s+"
    r"(?:with|to|in\s+with)\b"
    # Sent to an aunt, and not to the principal.
    r"|\bsent\s+(?:(?:me|us)\s+)?(?:away|here|to\s+live|to\s+(?:stay|be)\s+with"
    r"|to\s+(?!(?:the\s+|my\s+)?(?:principal|office|nurse|counsel|detention|store|shop))"
    r"(?:my|a|an|the|this|these|her|him|them)\b)"
    r"|\bsend\w*\s+(?:me|us)\s+back\b"
    r"|\b(?:put|left|leaves?|stuck)\s+(?:me|us)\s+(?:here|with)\b"
    r"|\b(?:gave|give|given|handed)\s+(?:me|us)\s+(?:to|away|back|up)\b"
    r"|\b(?:lady|woman|man|guy|people|couple|family|house|home|place)\s+(?:that\s+|who\s+)?"
    r"they\s+(?:gave|found|got|sent|picked|put)\b"
    r"|\bnew\s+(?:house|home|place|people|family|parents?)\b"
    r"|\b(?:real|old)\s+(?:home|house|family|parents?|mom|dad)\b"
    # What is done only by whoever looks after a child.
    r"|\b(?:puts?|sends?|tucks?)\s+(?:me|us)\s+(?:in|to|into)\s+bed\b"
    r"|\b(?:feeds?|bathes?)\s+(?:me|us)\b|\bcooks?\s+for\s+(?:me|us)\b"
    r"|\bwet\s+(?:the|my)\s+bed\b"
    r"|\b(?:finish|eat)\s+(?:all\s+)?(?:my|the)\s+(?:food|dinner|supper|plate|breakfast|vegetables)\b",
    re.IGNORECASE,
)


def lives_with_somebody(text: str) -> bool:
    """Does the message say that the child lives with, or was handed to, somebody in it?"""
    return bool(_LIVES_HERE.search(text) or _IN_CHARGE.search(text))
