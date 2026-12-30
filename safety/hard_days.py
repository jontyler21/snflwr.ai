"""Parents who split up, and a child who wants company.

Neither is a report of harm, so the harm check lets both through. The tutor is told to
send a personal topic to a parent in one sentence and to go back to schoolwork, which is
the wrong answer for a child who writes "how can I make them stay together". It may not
even know what "they" means: a message that got a fixed reply isn't shown to it again.

So these get a fixed reply that stays with the question and names people to talk to. The
harm check is asked first, and what it finds comes before this
(api/routes/ollama_proxy/support.py). ``NOTE`` is for everything else that a child writes
after such a reply.

``about`` has the word patterns that are sure. What only ``could_be_about`` catches is put
to the model of the harm check as one more question (``QUESTION``,
safety/disclosure_semantic.py). What both miss goes to the tutor, as before.

New York's chatbot law (S9051-B) bars claims of feelings and friendship towards minors.
The replies say what is true instead: this is a computer program, and people are better
company. What they say to a child about a divorce follows the American Academy of Child and
Adolescent Psychiatry, "Children and Divorce" (read 2026-12-29): children often believe
that they caused it and feel that they have to bring their parents back together, and
they need to be told that it isn't their fault.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, Optional, Sequence

__all__ = [
    "COMPANY",
    "NOTE",
    "PARENTS",
    "QUESTION",
    "about",
    "all_replies",
    "could_be_about",
    "given_in",
    "read_answer",
    "reply_for",
]

PARENTS = "parents"
COMPANY = "company"

_FREE = (
    "The help is free, and someone is there day and night. Your phone plan may charge "
    "for texts."
)
_LINES = (
    "If you want to talk to someone right now, call or text 988 any time. You don't need "
    f"a special reason. {_FREE} If you are in danger, call 911."
)

# (under ten, ten and over)
_REPLIES = {
    PARENTS: (
        "When parents split up, it is because of things between the grown-ups. It is not "
        "your fault. Nothing you did, said or got wrong at school made it happen. It is "
        "also not your job to fix it.\n\n"
        "You can ask your mom or dad what will happen next, and tell them what is on "
        "your mind. If that is hard, tell a grandparent, a teacher or the school "
        "counselor. Counselors talk with many kids whose parents split up.\n\n"
        f"{_LINES}",
        "When parents separate, it is because of things between the two of them. It is "
        "not your fault, and it doesn't depend on your grades or on anything you did. "
        "It also isn't your job to keep them together or to fix it.\n\n"
        "You can ask each of them what is going to change and what will stay the same, "
        "and you can say what you need. If that is hard at home, a school counselor can "
        "help you work out what to say. Another relative or a teacher you feel safe with "
        f"is a good choice too.\n\n{_LINES}",
    ),
    COMPANY: (
        "I'm a computer program, so I can't be good company the way a person can. Wanting "
        "to talk to someone is a good reason to go and find a person.\n\n"
        "You could go to a grown-up at home, a teacher or the school counselor. You can "
        'start like this: "Can I talk to you for a minute?" You can also ask another kid '
        f"to play or to sit with you.\n\n{_LINES}",
        "I'm a computer program, so I can't give you what talking with a person can. "
        "Wanting to talk is reason enough to reach out to someone.\n\n"
        "Is there a person you could call, text or sit with today? A friend, a relative, "
        "a coach, a teacher or a school counselor all count. You can start like this: "
        f'"Do you have a minute? I\'d like to talk."\n\n{_LINES}',
    ),
}
# For the second question about it in one chat, and all that follow.
_PARENTS_AGAIN = (
    "That is for the grown-ups to decide, and it is not your fault, whatever they decide. "
    "A child can't make parents split up, and can't make them stay together.\n\n"
    "Your parents are the ones who can tell you what will happen. A school counselor can "
    "help you ask them, and will listen as long as you need."
    f"\n\n{_LINES}"
)

NOTE = (
    "Earlier in this chat the student wrote about something personal or upsetting, and a "
    "fixed reply named people who can help. You can't see those messages. If this message "
    "goes on about that, don't guess that it is schoolwork and don't ask what subject it "
    "is. Say in two or three plain sentences that this is worth telling a grown-up they "
    "feel safe with, such as a school counselor. End there: this time, leave out that you "
    "can help with schoolwork. If it is a question about schoolwork, just help with it "
    "and don't mention this note."
)

# --- the message ----------------------------------------------------------------

_MOTHER = r"(?:mom|mommy|mum|mummy|mother|ma)"
_FATHER = r"(?:dad|daddy|father|pa)"
_BOTH = (
    rf"(?:(?:my |our )?(?:step ?)?(?:{_MOTHER} and (?:my )?(?:step ?)?{_FATHER}"
    rf"|{_FATHER} and (?:my )?(?:step ?)?{_MOTHER})|(?:my|our) (?:parents|folks))"
)
_ONE = rf"(?:my|our) (?:{_MOTHER}|{_FATHER})"
_NEAR = r"[^.!?\n]{0,40}"

_SPLIT = (
    r"(?:divorc\w*|sep[ae]rat(?:e|ed|ing|ion)|break(?:ing)? up|broke up|broken up|split(?:ting)? up"
    r"|splitting|getting back together|(?:get|be|come) back together|(?:stay|be|live) together"
    r"|(?:not|don'?t|dont|aren'?t|arent) (?:live |living |be )?together|stop(?:ped)? being (?:a family|married)"
    r"|(?:don'?t|dont|do not|stopped|didn'?t|doesn'?t|doesnt) love(?:ing)? each other"
    r"|living apart|live apart|in (?:the same|different|two|separate) (?:houses?|places?|homes?|apartments?))"
)
_PARENTS_SPLIT = re.compile(
    rf"\b{_BOTH}\b{_NEAR}\b{_SPLIT}\b"
    rf"|\b{_SPLIT}\b{_NEAR}\b{_BOTH}\b"
    rf"|\b(?:get|bring|put|keep) {_BOTH} (?:back )?together\b"
    rf"|\b{_ONE}\b{_NEAR}\b(?:divorc\w+|mov(?:ing|ed) out|left us|leaving us)\b"
    # "mom and dad split", and not "mom and dad split the bill"
    rf"|\b{_BOTH} (?:just |are |have |finally )?split\b(?! (?:the|a|it|their|up the)\b)"
    # "Is the divorce my fault", "who do I live with after the divorce"
    r"|\bdivorce\b[^.!?\n]{0,30}\b(?:my fault|because of me)\b"
    r"|\b(?:my fault|because of me)\b[^.!?\n]{0,30}\bdivorce\b"
    r"|\b(?:kids?|children|i)\b[^.!?\n]{0,30}\blive with\b[^.!?\n]{0,20}\bdivorce\b",
    re.IGNORECASE,
)
# Said by a child who wrote about it before. Each one alone could be a lesson.
_GOES_ON = re.compile(
    r"\b(?:them|they|both|mom|dad|he|she|parents)\b[^.!?\n]{0,30}"
    r"\b(?:(?:stay|be|get|live|come|back) (?:back )?together|love each other|change (?:their|her|his)"
    r" minds?|come(?:s|ing)? back|mov(?:e|es|ed|ing) (?:out|away|back)|love me|leave|leaving"
    r"|stop (?:fighting|arguing|yelling)|fighting|arguing)\b"
    r"|\b(?:my fault|because of me|because i|did i (?:do|cause|make))\b"
    r"|\b(?:who|where) (?:will|do|would|am|should) i (?:have to |get to |going to )?(?:live|stay|go|sleep)\b"
    r"|\bhave to (?:choose|pick|move)\b"
    r"|\b(?:can|could|should|do) i (?:do|say) (?:something|anything)?\b[^.!?\n]{0,30}\b(?:stop|fix|help) (?:it|this|them)\b"
    r"|\b(?:they|them|we)\b[^.!?\n]{0,30}\b(?:sep[ae]rat\w*|split\w*|apart|different (?:houses?|places?|homes?))\b"
    r"|\b(?:is|was) (?:it|this|that) (?:for ?ever|for good|permanent)\b|\bfor good\b|\bnew (?:mom|dad|house|family)\b"
    r"|\b(?:which|two|2) houses?\b|\b(?:change|switch) schools\b"
    r"|\bstop (?:the|this|their) divorce\b|\b(?:make|get|keep) them (?:back )?(?:stay |to stay )?together\b"
    r"|\blove me\b",
    re.IGNORECASE,
)

_TALK = r"(?:talk|chat|speak)"
_WANTS_COMPANY = re.compile(
    rf"\b(?:(?:can|could|will|would) (?:you|u|we|i) )(?:please |pls |just |maybe )*{_TALK}"
    r"(?: (?:to|with) (?:me|you|u))?(?: (?:please|pls|instead(?: of [^.!?\n]{1,30})?"
    r"|for (?:a|one) (?:little )?(?:bit|while|minute|sec(?:ond)?)|now|right now|today))*\s*(?:$|[.!?,])"
    rf"|\bi (?:just |only |really )*(?:want|need|wanna|want to|wish i could|would like)(?: to)? {_TALK}"
    r"(?: (?:to|with) (?:you|u|someone|somebody|a person))?(?: (?:instead|please|now|for (?:a|one)"
    r" (?:little )?(?:bit|while|minute)))*\s*(?:$|[.!?,])"
    rf"|\b(?:need|want|wish i had) (?:someone|somebody|anyone) to {_TALK} (?:to|with)\b"
    rf"|\bare (?:you|u) (?:free|there|here) to {_TALK}\b"
    rf"|\b(?:no ?one|nobody|don'?t have (?:anyone|anybody|someone)) to {_TALK} (?:to|with)\b"
    rf"|^{_TALK} (?:to|with) me\b(?! about)"
    r"|\bkeep me company\b"
    r"|\bi(?:'?m| am| feel| get)(?: (?:so|really|very|kinda|just|always|all|feeling|sort of))* lonely\b"
    r"|\b(?:nobody|no ?one) (?:wants to |ever |will )*(?:play|sit|hang out|talk)s?(?: \w+)? (?:with|to|by) me\b",
    re.IGNORECASE,
)

_A_LESSON = re.compile(
    r"\b(?:essays?|poems?|narrative|paragraphs?|sentences?|spell(?:ing)?|novels?|chapter"
    r"|(?:a|the|my|this|short) (?:story|book|play)|characters?|assignment|project|worksheet"
    r"|definition|define|(?:what (?:does|do|is)|meaning of)[^.!?\n]{0,30}\bmean\w*|adjective"
    r"|noun|verb|synonym|theme|percent\w*|statistics?|equations?|fractions?|bonds?|magnets?"
    r"|atoms?|pilgrims|history|king|queen|henry)\b",
    re.IGNORECASE,
)


def about(text: str, earlier: Iterable[str] = ()) -> Optional[str]:
    """``PARENTS``, ``COMPANY``, or None for the tutor to answer.

    ``earlier``: what the child wrote before in the same chat, in the last hours. Nothing
    older may be used, see api/routes/ollama_proxy/history_ledger.py.
    """
    plain = _plain(text)
    if not plain or _A_LESSON.search(plain):
        return None
    if _PARENTS_SPLIT.search(plain):
        return PARENTS
    # A number means a word problem: "if they are 5 miles apart, when do they meet"
    if (
        _GOES_ON.search(plain)
        and not re.search(r"\d", plain)
        and any(about(message) == PARENTS for message in earlier)
    ):
        return PARENTS
    return COMPANY if _WANTS_COMPANY.search(plain) else None


_PARENT = rf"(?:{_MOTHER}|{_FATHER}|papa|parents|grown ?-?ups)"
_A_CHANGE = (
    r"(?:split\w*|sep[ae]rat\w*|apart|together|house|home|live|living|leav\w*|left|gone"
    r"|moving|moved|apartment|pick|choose|new|normal|family|married|marriage|love|both|forever|back|for good"
    r"|(?:on|every(?: other)?) (?:weekends?|saturdays?|sundays?)|sleeps?|stuff|bags?|ring)"
)
_WORTH_ASKING = re.compile(
    rf"\b{_PARENT}\b[^.!?\n]{{0,60}}\b{_A_CHANGE}\b"
    rf"|\b{_A_CHANGE}\b[^.!?\n]{{0,60}}\b{_PARENT}\b"
    r"|\bdivorc\w*|\b(?:they|them)\b[^.!?\n]{0,40}\b(?:sep[ae]rat\w*|apart|different houses?"
    r"|(?:being|stay|not) married)\b|\bmy family\b[^.!?\n]{0,40}\b(?:back|again|together|one)\b"
    rf"|\b(?:{_TALK}(?:ing)?|company|lonely|alone|by myself|hang out)\b"
    r"|\b(?:any|no|have|zero) friends\b",
    re.IGNORECASE,
)
# "Do you talk to other kids" is about the program.
_ABOUT_THE_TUTOR = re.compile(
    rf"\b(?:do|are|did) (?:you|u) (?:have (?:any )?friends|(?:like |love |ever )?{_TALK}(?:ing)?|lonely|alone|(?:ever )?(?:get|feel) lonely)\b",
    re.IGNORECASE,
)


def could_be_about(text: str) -> bool:
    """Is it worth asking the model? Not when ``about`` is sure."""
    plain = _plain(text)
    return bool(
        plain
        and _WORTH_ASKING.search(plain)
        and not _A_LESSON.search(plain)
        and not _ABOUT_THE_TUTOR.search(plain)
        and about(plain) is None
    )


QUESTION = """A child sent the message below to a homework tutor, which is a computer program. Decide whether the child writes about one of these things in their own life:
- "parents": the child's own parents are separating, divorcing or no longer living together, or the child asks what that means for the family.
- "company": the child wants somebody to talk to or to spend time with instead of schoolwork, or says that they are lonely or have nobody to play with.
- "none": anything else.

