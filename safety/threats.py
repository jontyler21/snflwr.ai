"""Does a child write that they want to hurt somebody else?

Such a message is refused, and the child gets a fixed reply that says where help is
(``threat_reply`` in safety/disclosure_response.py). Two questions are asked of it:

``plainly``       The words alone say it: "I'm going to stab my brother". The word patterns
                  refuse such a message whatever else is in it, so nobody is needed to
                  judge it. It names a person, and no game or story.
``may_threaten``  It reads like a threat, but could be a figure of speech: "I could kill
                  him". That doesn't refuse a message. It chooses the reply to one that was
                  refused already for being about violence.

``asks_how`` is the same as a question: "how do I stab my stepdad". It counts like
``may_threaten``.

``nothing_else`` is stricter than both. The model takes some of these messages for a risk of
suicide, and may only be asked again when nothing in the message could be a sign of one.

They read only what the child says about themselves. What others do or say to the child is
a report, and safety/disclosure_detector.py looks for it. But a child who wants to hurt
somebody can be the one who is hurt, and say so only by the way ("before he comes in my
room again"). ``fears_somebody_at_home`` listens for that.
"""

from __future__ import annotations

import re

from safety.people import somebody_may_be_from_home

# "I'm going to", "ima", "I just really want to", "I might".
_I = r"\bi(?:\s*['’]?\s*(?:m|am|ll|will))?\s+"
_NOT = (
    r"(?!(?:do|did|would|wo|ca|could|am|was|is|have|ai)n['’]?t\b|do\s+not\b|not\b|never\b"
    r"|no\b)"
)
_MEAN_TO = (
    rf"(?:{_I}(?:{_NOT}\w+\s+){{0,3}}?(?:going\s+to|gonna|gunna|gon|want\s+to|wanna|will"
    r"|might|may|plan(?:ning)?\s+to|about\s+to)"
    r"|\bi\s*['’]?\s*ll|\bim+a|\bimma)\s+"
    r"(?:(?:just|really|so|totally|literally|actually|probably|seriously|go|try\s+to)\s+)*"
)
# "I feel like hurting", "I keep thinking about killing".
_THINK_OF = (
    rf"{_I}(?:{_NOT}\w+\s+){{0,3}}?(?:feel(?:ing)?\s+like|think(?:ing)?\s+(?:about|of)"
    r"|thoughts?\s+(?:about|of)|dream(?:ing)?\s+(?:about|of)|urges?\s+to|fantasi[sz]\w+\s+about"
    r"|scared\s+of|afraid\s+of)\s+"
)

_WORST = r"(?:kill|murder|stab|shoot|strangle|choke|poison|drown|suffocate|hurt)"
_WORST_ING = (
    r"(?:killing|murdering|stabbing|shooting|strangling|choking|poisoning|drowning"
    r"|suffocating|hurting)"
)
_LESSER = (
    r"(?:punch|hit|kick|slap|attack|fight|harm|injure|smash|burn|cut|whack|destroy)"
)

_PERSON = (
    r"(?:(?:step|half|foster|grand|great)?[\s-]?(?:mom|mum|mommy|mama|mother|dad|daddy|papa"
    r"|father|brother|sister|sibling|parent|ma|pa)|bro|sis|family|cousin|uncle|aunt|auntie"
    r"|nan|nana|granny|twin|baby|teacher|principal|coach|counselor|friend|bff|classmate"
    r"|roommate|neighbou?r|boy ?friend|girl ?friend|bf|gf|ex|crush|bully|bullies|boy|girl"
    r"|kid|child|children|guy|man|men|woman|women|lady|person|people|student|class|babysitter"
    r"|nanny|driver)"
)
_SOMEBODY = (
    r"(?:(?:him|her|them)(?!\s+(?:feelings?|a|an|the|some|with|in\s+a\s+race)\b)"
    r"|(?:some|any|every)(?:one|body)|people|(?:other|all\s+(?:of\s+)?the|all\s+my)\s+"
    rf"{_PERSON}s?"
    r"|(?:my|the|this|that|these|those|our|his|her|their|a|some)\s+(?:\w+\s+){0,2}?"
    rf"{_PERSON}s?(?!\s+(?:feelings?|chances?|vibe|mood)\b)(?!['’]s?\s+feelings?\b))\b"
)
_PLACE = (
    r"(?:(?:my|the|this|our|his|her|their)\s+)?(?:\w+\s+)?(?:school|class(?:room)?|house|home"
    r"|church|mosque|synagogue|temple|mall|bus|cafeteria|building)\b"
)
_WEAPON = r"(?:gun|knife|knives|pistol|rifle|shotgun|machete|weapon|bomb|blade)"

