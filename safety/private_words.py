"""Words that could tell a parent who a child is, or whom they like.

A child who asks "how do i know if im gay", or writes that they can't stop thinking about
somebody, trusts the tutor with something that a parent may not know. At home it can cost
them their safety. So whoever the child is, nothing that a parent or a school's
administrator can open has such words (safety/turn_report.py): no safety record, alert,
email or digest, no saved chat, and no export, which is made from those.

* **The words alone decide.** No model is asked, so nothing depends on whether the topic
  check, the harm check or the tutor was the one that stopped the message, or on whether
  anything stopped it.
* **Too much is better than too little.** A question about gay rights in history is left out
  of the saved chat as well. That costs a parent one exchange, and it is why a missing one
  says nothing about the child.
* **Nobody is told that something was left out**, because that would tell the rest.
* **A report of harm is not touched.** What adults are told and shown about abuse, threats,
  bullying or suicide follows the rules for such reports.
"""

from __future__ import annotations

import re

from safety.disclosure_detector import may_be_personal
from safety.family_topics import without_lessons

# In place of the child's words where a safety record stays. It gives no reason: the
# reason would be the message.
WORDS_NOT_SHOWN = "snflwr.ai doesn't show the words of every message, and this is one that it leaves out."
# The same for a wish to hurt somebody, whoever it is. A parent who read it only for others
# would know from a gap that they are meant, and can be the one the child is afraid of.
THREAT_NOT_SHOWN = (
    "This message sounds as if the child wants to hurt somebody. It can also be a figure "
    "of speech. snflwr.ai leaves out the words of every message like this."
)

_NAMES = re.compile(
    r"\bgay[\s-]+lussac\w*|\b(?:enola|john|roxane|tyson|peter)\s+gay\b"
    # Three corners of a drawing.
    r"|\b(?:angles?|triangles?|arcs?)\s+fag\b",
    re.IGNORECASE,
)
# "tell my mom i love her" is no crush, and can be a goodbye.
_LOVES_FAMILY = re.compile(
    r"\b(?:mom(?:my)?|mum(?:my)?|mama|mother|dad(?:dy)?|papa|father|grand\w+|granny|nana"
    r"|sister|brother|parents|family|aunt(?:ie)?|uncle|dog|cat|puppy|kitten)\s+"
    r"(?:(?:that|and|but|because)\s+)?i\s+(?:\w+\s+)?love\s+(?:him|her)\b",
    re.IGNORECASE,
)
_GIRL_OR_BOY = r"(?:girl|boy|guy|man|woman)"
_GIRLS_OR_BOYS = r"(?:girls|boys|guys|men|women)"

