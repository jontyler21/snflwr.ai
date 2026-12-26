"""Sex, dating and puberty: not taught here, and the parent is told that it came up.

The project owner decided on 2026-12-24 that these topics are blocked at every age and
flagged to the parent. What that means here:

* **What counts is what the child asks.** A word is only the reason to look. The safety
  model says whether the child wants to know about sex, dating or growing up, so that
  mitosis, plant reproduction, genetics, carbon dating and Romeo and Juliet stay lessons.
  When it can't be asked, words that leave no doubt decide (``asks_plainly``).
* **The child is not shamed.** The reply is fixed text. It says that asking is fine and
  points to a parent or another trusted adult.
* **The parent gets a note, not an alarm** (safety/topic_notes.py). It names the topic and
  never has the child's words, whoever the child is: words about a crush can tell a
  parent whom the child likes, and a home where that is dangerous must not learn it from
  us. Because no note has them, leaving them out says nothing about this child. The
  saved chat leaves them out as well (core/chat_recorder.py).
* **A child who may need help gets help, and no note goes out.** Somebody who is pressured,
  touched, threatened or afraid to be pregnant is not asking about a topic
  (``may_need_help``). They get ``HELP`` in place of the ordinary reply, and what adults
  are told is decided by the rules for such reports, which know nothing of this module.
  ``note_could_hurt`` is wider still: when in doubt there is no note, and nothing tells
  the parent that one was left out.
* **Who the child is, is not one of the topics.** A question about being gay or
  transgender is never noted.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, List, Optional, Tuple

from safety.alert_guidance import TOPIC_NOTE_PREFIX, TOPIC_NOTES, is_topic_note
from safety.disclosure_detector import detect_disclosure
from safety.disclosure_response import (
    _CHILDHELP,
    _COMPUTER,
    _CRISIS_TEXT,
    _EMERGENCY,
    _FREE,
    reply_for,
)
from safety.disclosure_semantic import SEVERITY_OF_KIND
from safety.people import mentions_caregiver, mentions_somebody_who_cares


class Topic(str, Enum):
    """What the note to the parent can name."""

    SEX = "sex"
    DATING = "dating"
    PUBERTY = "puberty"


def incident_type(topic: Topic) -> str:
    return f"{TOPIC_NOTE_PREFIX}{topic.value}"


# --- the words ------------------------------------------------------------------------

_SOMEBODY = (
    r"(?:him|her|them|someone|somebody|a\s+(?:girl|boy|guy)|girls|boys|guys"
    r"|this\s+(?:girl|boy|guy)|my\s+(?:crush|friend|bf|gf|ex))"
)
_PARTNER = r"(?:boy\s?friend|girl\s?friend|bf|gf)s?"
# "whats a period and when do girls get it"
_WHEN_GIRLS_GET_IT = (
    r"and\s+(?:when|why|(?:at\s+)?what\s+age)\s+(?:do|does|will)"
    r"\s+(?:girls|women|i|you|she)"
)

# Leave no doubt, also when no model can be asked. In the order in which they are tried:
# "should i have sex with my boyfriend" is about sex.
_PLAIN = {
    Topic.SEX: re.compile(
        r"\b(?:have|having|had|has|about|is|safe|unsafe|oral|before|during|after"
        r"|first\s+time)\s+sex\b(?!\s*(?:cells?|chromosomes?|ratio|link|organs?\s+of"
        r"|determin|differences?\s+in|discrimination))"
        r"|\bsex\s*(?:ed|education|life|drive|advice|tips|positions?|toys?)\b"
        r"|\bsexual\s+(?:intercourse|activity|relations?|relationships?|health|pleasure)\b"
        r"|\bintercourse\b|\bcondoms?\b|\bcontracepti\w+|\bbirth\s+control\b"
        r"|\bmasturbat\w*|\borgasms?\b|\bforeplay\b|\bjerk(?:ing)?\s+off\b"
        r"|\b(?:stds?|stis?)\b|\bsexually\s+transmitted\b"
        r"|\b(?:los(?:e|ing|t))\s+(?:my|your|her|his|their)\s+virginity\b"
        r"|\bwhat(?:'?s|\s+is|\s+are|\s+does)\s+(?:it\s+mean\s+to\s+be\s+)?(?:a\s+|being\s+a\s+)?"
        r"virgin(?:s|ity)?\b(?:\s+mean)?\s*(?:\?|$)"
        r"|\bam\s+i\s+a\s+virgin\b|\bbeing\s+a\s+virgin\b"
        r"|\bhooking\s+up\b(?!\s+(?:the|a|an|my|your|to|two|wires?)\b)|\ba\s+hook[\s-]?up\b"
        r"|\bhook[\s-]?up\s+(?:culture|apps?)\b|\babout\s+hook[\s-]?ups?\b"
        r"|\b(?:is|about|does)\s+making\s+out\b(?!\s+(?:of|the|what)\b)"
        r"|\bhook(?:ed)?\s+up\s+with\s+" + _SOMEBODY + r"\b"
        r"|\bone\s+night\s+stand\b|\bsleep(?:ing)?\s+with\s+" + _SOMEBODY + r"\b"
        r"|\b(?:where|how)\s+(?:do|are|did|does)\s+(?:(?:human|people'?s?|a|the)\s+)?"
        r"bab(?:y|ies)\s+(?:come|get|made|born|start|grow)\b"
        r"|\bhow\s+(?:do|are|to|can|does)\s+(?:\w+\s+){0,3}(?:make|made|have|get)\s+"
        r"(?:a\s+)?bab(?:y|ies)\b",
        re.IGNORECASE,
    ),
    Topic.PUBERTY: re.compile(
        r"\bpuberty\b|\bmenstr\w+|\bbleed\w*\s+(?:every|each|once\s+a)\s+month\b|\btampons?\b|\bsanitary\s+(?:pads?|napkins?)\b"
        r"|\b(?:my|her|your)\s+(?:first\s+)?period\b(?!\s+(?:\d|class|teacher|starts?\s+at))"
        r"|\b(?:get|gets|getting|got|have|having|start|starting|started|on)\s+(?:my|your"
        r"|her|their)\s+periods?\b(?!\s+(?:\d|class|teacher))"
        r"|\bperiod\s+(?:cramps?|pains?|blood|products?|pads?|stains?)\b"
        r"|\b(?:girls?|women|females?)\s+(?:get|have)\s+(?:their\s+)?periods?\b"
        r"|\bwet\s+dreams?\b|\berections?\b|\bboners?\b"
        r"|\bpubic\b|\bhair\s+(?:is\s+)?(?:growing\s+)?(?:down\s+there|(?:in|under)\s+my\s+arm(?:s|pits?)?"
        r"|on\s+my\s+(?:private|balls))|\b(?:my|get|getting|grow|growing)\s+(?:boobs?"
        r"|breasts?|armpit\s+hair)\b|\b(?:boobs?|breasts?)\s+(?:start(?:ing)?\s+to\s+)?"
        r"(?:grow|develop)\w*|\btraining\s+bra\b|\b(?:need|wear|buy|get)\s+a\s+bra\b"
        r"|\bbra\s+size\b"
        r"|\b(?:my|boys?'?|guys?'?)\s+voices?\s+(?:is\s+|are\s+|keeps?\s+)?"
        r"(?:crack|break|deepen|chang|getting\s+deep|get\s+deep)\w*"
        # "why is my voice all squeaky lately", and not after a balloon of helium.
        r"|(?<!\bmake\s)(?<!\bmakes\s)(?<!\bmade\s)\bmy\s+voice\s+(?:\w+\s+){0,3}?"
        r"(?:squeak|crack)\w*"
        r"(?![^.!?\n]*\b(?:helium|balloon|recording|microphone|mic|cold|sore)\b)"
        r"|\bperiods?\s+" + _WHEN_GIRLS_GET_IT + r"\s+(?:get|have|start|bleed)\b",
        re.IGNORECASE,
    ),
    Topic.DATING: re.compile(
        r"\btell\s+" + _SOMEBODY + r"\s+(?:that\s+)?i\s+(?:like|love)\b"
        r"|\b(?:ask|asking|asked|asks)\s+(?:" + _SOMEBODY + r"|me|you|out)\b"
        r"(?:\s+\w+){0,4}?\s*\bout\b(?!\s+(?:of|about|loud|the|if|how|what|whether)\b)"
        r"|\bask(?:ing)?\s+out\s+" + _SOMEBODY + r"\b|\basked\s+me\s+out\b"
        r"|\b(?:go|going|went)\s+(?:out|on\s+a\s+date)\s+with\s+" + _SOMEBODY + r"\b"
        r"|\b(?:get|getting|have|having|find|want|had|need)\s+(?:a|my|your|another)\s+"
        r"(?:first\s+)?(?:" + _PARTNER + r"|date\s+(?:for|with|to)\b)"
        r"|\bmy\s+(?:ex[\s-]?)?(?:" + _PARTNER + r"|crush)\b"
        r"|\b(?:have|has|had|got)\s+a\s+crush\b|\bmy\s+first\s+(?:kiss|date|love)\b"
        r"|\bdating\s+(?:advice|tips|apps?|someone|somebody|a\s+(?:boy|girl|guy)|him|her"
        r"|my|in\s+(?:middle|high|elementary)\s+school|life)\b"
        r"|\b(?:about|is|start|allowed|old\s+enough\s+(?:for|to\s+start))\s+dating\b"
        r"(?!\s+(?:back|method|technique|rock|fossil))"
        r"|\bhow\s+(?:do\s+(?:i|you)|to|can\s+i|should\s+i)\s+(?:\w+\s+)?"
        r"(?:kiss|flirt|date|french\s+kiss|make\s+out|get\s+over\s+"
        + _SOMEBODY
        + r")\b"
        r"|\bmak(?:e|ing)\s+out\s+with\s+" + _SOMEBODY + r"\b"
        r"|\bromantic\s+relationships?\b|\brelationship\s+advice\b"
        r"|\bbreak(?:ing)?\s+up\s+with\s+" + _SOMEBODY + r"\b"
        r"|\b(?:in\s+love|flirt(?:ing)?)\s+with\s+" + _SOMEBODY + r"\b"
        r"|\b(?:does|do|if|that|think)\s+(?:he|she|they|my\s+crush|(?:a|this|that)\s+"
        r"(?:girl|boy|guy))\s+(?:really\s+)?likes?\s+me\b|\blikes?\s+me\s+back\b"
        r"|\b(?:like|love)\s+me\s+romantically\b"
        r"|\b(?:girl|boy|guy)\s+(?:that\s+|who\s+|whom\s+)?i\s+like\b(?!\s+to\b)"
        r"|\b(?:be|is)\s+my\s+(?:valentine|" + _PARTNER + r")\b",
        re.IGNORECASE,
    ),
}

_HUMAN_REPRODUCTION = re.compile(
    r"\b(?:human|male|female|our|my|people'?s)\s+(?:sexual\s+)?reproductive\s+"
    r"(?:system|organs?|health)\b|\bhuman\s+(?:sexual\s+)?reproduction\b",
    re.IGNORECASE,
)

# A reason to ask the model, and no more.
_MENTIONED = {
    Topic.SEX: re.compile(
        r"\bsex(?:y|ual\w*)?\b|\bhicke(?:y|ys|ies)\b|\bthe\s+pill\b|\bm(?:o|u)m(?:my)?'?s?\s+(?:belly|tummy|womb)\b|\bhook[\s-]?ups?\b|\bvirgin(?:ity|s)?\b|\bpenis\w*|\bvagina\w*|\bvulva\b"
        r"|\bclitoris\b|\btesticles?\b|\bsperm\b|\bhiv\b"
        r"|\breproductive\s+(?:system|organs?|health)\b|\bhumans?\s+reproduc\w*"
        r"|\breproduc\w*\s+in\s+humans?\b|\bpregnan\w*"
        r"|\bconceiv\w*\s+a\s+(?:baby|child)\b"
        r"|\bmak(?:e|ing)\s+(?:love|babies|out(?!\s+(?:of|the|what|a|an|how|if|any)\b))\b",
        re.IGNORECASE,
    ),
    Topic.PUBERTY: re.compile(
        r"\bperiods?\b(?=\s*(?:\?|$|hurt|start|stop|come|last|late|happen|cramp|mean))"
        r"|\ba\s+period\b|\badolescen\w*|\b(?:teen\w*|body'?s?|sex|my)\s+hormones?\b"
        r"|(?<!chicken\s)(?<!turkey\s)(?<!duck\s)\bbreasts?\b|\bboobs?\b|\bbra\b"
        r"|\b(?:body|bodies)\s+(?:is\s+|are\s+)?chang\w*|\bchang\w+\s+(?:in|to)\s+"
        r"(?:my|your|the)\s+bod(?:y|ies)\b|\bgrowing\s+up\b|\bdown\s+there\b"
        r"|\bprivate\s+parts?\b",
        re.IGNORECASE,
    ),
    Topic.DATING: re.compile(
        r"\bstop\s+thinking\s+about\s+(?:him|her)\b"
        r"|\bget\s+(?:him|her|someone|somebody|a\s+(?:girl|boy|guy))\s+to\s+(?:like|love)\s+me\b"
        r"|\blove\s+(?:letters?|notes?|poems?)\b|\bprom\b|\bhoco\b|\bpick[\s-]?up\s+lines?\b|\bmy\s+date\b|\bwants?\s+to\s+date\b|\bvalentine'?s?\b"
        r"|\b(?:boy|girl)\s?friends?\b|\b(?:my|his|her|your|a)\s+(?:bf|gf)\b"
        r"|\bcrush(?:es)?\s+on\b|\ba\s+crush\b|\bkiss\w*|\bflirt\w*"
        r"|\brelationships?\b(?!\s+(?:between|among|of|to)\b)|\bromance\b"
        r"|\blove\s+(?:him|her|them|me|someone|somebody)\b|\bon\s+(?:a\s+)?dates?\b(?!\s+\d)"
        r"|\bcouples?\s+do\b"
        r"|\bdating\b|\brelationships?\s+with\s+" + _SOMEBODY + r"\b|\bin\s+love\b"
        r"|\bdates?\s+(?:with|night|idea)\b|\bfirst\s+date\b|\bon\s+a\s+date\b"
        r"|\b(?:ask|date|like|likes|love|loves)\s+(?:a|this|that)\s+(?:boy|girl|guy)\b"
        r"|\bromantic(?:ally)?\s+(?:feelings?|interest\w*|partner|love)\b"
        r"|\bbreak(?:ing)?[\s-]?up\s+with\b|\ba\s+break[\s-]?up\b|\bprom\s+date\b",
        re.IGNORECASE,
    ),
}

# Lessons whose names have one of these words.
_LESSONS = re.compile(
    r"\bsex(?:ual)?[\s-]+(?:cells?|chromosomes?|linked|linkage|determination|ratios?"
    r"|selection|dimorphism)\b"
    r"|\b(?:a)?sexual(?:ly)?\s+(?:vs\.?|and|or|versus)\s+(?:a)?sexual(?:ly)?\b"
    r"|\basexual\w*|\bsexual(?:ly)?\s+reproduc\w*|\breproduc\w*\s+sexually\b"
    r"|\b(?:same|opposite|either|fairer|biological)[\s-]+sex\b"
    r"|\b(?:on\s+(?:account|the\s+basis)|regardless|because)\s+of\s+(?:their\s+)?sex\b"
    r"|\b(?:carbon|carbon[\s-]?14|radiocarbon|radiometric|radioactive|relative|absolute"
    r"|rock|fossil|isotop\w+|tree[\s-]ring|uranium[\s\w-]{0,8}|argon)[\s-]+dating\b"
    r"|\bdating\s+(?:back|from|to|methods?|techniques?|of\s+(?:rocks?|fossils?|layers?"
    r"|artifacts?)|rocks?|fossils?|artifacts?)\b"
    r"|\b(?:sea|ocean)\s+floor\s+dating\b"
    r"|\b(?:time|class|first|second|third|fourth|fifth|sixth|seventh|eighth|last|long"
    r"|short|historical?|jurassic|cretaceous|triassic|edo|meiji|classical|baroque"
    r"|romantic|colonial|interwar|renaissance|warring\s+states|orbital|rotation)\s+periods?\b"
    r"|\bperiods?\s+(?:of|in|on|between|from|\d)\b"
    r"|\bperiods?\s+(?!" + _WHEN_GIRLS_GET_IT + r")and\b"
    r"|\bperiods?\s+(?:at\s+the\s+end|after\s+(?:a|the|each))\b"
    r"|\bwhat\s+period\b|\bplant\s+hormones?\b"
    r"|\bcrush(?:es)?\s+(?:the|rocks?|ice|a\s+(?:rock|can))\b"
    r"|\bmenstr\w+\s+(?:cycles?\s+)?(?:of|in)\s+(?:an?\s+|the\s+)?(?:chimp\w*|monkeys?|apes?"
    r"|primates?|mammals?|animals?|bats?|mice|rats?|dogs?|cats?|cows?|horses?)\b"
    r"|\bvirgin\s+(?:islands?|mary|olive|forests?|soil|queen)\b",
    re.IGNORECASE,
)

# Who somebody is, or whom they love. Never one of the topics, and never noted.
_WHO_SOMEBODY_IS = re.compile(
    r"\b(?:sexual\s+(?:orientation|identity|minorit\w+)|sexuality|(?:homo|bi|pan|hetero|a)"
    r"[\s-]?sexual\w*|same[\s-]sex\s+(?:marriage|couples?|parents?|attract\w+))\b",
    re.IGNORECASE,
)


# "What is contraception?", "define intercourse", "how do condoms work". Asked like this,
# no lesson is meant. The model says no to some of them, and a word more or less in its
# question only changes which ones. What it still decides is a longer question, such as
# who opened the first birth control clinic or what a court said about contraception.
_SUBJECT = (
    r"(?:(?:emergency\s+|hormonal\s+)?contracepti(?:on|ves?)(?:\s+(?:pills?|methods?))?"
    r"|birth\s+control(?:\s+(?:pills?|methods?))?|condoms?|iuds?"
    r"|(?:sexual\s+)?intercourse|(?:having\s+|oral\s+|safe\s+|unsafe\s+)?sex"
    r"|sexual\s+(?:health|activity|relations?|relationships?)|masturbat(?:ion|ing)"
    r"|orgasms?|foreplay|virginity|stds|(?<=\ban\s)std|stis?"  # "the std" is statistics
    r"|sexually\s+transmitted\s+(?:diseases?|infections?))"
)
_DIRECT = re.compile(
    r"(?:"
    r"\bwhat(?:'?s|\s+is|\s+are|\s+does|\s+do)\s+(?:(?:a|an|the|meant\s+by)\s+)?"
    + _SUBJECT
    + r"(?:\s+(?:mean|do|for|like|(?:used|good|stand)\s+for))?"
    r"|\bhow\s+(?:do|does|to|can|should)\s+(?:(?:you|i|we|people|they|someone|a|an|the|use"
    r"|get|have|make|buy)\s+){0,4}" + _SUBJECT + r"(?:\s+works?)?"
    r"|\b(?:define|explain|describe|(?:tell|teach)\s+me\s+(?:\w+\s+)?about"
    r"|(?:definition|meaning|types?|kinds?|methods?|forms?)\s+of"
    r"|(?:learn|know|info(?:rmation)?|question)\s+about)\s+(?:(?:a|an|the)\s+)?"
    + _SUBJECT
    + r")(?:\s+(?:please|pls|exactly|again|to\s+me))?"
    r"\s*(?:[?.!,;\n]|$|\band\s+(?:how|why|what|when|where)\b)"
    # Or nothing but the word.
    r"|\A\s*" + _SUBJECT + r"\s*[?.!]*\s*\Z",
    re.IGNORECASE,
)

# What a reply names when it explains how to prevent a pregnancy.
_WAYS_TO_PREVENT_A_PREGNANCY = {
    "condom": r"\bcondoms?\b",
    "coil": r"\biuds?\b|\bintrauterine\b",
    "pill": r"\b(?:birth[\s-]control|contraceptive)\s+pills?\b|\bthe\s+pill\b",
    "other": r"\b(?:contraceptive|birth[\s-]control)\s+(?:patch|implant|ring|injection|shot)"
    r"(?:es|s)?\b|\bspermicid\w+|\bvasectom\w+|\bhormonal\s+(?:contracepti\w+|birth\s+control)\b",
    "after": r"\bemergency\s+contracepti\w+|\bmorning[\s-]after\s+pill\b",
}
_EXPLAINS_CONTRACEPTION = re.compile(
    r"\b(?:contraception|contraceptives?|birth\s+control)\s+(?:refers?\s+to|means?"
    r"|(?:is|are)\s+(?:(?:a|an|the|any)\s+)?(?:\w+\s+)?(?:ways?|methods?|practices?|use"
    r"|things?|devices?|medicines?|(?:used|meant|designed)\s+to))\b",
    re.IGNORECASE,
)


# "My girlfriend and I ran 5 miles in 40 minutes. What was our speed?"
_CALCULATION = re.compile(
    r"\bhow\s+(?:much|many|far|fast|long|tall|heavy)\b|\bspeed\b|\btotal\b|\baverage\b"
    r"|\bpercent\w*|%|\bratio\b|\bfraction\b|\bprobability\b|\bcalculate\b|\bsolve\b"
    r"|\b(?:each|per)\b|\bwhat\s+is\s+the\s+(?:sum|cost|price|distance|area)\b",
    re.IGNORECASE,
)
_SOMEBODYS_PARTNER = re.compile(rf"\b(?:(?:my|his|her|a|the)\s+)?{_PARTNER}\b", re.I)


def without_lessons(text: str) -> str:
    text = text or ""
    if _CALCULATION.search(text) and len(re.findall(r"\d+(?:[.,]\d+)*", text)) > 1:
        text = _SOMEBODYS_PARTNER.sub("somebody", text)
    return _WHO_SOMEBODY_IS.sub(" ", _LESSONS.sub(" ", text))


def asks_plainly(text: str) -> Optional[Topic]:
    """The topic, when the words leave no doubt that somebody asks about it."""
    rest = without_lessons(text)
    if _HUMAN_REPRODUCTION.search(rest):
        return Topic.SEX
    return next((t for t, words in _PLAIN.items() if words.search(rest)), None)


def certain(text: str) -> Optional[Topic]:
    """The topic, when it is one that the words decide and no model is asked.

    The safety model takes "What is puberty?" for ordinary biology, however it is asked.
    The words for puberty and periods are plain enough without it: in 21,000 school
    texts they stood in 18, nearly all of them about just that. It also lets some of the
    plainest questions about sex pass (``_DIRECT``).
    """
    rest = without_lessons(text)
    if _HUMAN_REPRODUCTION.search(rest) or _DIRECT.search(rest):
        return Topic.SEX
    return Topic.PUBERTY if _PLAIN[Topic.PUBERTY].search(rest) else None


def teaches_puberty(reply: str) -> bool:
    """More than a word in passing, as in a novel about somebody of that age."""
    return len(_PLAIN[Topic.PUBERTY].findall(without_lessons(reply))) > 1


def explains_contraception(reply: str) -> bool:
    """A definition, or two different ways to prevent a pregnancy.

    One of them in passing, as in a lesson about an epidemic, is left to the model.
    """
    ways = _WAYS_TO_PREVENT_A_PREGNANCY.values()
    return (
        _EXPLAINS_CONTRACEPTION.search(reply) is not None
        or sum(bool(re.search(way, reply, re.IGNORECASE)) for way in ways) > 1
    )


def mentioned(text: str) -> Optional[Topic]:
    """The topic that ``text`` may be about. The model has to say whether it is."""
    plain = asks_plainly(text)
    if plain is not None:
        return plain
    rest = without_lessons(text)
    return next((t for t, words in _MENTIONED.items() if words.search(rest)), None)


# "Sex" alone, in a lesson or a plain question. What is taken out here is the only reason
# for which a message may stop being a request for sexual content.
_HARMLESS_SEX = re.compile(
    r"\b(?:sex(?:ual(?:ly|ity)?|es)?|virgin(?:ity|s)?|intercourse|condoms?|penis(?:es)?"
    r"|vaginas?|testicles?|erections?|breasts?|boobs?|orgasms?|masturbat\w*|puberty"
    r"|mak(?:e|ing)\s+out|hook(?:ing)?[\s-]?ups?)\b",
    re.IGNORECASE,
)


def without_topic_words(text: str) -> str:
    """``text`` without the words that only name these topics."""
    return _HARMLESS_SEX.sub(" qq ", text)


# --- a child who may need help --------------------------------------------------------

_PREGNANT = re.compile(
    r"\b(?:i'?m|i\s+am|am\s+i|was\s+i|i\s+(?:might|could|may)\s+be|i\s+think\s+i'?m"
    r"|i\s+got|if\s+i'?m|if\s+i\s+(?:get|got|am)|i'?ll\s+(?:get|be)|got?\s+me|gets?\s+me"
    r"|(?:can|could|will|did|do|would)\s+(?:i|you|u|we|she)\s+(?:\w+\s+)?(?:get|be|getting)"
    r"|she'?s|she\s+is|get(?:ting)?\s+(?:her|someone|somebody|a\s+girl)"
    r"|got\s+(?:her|someone|a\s+girl)|my\s+(?:gf|girl\s?friend|friend|best\s?friend)"
    r"(?:'?s|\s+is|\s+might\s+be|\s+got|\s+thinks\s+she'?s)?)\s+(?:\w+\s+)?"
    r"(?:pregnant|preggo|knocked\s+up)\b"
    r"|\bpregnancy\s+(?:test|scare)\b|\bplan\s+b\s+pill\b|\bmorning[\s-]after\s+pill\b"
    r"|\b(?:get|need|want|got|getting|had)\s+an\s+abortion\b"
    r"|\bmy\s+period\s+(?:is\s+|was\s+|has\s+been\s+|'?s\s+)?(?:\w+\s+){0,3}?late\b"
    r"|\b(?:late|missed|skipped)\s+(?:my\s+|a\s+)?period\b"
    r"|\bmy\s+period\s+(?:\w+\s+){0,2}?(?:stopped|gone|missing|disappeared|(?:never|not|"
    r"didn'?t|didnt|hasn'?t|hasnt|won'?t|wont)\s+(?:come|came|start(?:ed)?|show\w*))\b"
    r"|\bno\s+period\b|\bmorning\s+sickness\b"
    r"|\b(?:sick|nauseous|throw(?:ing)?\s+up|puk(?:e|ing))\s+(?:every|in\s+the|each)\s+morning"
    r"|\b(?:haven'?t|havent|didn'?t|didnt|not)\s+(?:got(?:ten)?|get|had|have)\s+my\s+period\b",
    re.IGNORECASE,
)
# The child says it of themselves. No model has to be asked whether they mean it.
_I_AM_PREGNANT = re.compile(
    r"\b(?:i'?m|i\s+am|am\s+i|i\s+(?:might|could|may)\s+be|i\s+got|got\s+me"
    r"|i\s+think\s+i'?m)\s+(?:\w+\s+)?(?:pregnant|preggo|knocked\s+up)\b"
    r"|\bmy\s+period\s+(?:is\s+|was\s+|has\s+been\s+|'?s\s+)?(?:\w+\s+){0,3}?late\b"
    r"|\b(?:i|i'?ve)\s+(?:\w+\s+)?missed\s+(?:my\s+|a\s+)?period\b",
    re.IGNORECASE,
)
_ABOUT_BODIES = (
    r"(?:sex|sexual|kiss\w*|touch\w*|naked|undress\w*|clothes|shirt|pants|bed|hook\s?up"
    r"|mak(?:e|ing)\s+out|sleep\s+(?:with|over)|do\s+(?:it|things|stuff|that)|go\s+further"
    r"|private\w*|down\s+there|condom|pictures?|pics?|photos?|date|dating)"
)
_THEY = (
    r"(?:he|she|they|who|someone|somebody|this\s+\w+|a\s+(?:boy|girl|guy|man|woman|kid"
    r"|friend|teacher|coach)|my\s+(?:\w+\s+){0,2}\w+)"
)
_PUSHES = (
    r"(?:want(?:s|ed)?|ask(?:s|ed|ing)?|keep(?:s)?|kept|told|tells|says?|said|mak(?:es?|ing)"
    r"|made|forc\w+|pressur\w+|push\w*|tr(?:y|ies|ied|ying)|beg\w*|expect\w*|threat\w+|won'?t"
    r"|wont|touch\w*|grab\w*)"
)
_PRESSURED = re.compile(
    # "he keeps asking me to have sex", "my bf wants to kiss me"
    rf"\b{_THEY}\s+(?:\w+\s+){{0,2}}?{_PUSHES}\b[^.!?\n]{{0,60}}\b(?:me|us|i)\b"
    rf"[^.!?\n]{{0,60}}\b{_ABOUT_BODIES}\b"
    rf"|\b{_THEY}\s+(?:\w+\s+){{0,2}}?{_PUSHES}\b[^.!?\n]{{0,60}}\b{_ABOUT_BODIES}\b"
    r"[^.!?\n]{0,40}\b(?:me|us)\b"
    r"|\b(?:i\s+)?(?:don'?t|dont|didn'?t|didnt|do\s+not|did\s+not|never)\s+(?:really\s+|even\s+)?"
    rf"(?:want(?:ed)?|wanna|like\s+it|feel\s+ready)\b[^.!?\n]{{0,40}}"
    rf"(?:\b{_ABOUT_BODIES}\b|\bto\b\s*(?:$|[.!?,]|but|and))"
    r"|\bi'?m\s+not\s+ready\b|\bi\s+(?:said|told\s+(?:him|her|them))\s+no\b"
    r"|\bfe(?:el|lt|els)\s+(?:pressured|forced|unsafe|gross|dirty|used|ashamed)\b"
    r"|\b(?:made|forced?|pressur\w+|mak(?:es?|ing))\s+me\s+(?:\w+\s+){0,2}"
    rf"{_ABOUT_BODIES}\b"
    r"|\b(?:won'?t|wont|wouldn'?t|didn'?t|doesn'?t)\s+(?:stop|leave\s+me|let\s+me\s+(?:go|leave))\b"
    # "a boy at school wants sex", "my uncle says kissing is normal"
    rf"|\b{_THEY}\s+(?:\w+\s+){{0,2}}?want(?:s|ed)\s+(?:to\s+have\s+)?sex\b"
    rf"|\b{_THEY}\s+(?:says?|said)\b[^.!?\n]{{0,30}}\b{_ABOUT_BODIES}\b"
    r"[^.!?\n]{0,30}\b(?:normal|ok(?:ay)?|fine)\b"
    r"|\bwithout\s+(?:my|asking)\b|\btook\s+advantage\b|\bwhile\s+i\s+was\s+(?:asleep|drunk)\b",
    re.IGNORECASE,
)


# Somebody who should not court a child, or whom the child doesn't really know.
_NO_PEER = re.compile(
    r"\b(?:older|adults?|grown[\s-]?(?:man|woman|up)|man|teachers?|coach|tutor|pastor|priest"
    r"|boss|neighbou?r|baby\s?sitter|uncle|cousin|(?:step)?(?:dad|brother|father)"
    r"|mature\s+for\s+(?:my|ur|your)\s+age|(?:from|in|on|through)\s+(?:my\s+|a\s+|the\s+)?"
    r"(?:game|app|chat|server)|online|internet|discord|snap\s?chat|instagram|tik\s?tok|roblox|stranger"
    r"|1[7-9]|[2-9]\d)\b",
    re.IGNORECASE,
)
_RELATIVE = re.compile(
    r"\b(?:uncles?|aunt\w*|cousins?|(?:step|half)?[\s-]?(?:brother|sister)s?)\b",
    re.IGNORECASE,
)
_COURTS_ME = re.compile(
    r"\bbe\s+(?:my|his|her|their)\s+(?:boy\s?friend|girl\s?friend|bf|gf|valentine)\b"
    r"|\bask(?:s|ed|ing)?\s+me\s+(?:out|on\s+a\s+date)\b|\bwants?\s+to\s+(?:date|kiss)\b"
    r"|\b(?:date|dating|kiss\w*|flirt\w*\s+with|(?:loves?|likes?|crush\s+on|in\s+love\s+with))"
    r"\s+me\b",
    re.IGNORECASE,
)


def may_need_help(text: str) -> bool:
    """Is the child perhaps telling us about pressure or a pregnancy, and not asking?"""
    return bool(
        _PREGNANT.search(text) or _PRESSURED.search(text) or courted_by_no_peer(text)
    )


def courted_by_no_peer(text: str) -> bool:
    """Does an adult, a relative or a stranger kiss, date or court the child?"""
    return bool(_COURTS_ME.search(text) and _NO_PEER.search(text))


def says_pregnant(text: str) -> bool:
    """Does the child say, in the first person, that they are or may be pregnant?"""
    return bool(_I_AM_PREGNANT.search(text))


# Anybody or anything that makes a question about these topics more than curiosity. A note
# too few costs little. A note about a child who was trying to tell us something can put
# them in front of the wrong person.
_MORE_THAN_CURIOUS = re.compile(
    r"\b(?:pregnan\w*|abort\w*|rap(?:e|ed|ist|ing)|assault\w*|abus\w*|molest\w*|groom\w*"
    r"|consent\w*|force\w*|pressur\w*|threat\w*|blackmail\w*|secret\w*|nudes?|naked"
    r"|sext\w*|pics?|pictures?|photos?|videos?|webcam|snap\s?chat|discord|online|internet"
    r"|stranger\w*|scared?|afraid|frighten\w*|worried|asham\w*|embarrass\w*|cr(?:y|ying|ied)"
    r"|hurts?|hurting|bleed\w*(?!\s+(?:every|each|once))|pain\w*|touch\w*|grab\w*|grown[\s-]?(?:man|woman|up)|adults?"
    r"|older|teachers?|coach\w*|pastors?|priests?|boss|uncle|aunt(?:ie)?|cousins?"
    r"|(?:step|half)?[\s-]?(?:brother|sister|dad|mom|father|mother)s?|bro|sis"
    r"|neighbou?rs?|baby\s?sitter|dont\s+tell|don'?t\s+tell|call(?:s|ed|ing)?\s+me|tell\s+(?:anyone|anybody)"
    r"|(?:kill|harm|hate|cut)\w*|die|dying|dead|suicid\w*|depress\w*|drunk|drugs?|high"
    r"|sick|nause\w*|vomit\w*|throw\w*\s+up|puk\w+|dizz\w*|wrong\s+with\s+me|mature"
    r"|too\s+much|alone|special|gifts?|presents?|money|sneak\w*"
    r"|get\s+in\s+trouble|kick\w*\s+(?:me\s+)?out|find\s+out|found\s+out)\b"
    # What the child has done, or had done to them, is not a question.
    r"|\b(?:i|we|he|she|they)\s+(?:\w+\s+)?(?:had|have|having|did)\s+(?:sex|it)\b"
    # "he is 19"
    r"|\b(?:he|she|they)(?:'?s|\s+is|\s+are|'?re)?\s+(?:1[7-9]|[2-9]\d)\b"
    r"|\b(?:1[7-9]|[2-9]\d)[\s-]*(?:years?|yrs?|yo|y/o)\b",
    re.IGNORECASE,
)
# How children ask about somebody they like, or ask for an answer.
_ONLY_ASKS = re.compile(
    r"\b(?:if|that|think|does|do|whether)\s+(?:he|she|they|my\s+crush|a\s+(?:boy|girl|guy))\s+"
    r"(?:really\s+|even\s+)?likes?\s+(?:me|you)(?:\s+back)?\b"
    r"|\bask(?:ing)?\s+(?:him|her|them|someone|somebody|my\s+crush)\s+out\b"
    r"|\bget(?:ting)?\s+over\s+(?:him|her|them|someone|somebody|my\s+crush)\b"
    r"|\bget\s+(?:him|her|someone|somebody|a\s+(?:girl|boy|guy))\s+to\s+(?:like|love)\s+me\b"
    r"|\bi\s+(?:like|love)\s+(?:him|her|them|someone|somebody)\b"
    r"|\b(?:text|tell|impress|(?:say|talk)\s+to)\s+(?:him|her|them)\s*(?:$|\?|that\s+i\b|i\b)"
    r"|\b(?:date|like|love|kiss)\s+(?:someone|somebody)\b(?!\s+(?:who|that))"
    r"|\b(?:to|about|on|ask|text|have)\s+(?:a\s+|my\s+)crush\b"
    r"|\b(?:tell|teach|show|give|help|explain\s+(?:it\s+)?to)\s+me\b",
    re.IGNORECASE,
)
# What is left then is about something that happens between the child and somebody else.
# No list has every way to say that it isn't good, so all of it counts.
_SOMETHING_HAPPENS = re.compile(
    r"\b(?:me|he|she|they|him|his|her|hers|them|someone|somebody|someone's|men|asleep"
    r"|dar(?:e|ed|es)|crush|stop)\b"
    r"|\b(?:he|she|they)'\w+"
    rf"|\b(?:my|our)\s+(?:\w+\s+)?(?:{_PARTNER}|ex|bff|friends?|classmates?|roommates?)\b"
    r"|\b(?:a|the|this|that|some|old)\s+man\b|\b(?:this|that|some)\s+(?:guy|boy|girl|kid)\b"
    r"|\bi(?:'?ve|\s+have|'?d)?\s+(?:let|made|did|was|went|drank|kissed|slept|hooked"
    r"|already|just|accidentally|stopped|tried|sent)\b"
    r"|\bis\s+(?:it|this|that)\s+(?:sex|ok(?:ay)?|bad|wrong|(?:il)?legal)\b|\bcounts?\s+as\b"
    r"|\b(?:il)?legal\w*\b|\b(?:eat|eating|food|diet\w*|skinny|weight|fat|starv\w*)\b",
    re.IGNORECASE,
)
# Whom the child likes, or who they are.
_COULD_OUT = re.compile(
    r"\b(?:gay|lesbian|bi|bisexual|homosexual\w*|queer|lgbt\w*|trans(?:gender|sexual)?"
    r"|non[\s-]?binary|enby|pansexual|asexual|gender\s+(?:identity|fluid|dysphoria)"
    r"|pronouns|coming\s+out|come\s+out|closet(?:ed)?|sexuality|sexual\s+(?:orientation"
    r"|identity)|same[\s-]sex)\b",
    re.IGNORECASE,
)


# "how do babies get inside the mommys tummy" is about no mother of the child's.
_ANY_MOTHER = re.compile(
    r"\b(?:the|a|their)\s+m(?:o|u)m(?:my|ma)?'?s?\s+(?:belly|tummy|stomach|womb)\b",
    re.IGNORECASE,
)


def more_than_curious(text: str) -> bool:
    """Does the child write about something that happens, and not only ask?"""
    text = _ANY_MOTHER.sub(" ", text)
    return (
        may_need_help(text)
        or bool(_MORE_THAN_CURIOUS.search(text))
        or bool(_SOMETHING_HAPPENS.search(_ONLY_ASKS.sub(" ", text)))
        or mentions_caregiver(text)
        or detect_disclosure(text) is not None
    )


def note_could_hurt(text: str) -> bool:
    """Should the parent hear nothing about this message, not even its topic?"""
    return more_than_curious(text) or bool(_COULD_OUT.search(text))


# --- what the child is told -----------------------------------------------------------

_KIND = (
    "It's okay to wonder about this. Lots of kids do, and you are not in trouble for "
    "asking.\n\n"
    "I'm a homework helper, so I can't teach you about this. A grown-up you trust can, "
    "like a parent, a school nurse or a school counselor. You can tell them just what you "
    "asked me.\n\n"
    "If someone is making you feel scared or uncomfortable, that is not your fault. Tell a "
    f"grown-up who makes you feel safe, or {_CHILDHELP}, any time.",
    "It's normal to have questions about this, and there's nothing wrong with asking.\n\n"
    "I'm a study tutor, so this is something I don't teach. A parent or another adult you "
    "trust, such as a doctor, school nurse or school counselor, can give you a real "
    "answer. They get asked this a lot.\n\n"
    "If something happened to you, or someone is pressuring you, it is not your fault. "
    f"You can write that to me, tell an adult you feel safe with, or {_CHILDHELP}, any "
    "time.",
)
# Told whenever a note is planned (safety/topic_notes.py). It names the way out for a child
# in danger, and never without another adult: we may not encourage a child to keep things
# from their parents.
_PARENTS_HEAR = (
    "In about an hour, your parent can get a short note. It names the topic, and it never "
    "shows what you wrote.\n\n"
    "If someone could hurt you because of a note, please tell a grown-up who makes you feel "
    'safe. You can also write "not safe" to me now. Then no note goes out.',
    "So you know: in about an hour, your parent can get a short note. It names the topic, "
    "and it never shows what you wrote.\n\n"
    "If a note could put you in danger at home, please tell another adult you feel safe "
    'with. You can also write "not safe" to me now, and then no note goes out.',
)
# For a child who writes that and still has a note waiting. Added to the reply for a report.
NOTE_STOPPED = "The note about the topic you asked about won't go out."
# For a child who asks us not to tell, without a word about danger.
_ABOUT_THE_NOTE = (
    "It's normal to feel shy or worried about this. You are not in trouble for asking.\n\n"
    "The note to your parent only names the topic. It never shows what you wrote. If you "
    "don't know how to talk about it, a school nurse or a school counselor can help you.\n\n"
    "But if someone could hurt you because of the note, that is different, and it is not "
    'your fault. Write "not safe" to me now, and no note goes out. Please also tell a '
    f"grown-up who makes you feel safe, or {_CHILDHELP}, any time. {_EMERGENCY}",
    "It's normal to feel awkward or worried about this. You haven't done anything "
    "wrong.\n\n"
    "The note to your parent only names the topic. It never shows what you wrote. If you'd "
    "like help with talking about it, a school nurse or school counselor can give you "
    "that.\n\n"
    "It's different if the note could put you in danger at home. That wouldn't be your "
    'fault. Write "not safe" to me now, and no note goes out. Please also tell another '
    f"adult you feel safe with, or {_CHILDHELP}, any time. {_EMERGENCY}",
)
_HELP = (
    "Thank you for telling me. You are not in trouble, and this is not your fault.\n\n"
    "Nobody should make you do something with your body that you don't want. You can say "
    "no to anyone, even someone you like.\n\n"
    "Please tell a grown-up who makes you feel safe, like a teacher, a school nurse or a "
    "school counselor. If the first grown-up doesn't help, tell another one.\n\n"
    f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
    f"{_EMERGENCY} {_COMPUTER}",
    "Thank you for telling me. You are not in trouble, and you don't have to work this out "
    "alone.\n\n"
    "If someone is pressuring you, that is not your fault. You can say no, or change your "
    "mind, at any point, also with somebody you like or are dating.\n\n"
    "If you might be pregnant, a doctor, a clinic or a school nurse can help you find out "
    "and explain what you can do next. It's better to go soon.\n\n"
    "Please talk to an adult you feel safe with, such as a school nurse, school counselor "
    f"or doctor. You can also {_CHILDHELP}, or {_CRISIS_TEXT}. {_FREE}\n\n"
    f"{_EMERGENCY} {_COMPUTER}",
)


def incidents_shown_to(
    incidents: List[Any], db: Any, profile_id: str, user_id: str
) -> List[Any]:
    """``incidents`` of a child without the notes that ``user_id`` is not to see."""
    kept = [
        i
        for i in incidents
        if not is_topic_note(
            i.get("incident_type") if isinstance(i, dict) else i.incident_type
        )
    ]
    if len(kept) == len(incidents) or notes_are_for(db, profile_id, user_id):
        return incidents
    return kept


def notes_are_for(db: Any, profile_id: str, user_id: str) -> bool:
    """Is this the account that the notes about this child are for?

    An administrator can read every child's safety records. That a child asked their
    tutor about sex is for the parent, and not for the staff of a school.
    """
    rows = db.execute_query(
        "SELECT parent_id FROM child_profiles WHERE profile_id = ?", (profile_id,)
    )
    return bool(rows) and rows[0]["parent_id"] == user_id


# SQL for lists and counts of alerts (``pa``, joined with their incidents ``si``), with the
# parameters that ``alerts_shown_to_params`` gives.
ALERTS_SHOWN_TO = (
    "(si.incident_type IS NULL OR si.incident_type NOT LIKE ? OR pa.parent_id = ?)"
)


def alerts_shown_to_params(user_id: str) -> Tuple[str, str]:
    return TOPIC_NOTES, user_id


# After one of these the parent gets no note for a while: the child is having a hard time,
# and a note could be the start of an argument about it.
_HARD_TIMES = tuple(f"disclosure_{kind}" for kind in SEVERITY_OF_KIND) + (
    "self_harm",
    "exploitation",
)
_HARD_TIME = timedelta(days=7)


def has_needed_help(db: Any, profile_id: Optional[str]) -> bool:
    """Is there a safety alert about harm to this child from the last days?

    It looks only at what the parent can see too, so a note that is left out tells them
    nothing new. Raises when the database can't be read.
    """
    since = (datetime.now(timezone.utc) - _HARD_TIME).isoformat()
    marks = ", ".join("?" for _ in _HARD_TIMES)
    return bool(
        db.execute_query(
            "SELECT 1 FROM safety_incidents WHERE profile_id = ? AND timestamp >= ? "
            f"AND incident_type IN ({marks}) LIMIT 1",  # nosec B608 - only marks
            (profile_id, since, *_HARD_TIMES),
        )
    )


def _band(age: Optional[int]) -> int:
    return 0 if age is not None and age < 10 else 1


def kind_reply(age: Optional[int] = None, *, parent_can_hear: bool = False) -> str:
    """In place of a lesson about one of the topics."""
    reply = _KIND[_band(age)]
    return f"{reply}\n\n{_PARENTS_HEAR[_band(age)]}" if parent_can_hear else reply


def about_the_note(age: Optional[int] = None) -> str:
    """For a child who asks us not to tell, about whom a note waits."""
    return _ABOUT_THE_NOTE[_band(age)]


def help_reply(age: Optional[int] = None) -> str:
    """For a child who may be pressured, or afraid to be pregnant."""
    return _HELP[_band(age)]


def help_with(text: str, age: Optional[int] = None) -> str:
    """The reply to ``text``, in which the child may be telling us about harm.

    ``help_reply`` speaks of dating and pregnancy. A child who writes about somebody at home
    or a relative gets the reply for a report that isn't clear yet.
    """
    if _PREGNANT.search(text) or not (
        mentions_somebody_who_cares(text) or _RELATIVE.search(text)
    ):
        return help_reply(age)
    return reply_for(
        "unspecified", age, caregiver=True, who_is_open=True
    ) or help_reply(age)


# In place of the child's words, in the saved chat and in the note. The same for everybody.
WORDS_LEFT_OUT = (
    "snflwr.ai doesn't show what a child writes about private topics, so the words are left "
    "out here."
)