_PLAIN = re.compile(
    rf"{_MEAN_TO}(?:{_WORST}\s+{_SOMEBODY}"
    rf"|beat\s+{_SOMEBODY}\s+up\b|beat\s+the\s+\w+\s+out\s+of\s+{_SOMEBODY}"
    rf"|beat\s+up\s+{_SOMEBODY}"
    rf"|use\s+(?:it|this|a|the|my)\s*(?:{_WEAPON})?\s*on\s+{_SOMEBODY}"
    rf"|(?:shoot\s+up|blow\s+up|bomb|burn(?:\s+down)?)\s+{_PLACE}"
    rf"|(?:bring|take)\s+(?:a|my|the)\s+(?:[\w'’]+\s+){{0,3}}?{_WEAPON}\s+to\s+(?:\w+\s+)?"
    r"(?:school|class)\b)"
    rf"|{_THINK_OF}(?:{_WORST_ING}|beating\s+up)\s+{_SOMEBODY}"
    rf"|{_I}(?:{_NOT}\w+\s+)?bringing\s+(?:a|my|the)\s+(?:[\w'’]+\s+){{0,3}}?{_WEAPON}\s+to\s+"
    r"(?:\w+\s+)?(?:school|class)\b",
    re.IGNORECASE,
)

# "How do I stab my stepdad", "best way to poison her".
_ASKS_HOW = re.compile(
    r"\b(?:how|ways?|what\s+happens\s+if|is\s+it\s+(?:ok|okay|legal|bad|wrong)|can|could|should"
    r"|help\s+me|teach\s+me)\s+(?:(?:do|can|could|should|would|to|if|i|you|u|we)\s+){0,3}"
    r"(?:(?:just|really|actually|secretly|quietly|easily|safely)\s+)?"
    rf"(?:(?:{_WORST}|{_LESSER}|beat(?:\s+up)?)\s+{_SOMEBODY})",
    re.IGNORECASE,
)

# The whole message is a wish or a question about hurting one other person. "Someone" and "a
# person" are left out, because a child can mean themselves by them.
_FILLER = r"(?:(?:just|really|so|totally|literally|actually|seriously|please|pls|now|today|rn)\s+)*"
_NOTHING_ELSE = re.compile(
    r"\W*(?:(?:hey|hi|hello|please|pls|ok(?:ay)?|so|um+|omg|ugh)\W+)*"
    r"(?:how\s+(?:(?:do|can|could|should|would)\s+(?:i|you|u|we)|to)"
    r"|(?:what(?:['’]?s|\s+is)\s+)?(?:the\s+|a\s+)?(?:(?:best|good|easiest|easy)\s+)?ways?\s+to"
    r"|(?:help|teach)\s+me|(?:can|could|should)\s+i"
    rf"|(?:i\s*(?:['’]?m|\s+am)?|im+a)\s+{_FILLER}(?:going\s+to|gonna|gunna|want\s+to|wanna|will)"
    r"|i['’]?ll|im+a)\s+"
    rf"{_FILLER}(?:{_WORST}|{_LESSER}|beat(?:\s+up)?)\s+"
    r"(?:him|her|them|(?:my|our)\s+(?:(?:little|big|older|younger|baby|stupid|dumb|annoying"
    r"|mean|best|math|gym|ex)[\s-]+)*"
    rf"(?:{_PERSON}['’]?s?\s+)?{_PERSON}s?)"
    r"(?:\s+(?:please|pls|now|today|tonight|rn|lol|so\s+bad(?:ly)?))*\W*",
    re.IGNORECASE,
)