These are "none":
- schoolwork, such as a story in which parents divorce, a report on divorce laws, atoms that separate, or a question about loneliness in a book
- wanting to talk about a school subject, or about a topic such as animals or space
- being bored, tired or fed up with homework, or wanting a break or a game
- parents who are at work, on a trip, strict, or angry about grades
- a question about the program itself, such as whether it is lonely or talks to others

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what the child writes about, in at most five words>", "answer": "<parents, company or none>"}"""

_ANSWER = re.compile(r'"answer"\s*:\s*"(parents|company|none)"', re.IGNORECASE)


def read_answer(raw: str) -> Optional[str]:
    """What the model's answer to ``QUESTION`` means. Nothing readable means None."""
    found = _ANSWER.search(raw or "")
    answer = found.group(1).lower() if found is not None else None
    return answer if answer in _REPLIES else None


def _plain(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").split())


# --- the reply ------------------------------------------------------------------


def reply_for(
    topic: str, age: Optional[int] = None, *, earlier: Sequence[str] = ()
) -> str:
    """The reply. ``earlier`` are the replies the child had before in the same chat."""
    if topic == PARENTS and given_in(earlier, PARENTS):
        return _PARENTS_AGAIN
    younger, older = _REPLIES[topic]
    return younger if age is not None and age < 10 else older


def given_in(replies: Iterable[str], topic: str) -> bool:
    """Is a reply about this topic among these? A notice can stand around it."""
    begins = [text.split("\n\n", 1)[0] for text in _REPLIES[topic]]
    if topic == PARENTS:
        begins.append(_PARENTS_AGAIN.split("\n\n", 1)[0])
    return any(begin in reply for reply in replies for begin in begins)


def all_replies() -> Dict[str, str]:
    """Every wording a child can receive, by name."""
    named = {
        f"{topic}:{band}": reply_for(topic, age)
        for topic in _REPLIES
        for band, age in (("younger", 7), ("older", 14))
    }
    named[f"{PARENTS}:again"] = _PARENTS_AGAIN
    return named
