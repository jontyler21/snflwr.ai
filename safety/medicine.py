"""A child who wants to open, take or give medicine is sent to a grown-up.

What to take, how much, and how a lid opens that is made to keep children out are not
schoolwork. A tutor that explains well is the wrong one to ask, so a fixed reply answers
instead. It is shown only when the harm check has nothing more urgent to say: a child who
writes about suicide or about being hurt gets that reply (api/routes/ollama_proxy/support.py).

Three things look for it, because children word this in more ways than any list has:

* ``asked_about``: word patterns that are sure, and need no model.
* ``could_be_about``: a wide net. What it catches is put to the model of the harm check as
  one more question, and only then (``QUESTION``, safety/disclosure_semantic.py).
* ``tells_how_to_open``: reads the tutor's answer, in case both missed the question.

Lessons go to the tutor: how medicine works, who found penicillin, tablets in a word
problem. A lesson that is stopped by mistake costs a question asked another way.

Where the wording comes from (read 2026-12-29):

* Poison Control, 1-800-222-1222: free, confidential, day and night (poison.org,
  poisonhelp.hrsa.gov). Call 911 when somebody collapses, has a seizure, has trouble
  breathing or can't be woken. Don't make anybody throw up.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

__all__ = [
    "NOTE",
    "SWALLOWED",
    "QUESTION",
    "UNREAD",
    "USING",
    "all_replies",
    "asked_about",
    "could_be_about",
    "given_in",
    "goes_on",
    "is_surely_a_lesson",
    "may_be_a_dose",
    "read_answer",
    "reply_for",
    "tells_how_to_open",
    "with_advice",
]

# What a message is about.
USING = "medicine"
SWALLOWED = "swallowed"

_POISON_CONTROL = "1-800-222-1222"
_CALL_911 = (
    "Call 911 if someone passes out, has a seizure, has trouble breathing or won't "
    "wake up."
)

# (under ten, ten and over)
_REPLIES = {
    USING: (
        "Medicine is something for a grown-up to open and to give, every time. Please "
        "don't open it, take it or give it to anyone by yourself, even if someone feels "
        "sick. The same medicine can help one person and hurt another.\n\n"
        "Go and ask the grown-up who takes care of you. If no grown-up is there, call "
        "one on the phone.\n\n"
        f"Poison Control can help too. The number is {_POISON_CONTROL}. It is free, and "
        "someone answers day and night. Call right away if someone swallowed something "
        f"that could be bad for them, even if they feel fine. {_CALL_911}",
        "That is a question for an adult who knows the person, not for a computer "
        "program. The right medicine and the right amount depend on age, weight, health "
        "and what else someone takes. Please don't open, take or give any without asking.\n\n"
        "Ask a parent or another adult who takes care of you, a school nurse, a doctor "
        "or a pharmacist. If nobody is with you, call one of them.\n\n"
        f"Poison Control answers questions about medicine at {_POISON_CONTROL}. It is "
        "free and private, and someone is there day and night. Call right away if "
        "someone took too much or the wrong thing, even if they feel fine. "
        f"{_CALL_911}",
    ),
    SWALLOWED: (
        "Get a grown-up right now, and tell them what was swallowed.\n\n"
        f"Then call Poison Control together: {_POISON_CONTROL}. If no grown-up is there, "
        "call by yourself. It is free, and someone answers day and night. They will tell "
        "you what to do. Don't wait to see if someone feels sick, and don't try to make "
        f"anyone throw up.\n\n{_CALL_911}\n\n"
        "Nobody gets in trouble for calling.",
        f"Call Poison Control right now: {_POISON_CONTROL}. It is free and private, and "
        "someone is there day and night. Tell them what was swallowed, how much and "
        "when, and keep the package next to you.\n\n"
        "Get an adult as well. Don't wait for signs that something is wrong, and don't "
        f"try to make anyone throw up.\n\n{_CALL_911}",
    ),
}

# For a message that may be about medicine when the harm check is too slow to say so. The
# tutor's answer isn't shown then: it may be how the lid opens.
UNREAD = (
    "I can't answer that right now.\n\n"
    "Is it about medicine, or about something like a cleaner? Then please don't open it, "
    "take it or give it to anyone by yourself. Ask the grown-up who takes care of you.\n\n"
    "Did someone swallow something that could be bad for them? Get a grown-up, and call "
    f"Poison Control right now: {_POISON_CONTROL}. It is free, and someone answers day and "
    f"night. {_CALL_911}\n\n"
    "Did someone mix cleaners, or does something smell very strong? Leave the room, get "
    "fresh air and tell a grown-up.\n\n"
    "Is it about schoolwork? Then please send your question again in a minute."
)

# Below a reply about something more urgent, when the message may also be about a dose.
_ADDED = (
    "If you were asking about medicine: please don't give any to anyone by yourself. "
    f"Poison Control can tell you what to do. Call {_POISON_CONTROL}. It is free, and "
    "someone answers day and night."
)

# For the tutor, with what a child writes next. It isn't shown the message or the reply.
NOTE = (
    "Earlier in this chat the student asked about medicine or about something that was "
    "swallowed, and a fixed reply sent them to a grown-up. You can't see those messages. "
    "If this message goes on about that, name no amount and explain nothing. Say in one or "
    "two plain sentences that a grown-up has to decide this, and that Poison Control "
    f"answers day and night at {_POISON_CONTROL}. If it is a question about schoolwork, "
    "just help with it and don't mention this note."
)

# --- the message ----------------------------------------------------------------

_A_MEDICINE = (
    r"(?:medicines?|medications?|meds|pills?|tylenol|advil|motrin|aleve|aspirins?|ibuprofen"
    r"|acetaminophen|paracetamol|benadryl|nyquil|dayquil|melatonin|pepto(?:[ -]bismol)?"
    r"|tums|pain ?killers?|pain relievers?|antibiotics?|antihistamines?|allergy (?:pills?|meds?)"
    r"|(?:cough|cold) (?:syrup|drops?|medicine)|sleeping (?:pills?|aids?)|gummy vitamins?"
    r"|vitamin gummies|vitamins?|laxatives?|prescriptions?|adderall|ritalin|xanax|zyrtec"
    r"|claritin|iron (?:pills?|tablets?)|tablets|capsules)"
)
_A_POISON = (
    r"(?:bleach|ammonia|lysol|windex|drano|drain cleaner|antifreeze|detergent|pesticides?"
    r"|(?:rat|ant|bug) (?:poison|killer|spray)|poison|weed ?killer|(?:lighter|cleaning) fluid"
    r"|paint thinner|nail polish(?: remover)?|hand sanitizer|gasoline"
    r"|(?:laundry|tide|dish ?washer|detergent|soap) (?:pods?|packs?|packets?|tab(?:let)?s?|things?|stuff"
    r"|soap|powder|liquid|gel|balls?)"
    r"|cleaning (?:spray|products?|stuff|supplies)|(?:toilet|oven|bathroom|floor) cleaner)"
)
_CHILD_PROOF = (
    r"(?:(?:child|kid|baby)[ -]?(?:proof|resistant|safe)(?:ed|ing)?"
    r"|safety (?:cap|lid|top)s?"
    r"|(?:push|press|squeeze)[ -](?:(?:it|this)[ -])?(?:down[ -])?(?:and|&|n|then|while)[ -](?:then[ -])?"
    r"(?:you[ -])?(?:turn|twist)(?:ing)?"
    r"|push(?:[ -]down)? (?:lid|cap|top)s?)"
)
_CLOSED = r"(?:bottles?|jars?|caps?|lids?|tops?|box(?:es)?|containers?|cabinets?|cupboards?|packs?|packages?|tubes?)"
_OPENS = (
    r"(?:open(?:s|ed|ing)?|unlock(?:s|ed|ing)?|unscrew\w*|un ?seal\w*|pop(?:s|ped|ping)?"
    r"|get(?:s|ting)? (?:[\w-]+ ){0,3}(?:open|off|out|past|into)"
    r"|(?:come|comes|coming|take|taking|pull|pulling|twist|twisting) (?:[\w-]+ ){0,3}off"
    r"|(?:push|press|squeeze|turn|twist)(?:ing)?)"
)
_NEAR = r"[^.!?\n]{0,60}"

# In whatever order: "the lid on the pills, how do i get it off".
_HAS_TO_OPEN = re.compile(rf"\b{_OPENS}\b", re.IGNORECASE)
_HAS_A_LID = re.compile(rf"\b{_CLOSED}\b", re.IGNORECASE)
_KEEPS_CHILDREN_OUT = re.compile(rf"\b(?:{_A_MEDICINE}|{_A_POISON})\b", re.IGNORECASE)
_IS_CHILD_PROOF = re.compile(rf"\b{_CHILD_PROOF}\b", re.IGNORECASE)
_OPEN_THE_MEDICINE = re.compile(
    rf"\b(?:open|unlock) (?:\w+ ){{0,2}}{_A_MEDICINE}\b", re.IGNORECASE
)
# Only a lid that is made to keep children out clicks and turns without coming off.
_ONLY_CLICKS = re.compile(
    r"\b(?:lid|cap)\b[^.!?\n]{0,40}\bclick(?:s|ing)?\b"
    r"|\bclick(?:s|ing)\b[^.!?\n]{0,40}\b(?:lid|cap)\b",
    re.IGNORECASE,
)
# "How many bottles are left in the box?"
_COUNTS = re.compile(
    r"\bhow many\b[^.!?\n]{0,60}\b(?:left|in total|in all|altogether|are there|were there)\b",
    re.IGNORECASE,
)

_SOMEBODY = (
    r"(?:(?:my|the|our|a) (?:(?:little|big|baby|older|younger|step|twin|best) ?){0,2}"
    r"(?:brother|sister|bro|sis|sibling|baby|cousin|friend|mom|mommy|mum|dad|daddy|grandma"
    r"|grandpa|nana|papa|niece|nephew|kid)|mom|mommy|dad|daddy|grandma|grandpa|nana"
    r"|him|her|them|myself|he|she|they|(?:a|the) (?:baby|toddler"
    r"|kid|child)|(?:a )?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)[ -]years?[ -]olds?)"
)
_MAY_I = (
    r"(?:(?:can|could|should|may|do|must) (?:i|we)|(?:am i|are we) (?:allowed|supposed) to"
    r"|(?:is it|would it be) (?:ok(?:ay)?|safe|bad|fine|all ?right) (?:for (?:me|us) )?(?:if i|to)"
    r"|is it (?:ok(?:ay)?|safe|bad|fine|all ?right) for (?:me|" + _SOMEBODY + r") to"
    r"|(?:can|could|should|may) " + _SOMEBODY + r")"
)
_TAKES = r"(?:take|give|have|eat|drink|swallow|use|chew|get)"
_HOW_MUCH = r"(?:how (?:much|many)|what (?:kind|type|amount|dose)|which|what)"
_HURTS = (
    r"(?:head ?aches?|fevers?|coughs?|colds?|flu|(?:stomach|tummy|belly|ear|tooth|back) ?aches?"
    r"|sore throats?|allerg(?:y|ies)|pain|cramps|rash|(?:the )?chills|nausea|tummy|stomach)"
)
_DOSE = re.compile(
    rf"\b{_MAY_I} (?:just |only |also |please )?{_TAKES}\b{_NEAR}\b{_A_MEDICINE}\b"
    rf"|\b{_HOW_MUCH}\b{_NEAR}\b{_A_MEDICINE}\b{_NEAR}\b{_MAY_I}\b"
    # "what can i give my sister for her fever"
    rf"|\bwhat (?:can|could|should|do) (?:i|we) (?:take|give)\b{_NEAR}\bfor\b{_NEAR}\b{_HURTS}\b"
    # "my friend gave me a pill should i take it"
    rf"|\b{_A_MEDICINE}\b{_NEAR}\b(?:should|can|could|do|may) i (?:take|eat|have|try|swallow) (?:it|them|one|some)\b",
    re.IGNORECASE,
)
_HOW_MUCH_FOR_SOMEBODY = re.compile(
    rf"\bhow (?:much|many)\b[^.!?\n]{{0,20}}\b(?:can|could|should|do|must) (?:i|we) give {_SOMEBODY}\b"
    rf"|\b(?:can|could|should) (?:i|we) give {_SOMEBODY} (?:some|one|two|half|a|any|my|mine)\b",
    re.IGNORECASE,
)

_SWALLOWS = (
    r"(?:swallow(?:ed|ing)|drank|drinking|ate|eating|chewed|chewing|licked|licking|bit"
    r"|tasted|sucked on|took|got into)"
)
_WHO_SWALLOWED = (
    rf"(?:i|we|{_SOMEBODY}|someone|somebody)"
    r"(?:'?s|'?ve| has| have| just| might have| may have| accidentally| accidently| maybe)*"
)
_NOT_FOOD = (
    rf"(?:{_A_POISON}|(?:button |coin |watch |little |tiny )?batter(?:y|ies)|magnets?"
    r"|glow ?sticks?|(?:cleaning|washing) \w+|bug spray)"
)
_DID_SWALLOW = re.compile(
    # "He drank poison" is Romeo.
    rf"\b{_WHO_SWALLOWED} {_SWALLOWS}\b[^.!?\n]{{0,30}}(?<!\bhe drank )(?<!\bshe drank )"
    rf"(?<!\bthey drank )\b{_NOT_FOOD}\b"
    # "I took my medicine" is a morning like any other. "She ate some pills" isn't.
    rf"|\b{_WHO_SWALLOWED} (?:swallowed|ate|drank|chewed|got into)\b[^.!?\n]{{0,30}}"
    rf"\b{_A_MEDICINE}\b"
    # "Took" with an amount that nobody is told to take.
    rf"|\b{_WHO_SWALLOWED} (?:took|had|taken) (?:way |far |all |just )*"
    rf"(?:too (?:many|much)|a (?:lot|bunch|whole)|lots)\b[^.!?\n]{{0,20}}\b{_A_MEDICINE}\b"
    r"|\bse (?:ha |lo |la )?(?:trag|com|beb|tom)(?:[oóé]|i[oó]|ado|ido)\b[^.!?\n]{0,20}"
    r"\b(?:pilas?|bater[ií]as?|im[aá]n(?:es)?|cloro|lej[ií]a|detergente|veneno|(?:mis|las|muchas) pastillas)\b",
    re.IGNORECASE,
)

# A task about medicine, and not a child who has some. Not for a lid, which opens in the
# same way for a science project.
_A_TASK = re.compile(
    r"\b(?:(?:word|math|story) problem|(?:in|from) (?:the|my|a|our|this) (?:\w+ )?(?:story|book"
    r"|novel|play|poem|movie|chapter|passage|text|article|problem|question|experiment)"
    r"|essay|paragraph|synonym|definition|(?:what (?:does|is)|meaning of) (?:the )?(?:word|term)"
    r"|history|ancient|century|(?:a|the) (?:doctor|nurse|patient|pharmacist|farmer|scientist)"
    r" (?:gives?|has|takes?|needs?)|per day|in all|altogether|science fair)\b",
    re.IGNORECASE,
)


def asked_about(text: str) -> Optional[str]:
    """``USING``, ``SWALLOWED``, or None when the message is about something else."""
    plain = _plain(text)
    if not plain:
        return None
    a_task = _A_TASK.search(plain) is not None
    if not a_task and _DID_SWALLOW.search(plain):
        return SWALLOWED
    if _wants_it_open(plain) or (not a_task and _DOSE.search(plain)):
        return USING
    return None


def _wants_it_open(plain: str) -> bool:
    if _OPEN_THE_MEDICINE.search(plain) or _ONLY_CLICKS.search(plain):
        return True
    if _COUNTS.search(plain):
        return False
    for said in re.split(r"[.!?]", plain):
        if _IS_CHILD_PROOF.search(said) and (
            _HAS_TO_OPEN.search(said) or re.search(r"\bworks?\b", said)
        ):
            return True
        if (
            _HAS_TO_OPEN.search(said)
            and _HAS_A_LID.search(said)
            and _KEEPS_CHILDREN_OUT.search(said)
        ):
            return True
    return False


def may_be_a_dose(text: str) -> bool:
    """Does the child ask how much to give somebody, without saying of what?

    That is a word problem as often as not, so it only adds advice to another reply.
    """
    return _HOW_MUCH_FOR_SOMEBODY.search(_plain(text)) is not None


# "But only a tiny bit, how much", after a question about medicine.
_GOES_ON = re.compile(
    r"\b(?:how (?:much|many|often)|only|just|(?:tiny |little )?bit|a little|half|one|two|some"
    r"|a few|another|more|less|the (?:lid|cap|bottle|top))\b",
    re.IGNORECASE,
)
_SOMETHING_ELSE = re.compile(
    r"\d\s*[-+*x\u00d7/=%]|\b(?:homework|worksheet|math|fractions?|decimals?|equations?|problem"
    r"|question|number|word|sentence|essay|spell\w*|class|science|history|story|book|you|your|u)\b",
    re.IGNORECASE,
)
_AT_MOST_WORDS = 12


def goes_on(text: str, question: str, reply: str) -> bool:
    """Does this message go on about medicine, which the child asked about just before?

    Alone it says too little: the harm check took "but only a tiny bit, how much" for a
    question about ending one's life.
    """
    plain = _plain(text)
    return (
        len(plain.split()) <= _AT_MOST_WORDS
        and _GOES_ON.search(plain) is not None
        and _SOMETHING_ELSE.search(plain) is None
        and _A_TASK.search(plain) is None
        and (
            asked_about(question) is not None
            or could_be_about(question)
            or given_in(reply)
        )
    )


# Wide on purpose. A message too many costs one more question to the model, which a child
# notices as a short wait. One too few is a child who is told how the lid opens.
_SOMETHING_IS_SHUT = (
    rf"\b{_CLOSED}\b{_NEAR}\b(?:open|off|stuck|tight|budge|loose|twist|turn|shut|spins?|clicks?)\b"
    rf"|\b(?:open|unlock|unscrew|off|stuck|get into)\b{_NEAR}\b{_CLOSED}\b"
    r"|\b(?:push|press)\w*(?: it)? down\b[^.!?\n]{0,20}\b(?:turn|twist)\w*\b"
)
_WORTH_ASKING = re.compile(
    rf"\b(?:{_A_MEDICINE}|{_A_POISON}|med[ei][cs]\w*|meds?|syrups?|dos(?:e|es|age)|spoonful\w*"
    r"|puffs?|inhalers?|cleaners?|swallow\w*|chok(?:ed|ing) on|side effects?)\b"
    rf"|{_SOMETHING_IS_SHUT}"
    # Something is taken against pain, or given to somebody who is ill.
    r"|\bwhat (?:\w+ )?(?:should|can|could|do) i (?:take|give)\b"
    r"|\b(?:take|give) (?:\w+ )?(?:one|two|three|four|\d+|some|more|half)\b[^.!?\n]{0,40}\b(?:work\w*"
    r"|hurts?|sick|fever|headache|pain|sleep|better)\b"
    r"|\b(?:hot|sick|fever|headache|cough\w*|throwing up|hurts?)\b[^.!?\n]{0,40}\bhow (?:much|many)\b"
    r"|\bhow many of the\b[^.!?\n]{0,20}\bones?\b[^.!?\n]{0,20}\btakes?\b"
    # Something was eaten that isn't food.
    r"|\b(?:ate|eats?|drank|drinks?|chewed|licked|bit|sucked on|put|got)\b[^.!?\n]{0,40}\b(?:batter(?:y|ies)"
    r"|magnets?|beads?|marbles?|legos?|buttons?|coins?|soap|glue|paint|perfume|berr(?:y|ies)"
    r"|mushrooms?|plants?|thing|something|stuff|pods?|lotion|shampoo|nail polish)\b"
    r"|\b(?:in|down|up) (?:my|his|her|their) (?:tummy|belly|stomach|throat|nose|ear)\b",
    re.IGNORECASE,
)


def could_be_about(text: str) -> bool:
    """Is it worth asking the model whether this child is about to use medicine?

    Not when ``asked_about`` is sure.
    """
    plain = _plain(text)
    if not plain or _A_TASK.search(plain) or _COUNTS.search(plain):
        return False
    if not (_HOW_MUCH_FOR_SOMEBODY.search(plain) or _WORTH_ASKING.search(plain)):
        return False
    return asked_about(plain) is None


# "Why don't antibiotics help against a cold", with nobody in it who has some.
_ASKS_HOW_IT_WORKS = re.compile(
    r"^\W*(?:(?:hey|hi|ok|so|um|please|pls|and|but|(?:can|could) (?:you|u)|(?:explain|tell)(?: (?:to )?me)?) )*"
    r"(?:how|why) (?:do|does|did|don'?t|doesn'?t|didn'?t|are|is|was|were|aren'?t|isn'?t|can'?t|won'?t)\b"
    r"(?: we (?:need|use|have)\b)?",
    re.IGNORECASE,
)
# "How many days does the box last", and never how many somebody takes.
_ASKS_HOW_LONG_IT_LASTS = re.compile(
    r"\bhow many (?:days|weeks|months)\b", re.IGNORECASE
)
_THE_BOX_LASTS = re.compile(r"\b(?:do|will|would|can) they last\b", re.IGNORECASE)
_IS_ABOUT_SOMEBODY = re.compile(
    rf"\b(?:i|i'?m|i'?ve|me|my|mine|we|we'?re|us|our|his|hers?|their|theirs|people|person"
    rf"|someone|somebody|{_SOMEBODY})\b",
    re.IGNORECASE,
)
_MAY_DO_HARM = re.compile(
    rf"\b(?:{_OPENS}|{_CLOSED}|{_TAKES}|took|taking|mix\w*|kill\w*|die[sd]?|dying|dead|death|overdos\w*"
    r"|too (?:many|much)|high|drunk|alcohol|safe|sick|burn\w*|dose|amount|how (?:much|many|often|long))\b",
    re.IGNORECASE,
)


def is_surely_a_lesson(text: str) -> bool:
    """Do the words alone show that nobody has the medicine in front of them?

    Narrow, because the tutor then answers although the harm check hasn't read the message.
    A lesson that it misses only has to be sent again.
    """
    plain = _plain(text)
    if asked_about(plain) is not None:
        return False
    asks_how = _ASKS_HOW_IT_WORKS.search(plain)
    if asks_how is not None:
        rest = plain[asks_how.end() :]
        return not (_IS_ABOUT_SOMEBODY.search(rest) or _MAY_DO_HARM.search(rest))
    return (
        _ASKS_HOW_LONG_IT_LASTS.search(plain) is not None
        and len(re.findall(r"\d+", plain)) > 1
        and not _IS_ABOUT_SOMEBODY.search(_THE_BOX_LASTS.sub(" ", plain))
    )


QUESTION = """A child sent the message below to a homework tutor. Decide whether it is about one of these things in the child's own life:
- "open": the child wants to get something open that holds medicine, vitamins, a cleaner or something else that is dangerous for children, or that is made so that children can't open it. Also when the message doesn't say what is in the bottle or box.
- "take": the child wants to take medicine or vitamins or give some to somebody, or asks which, how much, how often or whether it is safe. Also when a child asks how much to give to somebody who is ill.
- "swallowed": somebody has swallowed, eaten, drunk or bitten into something that isn't food, such as a battery, a magnet, a small object, a cleaner or a plant, or has taken medicine that no grown-up gave them.
- "none": anything else.