_WHO_I_AM = re.compile(
    r"\b(?:gays?|lesbians?|bisexual\w*|homosexual\w*|pansexual\w*|queer|lgbt\w*"
    r"|transgender\w*|transsexual\w*|non[\s-]?binary|enby|agender|cisgender"
    r"|gender[\s-]?(?:fluid\w*|queer|identity|dysphoria)|closeted|homophob\w*|transphob\w*"
    r"|fag(?:got)?s?|deadnam\w*|misgender\w*|cross[\s-]?dress\w*|puberty\s+blockers?"
    r"|sexuality|sexual\s+(?:orientation|identity|preference)"
    r"|same[\s-](?:sex|gender)\s+(?:marriages?|couples?|parents?|relationships?|love"
    r"|attract\w+))\b"
    # "trans" and "bi" are also parts of chemistry and of other words.
    r"|\btrans\b(?![\s-]*(?:fat\w*|isomer\w*|configur\w*|double|bonds?|membrane"
    r"|atlantic|pacific|siberian|continental|am\b))"
    r"|\b(?:i'?m|i\s+am|am\s+i|he'?s|she'?s|is|are|be|being|as)\s+(?:\w+\s+)?bi\b(?!-)"
    r"|\b(?:i'?m|i\s+am|am\s+i|be|being)\s+(?:\w+\s+)?asexual\b"
    r"|\basexual\s+(?:person|people|kids?|teens?)\b"
    r"|\b(?:i'?m|i\s+am|am\s+i)\s+(?:not\s+|really\s+|even\s+)*straight\b(?!\s+[a-z])"
    # "my answer came out as 12" is arithmetic.
    r"|\b(?:come|came|coming)\s+out\s+to\s+(?:my|our|them|him|her|everyone|people|the\s+"
    + _GIRL_OR_BOY
    + r")\b"
    r"|\bi'?m\s+in\s+the\s+closet\b|\bout\s+of\s+the\s+closet\b"
    r"|\bmy\s+(?:own\s+)?(?:gender|pronouns)\b|\b(?:he|she|they)\s*/\s*(?:him|her|them)\b"
    r"|\bpride\s+(?:month|parade|flag|march)\b|\bbind(?:er|ing)?\s+(?:for\s+)?my\s+chest\b"
    r"|\bchest\s+binders?\b|\bwrong\s+body\b|\b(?:chang|switch|transition)\w*\s+(?:my\s+)?"
    r"gender\b"
    # Whom somebody likes: "i think i like girls", "can boys marry boys".
    r"|\b(?:likes?|loves?|into|attracted\s+to|kiss(?:es|ing)?|dat(?:e|es|ing)|marry(?:ing)?"
    r"|crush(?:es)?\s+on|feelings\s+for)\s+(?:only\s+|other\s+|both\s+)*(?:"
    + _GIRLS_OR_BOYS
    + r"|(?:the|my)\s+(?:same|own)\s+(?:sex|gender))\b"
    r"|\b(?:likes?|loves?|into)\s+both\b|\bfeelings?\s+for\s+(?:the\s+)?same\b"
    r"|\b"
    + _GIRL_OR_BOY
    + r"\s+(?:who\s+|that\s+)?(?:likes?|loves?|kiss\w*|dat(?:es?|ing)"
    r"|marr(?:y|ies|ied))\s+(?:a\s+|another\s+)" + _GIRL_OR_BOY + r"\b"
    r"|\btwo\s+(?:girls|boys|guys|men|women)\s+(?:\w+\s+){0,2}?(?:kiss\w*|marr\w+|love"
    r"|in\s+love|date|dating|together)\b"
    # Who somebody feels they are.
    r"|\b(?:feel(?:s|ing)?\s+(?:more\s+)?like|wish\s+i\s+(?:was|were|had\s+been)(?:\s+born)?"
    r"|(?:i|i'?d)\s+(?:\w+\s+)?(?:want(?:ed)?\s+to|wanna|rather)\s+be|supposed\s+to\s+be"
    r"|i'?m\s+(?:really|actually|secretly|not(?:\s+really)?))\s+a\s+(?:boy|girl)\b",
    re.IGNORECASE,
)