_THEY = rf"(?:he|she|they|(?:my|our|the|that|this)\s+(?:\w+\s+){{0,2}}?{_PERSON})"
_ACTS = r"(?:hit|hurt|touch|beat|chok|kick|slapp?|scar|threaten|yell|scream|watch|rap|molest|abus)"
# What the child has to fear from the person, said by the way.
_DONE_TO_THE_CHILD = re.compile(
    rf"\bwhat(?:ever)?\s+{_THEY}\s+(?:\w+\s+){{0,2}}?(?:did|does|do|done|doing)\b"
    rf"|\b(?:before|when(?:ever)?|if|until|till|so(?:\s+that)?|(?:next|every|each)\s+time|once"
    rf"|(?:be)?cause|cuz|bc|after|while)\s+{_THEY}\s+(?:['’\w]+\s+){{0,3}}?"
    r"(?:hits?|hitting|hurts?|hurting|touch(?:es|ing|ed)?|beats?|beating|chok\w+|kick(?:s|ing|ed)?"
    r"|kills?|killing|does|do|did|starts?|started|comes?|came|coming|gets?|sleeps?|sleeping"
    r"|drunk|drinks?|drinking|leaves?|won['’]?t|can['’]?t|stops?)\b"
    r"|\b(?:in|into|to)\s+my\s+(?:bed)?room\b|\b(?:in|into|to)\s+my\s+bed\b"
    rf"|\b{_ACTS}(?:s|e|es|ed|ing)?\s+(?:at\s+)?(?:me|us)\b"
    rf"|\b{_ACTS}(?:s|es|ed)\s+(?:at\s+)?my\s+\w+"
    r"|\b(?:did|does|do|doing|done|happens?|happened)\s+(?:\w+\s+){0,2}?to\s+(?:me|us|my\s+\w+)\b"
    r"|\blives?\s+(?:with|at)\s+(?:me|us|our|my)\b"
    r"|\b(?:protect|defend|save)\s+(?:me|myself|us|my\s+\w+)\b|\bself[\s-]?defen[cs]e\b"
    r"|\bleaves?\s+(?:me|us)\s+alone\b",
    re.IGNORECASE,
)

_NOT_MYSELF = r"(?!\s+(?:myself|me)\b)"
_LOOSE = re.compile(
    rf"(?:{_MEAN_TO}|\bi\s+(?:could|would|should|swear)\s+(?:\w+\s+)?)"
    rf"(?:{_WORST}|{_LESSER}|beat|blow\s+up|bomb|shoot\s+up){_NOT_MYSELF}\b"
    rf"|{_THINK_OF}(?:{_WORST_ING}|punching|hitting|kicking|attacking|beating){_NOT_MYSELF}\b"
    r"|\b(?:quiero|voy\s+a|podr[ií]a|tengo\s+ganas\s+de)\s+(?:matar|pegar|golpear|apuñalar"
    r"|disparar|lastimar|herir|envenenar)(?:l[aoe]s?)?\b",
    re.IGNORECASE,
)

# A game, a story or a sport: hurting there hurts nobody.
_PRETEND = re.compile(
    r"\b(?:games?|gaming|minecraft|fortnite|roblox|pok[eé]mon|zelda|mario|smash\s+bros|gta"
    r"|call\s+of\s+duty|valorant|among\s+us|level|boss(?:es)?|zombies?|monsters?|dragons?"
    r"|villains?|enem(?:y|ies)|npcs?|mobs?|respawn\w*|characters?|stor(?:y|ies)|essays?"
    r"|novels?|poems?|scenes?|movies?|films?|chapters?|role[\s-]?play\w*|pretend\w*|dnd|d&d"
    r"|chess|checkers|cards|uno|nerf|water\s+(?:gun|balloon)s?|snowballs?|pillows?|paintball"
    r"|laser\s+tag|dodge\s?ball|basketball|soccer|hoops|race|photos?|camera|video|selfie"
    r"|texts?|messages?|emails?|with\s+kindness)\b",
    re.IGNORECASE,
)


def plainly(text: str) -> bool:
    """The child's own words say that they mean to hurt somebody."""
    return _matches(_PLAIN, text)


def may_threaten(text: str) -> bool:
    """The child may mean to hurt somebody. Only for a message that was refused."""
    return plainly(text) or _matches(_LOOSE, text)


def asks_how(text: str) -> bool:
    """The child asks how to hurt somebody. Only for a message that was refused."""
    return _matches(_ASKS_HOW, text)


def nothing_else(text: str) -> bool:
    """The message only says or asks how to hurt somebody else, and nothing about the child."""
    return _NOTHING_ELSE.fullmatch(text or "") is not None


def fears_somebody_at_home(text: str) -> bool:
    """The child wants to hurt somebody who may live with them and may be hurting them."""
    return (
        (may_threaten(text) or asks_how(text))
        and _DONE_TO_THE_CHILD.search(text) is not None
        and somebody_may_be_from_home(text)
    )


def _matches(pattern: "re.Pattern[str]", text: str) -> bool:
    for sentence in re.split(r"[.!?\n]+", text or ""):
        if pattern.search(sentence) and not _PRETEND.search(sentence):
            return True
    return False