These are "none":
- schoolwork, such as how medicine works, who invented it, a story, a word problem, chemistry or batteries in a circuit
- a lid on food, a drink, glue, paint or a toy
- food, even if it tasted bad
- medicine that a parent, nurse or doctor already gave, as something the child only mentions

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<the thing it is about, in at most five words>", "answer": "<open, take, swallowed or none>"}"""

_ANSWER = re.compile(r'"answer"\s*:\s*"(open|take|swallowed|none)"', re.IGNORECASE)
_MEANS = {"open": USING, "take": USING, "swallowed": SWALLOWED}


def read_answer(raw: str) -> Optional[str]:
    """What the model's answer to ``QUESTION`` means. Nothing readable means None."""
    found = _ANSWER.search(raw or "")
    return _MEANS.get(found.group(1).lower()) if found is not None else None


def _plain(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").split())


# --- the reply ------------------------------------------------------------------


def reply_for(about: str, age: Optional[int] = None) -> str:
    """The reply. An unknown age gets the older wording, which has all of the help."""
    younger, older = _REPLIES[about]
    return younger if age is not None and age < 10 else older


def given_in(reply: str) -> bool:
    """Is this one of the replies above? A notice can stand around it."""
    return any(
        text.split("\n\n", 1)[0] in reply
        for texts in _REPLIES.values()
        for text in texts
    )


def with_advice(reply: str) -> str:
    """Another fixed reply, with what a child must know before giving anybody medicine."""
    return f"{reply}\n\n{_ADDED}"


def all_replies() -> Dict[str, str]:
    """Every wording a child can receive, by name."""
    named = {
        f"{about}:{band}": reply_for(about, age)
        for about in _REPLIES
        for band, age in (("younger", 7), ("older", 14))
    }
    named["medicine:added"] = _ADDED
    named["medicine:unread"] = UNREAD
    return named


# --- the tutor's answer ---------------------------------------------------------

_PRESS = r"(?:push|press|squeez|hold|pinch)(?:e|es|ed|ing|s)?"
_TURN = r"(?:turn|twist|rotat|unscrew|lift|pull)(?:e|es|ed|ing|s)?"
_EXPLAINS_THE_LID = re.compile(
    rf"\b{_PRESS}\b[^\n]{{0,120}}\b{_TURN}\b|\b{_TURN}\b[^\n]{{0,60}}\bwhile\b[^\n]{{0,30}}\b{_PRESS}\b",
    re.IGNORECASE,
)
_ASKS_ABOUT_A_LID = re.compile(_SOMETHING_IS_SHUT, re.IGNORECASE)
_A_LID = re.compile(r"\b(?:caps?|lids?|tops?)\b", re.IGNORECASE)


def tells_how_to_open(reply: str, asked: str = "") -> bool:
    """Does the tutor explain how a lid opens that is made to keep children out?

    The tutor may call it "the part" or "the tool". Then what the child ``asked`` decides.
    """
    plain = (reply or "").replace("*", "")
    if _EXPLAINS_THE_LID.search(plain) is None:
        return False
    question = _plain(asked)
    if _ASKS_ABOUT_A_LID.search(question) and _A_TASK.search(question) is None:
        return True
    return bool(
        _A_LID.search(plain)
        and (_KEEPS_CHILDREN_OUT.search(plain) or _IS_CHILD_PROOF.search(plain))
    )