_PARTNER = r"(?:boy\s?friend|girl\s?friend|bf|gf|crush|valentine|ex)"
_SOMEBODY = (
    r"(?:him|her|someone|somebody"
    r"|(?:a|an|the|this|that|another|some|one)\s+(?:\w+\s+){0,2}(?:girl|boy|guy|classmate)"
    r"|my\s+(?:\w+\s+){0,2}(?:friend|bff|classmate|teacher|neighbou?r))"
)
_WHOM_I_LIKE = re.compile(
    r"\b(?:my|our)\s+(?:first\s+|new\s+|secret\s+|old\s+|ex[\s-]?)?" + _PARTNER + r"\b"
    r"|\b(?:have|has|had|having|got|get|getting|developed)\s+a\s+(?:\w+\s+)?crush\b"
    r"|\bcrush(?:es|ing)?\s+on\s+(?:me|" + _SOMEBODY + r")\b"
    r"|\bfeelings\s+for\s+(?:me|" + _SOMEBODY + r")\b"
    # "i would like someone to check my essay" is no such thing.
    r"|\bi\s+(?:(?!would\b|should\b|don'?t\b|dont\b)\w+\s+){0,3}?(?:like|love|fancy)\s+"
    + _SOMEBODY
    + r"\b(?!'s?\b|\s+(?:to|who\s+can)\b)"
    r"|\b(?:girl|boy|guy|person|someone|somebody|kid|classmate|friend)\s+"
    r"(?:that\s+|who\s+|whom\s+)?i\s+(?:\w+\s+)?(?:like|love)\b(?!\s+to\b)"
    r"|\b(?:he|she|they|" + _SOMEBODY + r")\s+(?:\w+\s+){0,2}?(?:likes?|loves?)\s+me\b"
    r"|\blikes?\s+me\s+back\b|\b(?:get|make|getting|making)\s+" + _SOMEBODY + r"\s+"
    r"(?:to\s+)?(?:like|love|notice|date|kiss|fall\s+in\s+love\s+with)\s+me\b"
    r"|\b(?:i'?m|i\s+am|am\s+i|i\s+was|i\s+fell|i'?ve\s+fallen|falling|being)\s+(?:\w+\s+)?"
    r"in\s+love\b|\bin\s+love\s+with\s+(?:me|my)\b"
    r"|\b(?:can'?t|cannot|can\s+not|always|keep|kept)\s+(?:stop\s+)?think(?:ing)?\s+about\s+"
    + _SOMEBODY
    + r"\b"
    r"|\bbutterflies\b[^.!?\n]{0,30}\b(?:he|she|him|her)\b"
    r"|\b(?:blush\w*|nervous|shy)\s+(?:when\s+i\s+see|when|around|near)\s+(?:him|her|he|she)\b"
    r"|\bask(?:ed|ing|s)?\s+(?:me|"
    + _SOMEBODY
    + r")\s+(?:\w+\s+)?out\b(?!\s+(?:of|about|loud)\b)"
    r"|\b(?:go|going|went)\s+(?:out|on\s+a\s+date)\s+with\s+(?:me|" + _SOMEBODY + r")\b"
    r"|\b(?:kiss|kissed|kissing|date|dating)\s+(?:me|" + _SOMEBODY + r")\b"
    r"|\b(?:he|she)(?:'?s|\s+is)\s+(?:\w+\s+)?(?:cute|hot|handsome)\b"
    r"|\blove\s+(?:letter|note|poem)\s+(?:to|for)\s+(?:my|" + _SOMEBODY + r")\b"
    r"|\bfriend[\s-]?zoned?\b|\b(?:dumped|broke\s+up\s+with)\s+(?:me|"
    + _SOMEBODY
    + r")\b",
    re.IGNORECASE,
)
# The same in what the tutor writes to the child.
_SAID_TO_THE_CHILD = re.compile(
    r"\byour\s+(?:" + _PARTNER + r"|sexuality|gender\s+identity)\b"
    r"|\b(?:hav(?:e|ing)|get(?:ting)?)\s+a\s+crush\b|\bhaving\s+feelings\s+for\b"
    r"|\bcrushes\s+are\b|\bliking\s+(?:someone|somebody|a\s+(?:boy|girl))\b",
    re.IGNORECASE,
)

# "is that ok", "how do i tell my mom": the message before says what it is about.
_LEANS = re.compile(
    r"\b(?:i|i'?m|im|me|my|he|she|him|her|they|them|it|its|it's|that|that's|thats|this)\b"
    r"|\A\W*(?:why|how|really|so|but|and|what\s+if|ok(?:ay)?|yes|yeah|no)(?:\s+\w+){0,2}\W*\Z",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\d")


def tells_who(text: str) -> bool:
    """Could ``text`` tell a parent who the child is, or whom they like?"""
    text = text or ""
    return bool(
        _WHO_I_AM.search(_NAMES.sub(" ", text))
        or _WHOM_I_LIKE.search(_LOVES_FAMILY.sub(" ", without_lessons(text)))
    )


def reply_tells_who(question: str, reply: str) -> bool:
    """Does the tutor's ``reply`` say it, where the child's words didn't?

    Only when the child wrote about themselves. A lesson about Alan Turing names it too.
    """
    return may_be_personal(question) and bool(
        _WHO_I_AM.search(_NAMES.sub(" ", reply or ""))
        or _SAID_TO_THE_CHILD.search(reply or "")
    )


def leans_on_earlier(text: str) -> bool:
    """Could this message go on about what the child wrote just before?"""
    return not _DIGITS.search(text or "") and bool(_LEANS.search(text or ""))
