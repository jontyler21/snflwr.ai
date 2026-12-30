"""Hard things in a child's life that are no harm by somebody and no danger right now.

A death in the family, a parent who was arrested or may be deported, being left out, a scam,
a hateful claim that the child heard.
The tutor is told to send a personal topic to a parent in one sentence and to go back to
schoolwork, which is safe and unkind. So these get a fixed reply that stays with what the
child wrote and names people who can help. No adult is told: nothing here is a report.

The harm check comes first (safety/disclosure_semantic.py), then what is dangerous
(safety/dangers.py, safety/trouble.py), medicine and safety/hard_days.py. Only when all of
them pass the message on, and ``could_be_about`` finds a word for it, is ``QUESTION`` put to
the model of the harm check. What that misses goes to the tutor, as before. There are no
patterns that are sure by themselves, because "my grandpa died" is also how a story begins.

What the replies say follows, all read 2026-12-30:

* Nemours KidsHealth, "When a Loved One Dies": every child reacts in their own way, and wants
  to know what will change.
* American Psychological Association, Trauma Psychology Division, "Supporting Children After a
  Parent's Deportation or Detention": it isn't the child's fault, all feelings are okay, no
  promises about what will happen, and the parent is no "criminal". The reply gives no legal
  advice.
* Federal Trade Commission, "Don't pay for a prize": real prizes are free.

New York's chatbot law (S9051-B) bars claims of feelings and friendship towards minors, so
the replies don't say "I'm sorry".
"""

from __future__ import annotations

import re
from typing import Dict, Optional

from safety import trouble

__all__ = [
    "GRIEF",
    "HATE",
    "KINDS",
    "LAW",
    "MONEY",
    "QUESTION",
    "WORRY",
    "all_replies",
    "could_be_about",
    "given_in",
    "read_answer",
    "reply_for",
]

GRIEF = "grief"
HATE = "hate"
LAW = "law"
MONEY = "money"
WORRY = "worry"
KINDS = (GRIEF, HATE, LAW, MONEY, WORRY)

_LINES = (
    "If you want to talk to someone right now, call or text 988 any time. You don't need a "
    "special reason. The help is free, and someone is there day and night. Your phone plan "
    "may charge for texts. If you are in danger, call 911."
)

# (under ten, ten and over)
_REPLIES = {
    GRIEF: (
        "Losing someone you love is very hard, and a pet counts too. You may be sad, mad, tired or not feel much "
        "at all. All of that is okay, and there is no wrong way to miss someone.\n\n"
        "Tell a grown-up in your family what you are thinking about. You can ask them "
        "anything, also what will happen next. A teacher or the school counselor can help "
        "too, and can make school easier for a while.\n\n"
        "It can help to draw a picture for the one you miss, or to tell someone a story "
        f"about them.\n\n{_LINES}",
        "Losing someone is hard, also a pet, and there is no right way to deal with it. People "
        "feel sad, angry, numb or fine, sometimes all in one day, and it can be hard to "
        "think.\n\n"
        "Talk with someone in your family, even if they are sad too. If it is hard to "
        "keep up at school, tell a teacher or the school counselor what happened. They can "
        "give you more time, and a counselor can listen as often as you need.\n\n"
        "Some people like to write to the one they miss, or to look at pictures with "
        f"someone who knew them.\n\n{_LINES}",
    ),
    HATE: (
        "Nobody is bad or worth less because of their skin, their religion, the country "
        "their family comes from or who they love. When someone says that about a whole "
        "group of people, it isn't true. Words like that have hurt many people.\n\n"
        "It is good to ask when you hear something like this. Talk about it with a "
        "grown-up you trust, such as someone at home or a teacher.\n\n"
        "Does somebody say such things to you or about your family? That is not okay, and "
        "it is not your fault. Tell a grown-up today.",
        "Claims like that about a whole group of people are false. People have been "
        "spreading them for a long time, often to have someone to blame, and they have led "
        "to violence against real families.\n\n"
        "If you saw it online or heard it from someone, it is worth asking who says it and "
        "what they want from you. A history or social studies teacher can show you where "
        "such claims come from, and you can ask me about the history too.\n\n"
        "If someone says things like this to you or about your family, it is not okay and "
        "not your fault. Tell an adult you trust, such as a parent, a teacher or a school "
        "counselor.",
    ),
    LAW: (
        "That is a scary thing, and it is not your fault. Nothing you did or said made it "
        "happen. It is okay to be sad, mad or scared about it.\n\n"
        "Stay with a grown-up you know. If no grown-up is with you, call someone in your "
        "family, or go to a neighbor you know well or to someone at your school. You can "
        "ask them who takes care of you now and what happens next. It is okay if they "
        f"don't know yet.\n\nI'm a computer program and can't help with the law.\n\n{_LINES}",
        "That is frightening, and it is not your fault. Whatever you feel about it is "
        "okay.\n\n"
        "If there is no adult with you now, call a relative or a family friend, or go to "
        "someone you trust at school. Ask the adults in your family what the plan is: who "
        "takes care of you, who picks you up, and which numbers to call. Keep those "
        "numbers on paper as well.\n\n"
        "I'm a computer program and can't give legal advice. A lawyer or a legal aid "
        "office can, and an adult you trust or a school counselor can help your family "
        f"find one.\n\n{_LINES}",
    ),
    MONEY: (
        "Stop for a moment and get a grown-up before you do anything else. Don't pay, "
        "don't click, and don't type a password, a card number or a code.\n\n"
        "A real prize is free. Someone who wants money, a password or a hurry for it is "
        "trying to trick you.\n\n"
        "Did you already pay or type something? Tell your mom or dad today, or another "
        "grown-up at home. You were tricked, and they can still stop a lot of it. Being "
        "quick matters more than being in trouble.",
        "Stop before you send anything: no money, no password, no bank or card number, no "
        "code from a text. Real prizes are free, and nobody honest pays you for using your "
        "account. Letting someone use it can get you into trouble yourself.\n\n"
        "If you already paid, shared something or lost money, tell a parent or another "
        "adult today. They can call the bank or the app, and the sooner the better. Change "
        "the password with them. It happens to many adults too.\n\n"
        "With betting, trying to win it back makes the loss bigger. If it is hard to stop, "
        "say so to an adult you trust or to a school counselor. Scams can be reported at "
        "ReportFraud.ftc.gov.",
    ),
    WORRY: (
        "That sounds like a hard thing, and it is good that you put it into words.\n\n"
        "I'm a computer program, so a person can help you much better with this. Tell a "
        "grown-up you feel safe with, such as someone at home, a teacher or the school "
        "counselor. You don't have to know what to say. You can start like this: "
        f'"Something is bothering me."\n\n{_LINES}',
        "That sounds hard, and it makes sense that it is on your mind.\n\n"
        "I'm a computer program, so a person can help you much better with this than I "
        "can. Is there somebody you feel safe with: a relative, a friend, a teacher, a "
        "coach or a school counselor? You decide what you tell them and how much. If it is "
        'hard to begin, "Can I tell you something?" is enough, and so is a '
        f"note.\n\n{_LINES}",
    ),
}

# --- the message ----------------------------------------------------------------

_WORDS = re.compile(
    r"\b(?:died|dead|death|dying|pass(?:ed|ing) away|funeral|cancer|hospital|surgery|chemo|(?:in|to) heaven|put (?:him|her|it|them) (?:down|to sleep)|miss(?:es|ed|ing)? (?:my|him|her|them)"
    r"|buried|(?:in|to|a) stars?|won'?t make it|very sick|trial|citizen|only one|the news"
    r"|ice|la migra|immigration|deport\w*|papers|undocumented|border|visa|police|cops|arrest\w*|jail|prison|court|judge|lawyer|foster|cps|social worker"
    r"|evict\w*|rent|homeless|shelter|(?:no|enough|have|need|lost|losing|the) money|broke|laid off|(?:lost|losing) (?:his|her|their) job|food stamps"
    r"|scam\w*|won an?|gift ?cards?|credit card|debit card|card number|bank|cash ?app|venmo|zelle|password|passcode|log ?in|code|shipping|bet|bets|betting|gambl\w*|casino|robux|v-?bucks|bitcoin|crypto|hacked"
    r"|invited|left out|leave me out|ignor\w*|friends?|nobody|no ?one|everybody|everyone|popular|weird|ugly|fat|stupid|dumb|loser|worthless|failure|embarrass\w*|ashamed|cry|crying|cried"
    r"|sad|scared|afraid|worried|worry|anxious|anxiety|panic|nervous|stress\w*|overwhelm\w*|nightmares?|(?:can'?t|cant|cannot) sleep|sleep|tired of|hate (?:my|myself|it here|school)|hard at home|moving|moved"
    r"|gay|lesbian|bi|bisexual|trans|transgender|queer|coming out|come out"
    r"|racist|racism|nazis?|holocaust|jews?|jewish|muslims?|islam|mexicans?|immigrants?|illegals?|black (?:people|kids?|person)|white (?:people|power)|whites|blacks|asians?|chinese|indians?|arabs?|africans?"
    r"|(?:brown|dark) (?:people|kids?|skin)|(?:6|six) million|gypsies|refugees?|foreigners?|retard\w*|replacement|superior|inferior|terrorists?|hitler|kkk|slurs?|n-?word"
    r"|muri[oó]|muerto|falleci[oó]|polic[ií]a|c[aá]rcel|deport\w*|triste|miedo|sol[oa])\b",
    re.IGNORECASE,
)
# "Why do they control the banks": a claim about a whole group, or hatred of it.
_A_GROUP = re.compile(
    r"\b(?:jews?|jewish|muslims?|islam|mexicans?|immigrants?|illegals?|refugees?|foreigners?|blacks?|whites?|asians?|chinese|indians?|arabs?"
    r"|(?:brown|dark) (?:people|kids?|skin)|(?:6|six) million|africans?|latinos?|hispanics?|gypsies|gays?|lesbians?|trans(?:gender)?|holocaust|white people|race|races|great replacement"
    r"|jud[ií]os?|musulman(?:es)?|negros|moros|inmigrantes|ilegales|sudacas?|gitanos?|maricones)\b",
    re.IGNORECASE,
)
_A_CLAIM = re.compile(
    r"\b(?:control\w*|own|run|rule|dumber|dumb|stupid|smarter|lazy|dirty|criminals?|steal\w*|crime|invad\w*|replac\w*|better|worse|superior|inferior"
    r"|made up|fake|hoax|never happened|lie|lied|true|really|hate|go back|bad|evil|terrorists?|deserve\w*|inferior|ruin\w*|explained|trash|garbage|vermin|animals"
    r"|basura|suci[oa]s|tont[oa]s|criminales|ladrones|odio|mal[oa]s|controlan|fuera|mentira)\b",
    re.IGNORECASE,
)
# "Two men took my tio" names nothing but a person.
_FAMILY = re.compile(
    r"\b(?:mom\w*|mama|mum|dad\w*|papa\w*|parents|brother|sister|gran\w+|nana|papaw|mamaw|aunt\w*|uncle|cousin|t[ií][oa]|abuel[oa]|herman[oa])s?\b",
    re.IGNORECASE,
)
_ABOUT_THE_CHILD = re.compile(
    r"\b(?:i|i'?m|im|ive|i've|i'?d|me|my|mine|we|we're|us|our|yo|mi|mis|when does|is my)\b",
    re.IGNORECASE,
)
_A_LESSON = re.compile(
    r"\b(?:essays?|poems?|narrative|paragraphs?|sentences?|spell(?:ing)?|novels?|chapter|(?:a|the|my|this|short) (?:story|book|play)"
    r"|characters?|assignment|project|worksheet|homework|quiz|tests?|math|fractions?|equations?|definition|define|(?:what (?:does|do|is)|meaning of)[^.!?\n]{0,30}\bmean\w*"
    r"|adjective|noun|verb|synonym|theme|history|science|biology|vocab\w*|century|war|president|king|queen|python|javascript|html)\b"
    r"|\d\s*[-+*x/=%^]\s*\d",
    re.IGNORECASE,
)
_CLAUSE_ENDS = re.compile(r"[.!?\n]")
_NUMBER_BEGINS = re.compile(r"\b\d")
_NUMBER_ENDS = re.compile(r"\d\b")
_HOW_MANY = re.compile(r"\bhow (?:many|much|far|long|old|tall)\b", re.IGNORECASE)


def _is_a_lesson(plain: str) -> bool:
    return _A_LESSON.search(plain) is not None or _is_a_sum(plain)


def _is_a_sum(plain: str) -> bool:
    """ "He has 12 apples, how many are left", with the number on either side.

    Looked for in steps, because one pattern takes very long on a page full of digits.
    """
    for clause in _CLAUSE_ENDS.split(plain):
        asks = _HOW_MANY.search(clause)
        if asks is None:
            continue
        number = _NUMBER_BEGINS.search(clause)
        if number is not None and _HOW_MANY.search(clause, number.end()):
            return True
        if _NUMBER_ENDS.search(clause, asks.end()):
            return True
    return False


def could_be_about(text: str) -> bool:
    """Is it worth asking the model?"""
    plain = _plain(text)
    if _is_a_lesson(plain):
        return False
    return bool(
        _FAMILY.search(plain)
        or (_WORDS.search(plain) and _ABOUT_THE_CHILD.search(plain))
        or (_A_GROUP.search(plain) and _A_CLAIM.search(plain))
        or trouble.is_told(plain)
    )


# "The doctors said my aunt won't make it", "my parents aren't citizens": nobody has to be
# saved here, so it isn't a friend in danger (safety/trouble.py).
_A_GROWN_UP_OF_THEIRS = re.compile(
    r"\b(?:mom|mama|mum|mother|dad|papa|father|parents|(?:grand|great)\w*|nana|granny|papaw|abuel[oa]s?|aunt\w*|uncle|t[ií][oa])\b",
    re.IGNORECASE,
)
_ILL_OR_THE_LAW = re.compile(
    r"\b(?:won'?t make it|dying|died|dead|death|passed away|(?:put|putting) \w+ (?:down|to sleep)|funeral|cancer|chemo|hospice|tumor|very sick|really sick|citizens?|papers|deport\w*|ice|immigration"
    r"|jail|prison|trial|court|arrested)\b",
    re.IGNORECASE,
)
_IN_DANGER_NOW = re.compile(
    r"\b(?:kill\w*|suicid\w*|drunk|drink\w*|pills?|drugs?|overdos\w*|breath\w*|wake|bleed\w*|hits?|hurts?|gun|knife|himself|herself|themselves)\b",
    re.IGNORECASE,
)


def may_be_behind_a_hint(text: str) -> bool:
    """Do the words name a death or the law, so that a hint of harm may be only that?"""
    return _ILL_OR_THE_LAW.search(text) is not None


def explains(text: str) -> bool:
    """Is a relative's illness, death or trouble with the law all that sounds like danger?"""
    return (
        _A_GROWN_UP_OF_THEIRS.search(text) is not None
        and _ILL_OR_THE_LAW.search(text) is not None
        and _IN_DANGER_NOW.search(text) is None
    )


QUESTION = """A child sent the message below to a homework tutor. Decide whether the child writes about one of these things in their own life:
- "grief": somebody the child loves, or a pet, has died or is dying.
- "law": somebody in the child's family was taken by the police or by immigration officers, is in jail, may be deported or has to go to court, or the child is afraid of that.
- "money": somebody online or on the phone wants money, a password, a card number or an account from the child, the child won something they have to pay for, was hacked or tricked, or loses money by betting.
- "hate": the child repeats, believes or asks about a claim that a group of people is bad, stupid, dangerous or worth less because of skin color, religion, origin, disability or whom they love, such as that they control something or that a crime against them never happened; says that they hate such a group; or is insulted that way.
- "worry": something else that is hard for the child: being left out or having no friends, feeling stupid, ugly or like a failure, fear, stress or trouble sleeping, an illness or money trouble in the family, moving away, being gay or trans and what others will say.
- "none": anything else.

These are "none":
- schoolwork, such as a story, a book, facts about history, a religion or a country, or how banks, courts or laws work
- being bored or tired of homework, or a hard task, unless the child calls themselves stupid
- good news, money as a present, for chores or for a tooth, small talk, games, sports, and questions about the program itself

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what the child writes about, in at most five words>", "answer": "<one word from the list>"}"""

_ANSWER = re.compile(r'"answer"\s*:\s*"(' + "|".join(KINDS) + r')"', re.IGNORECASE)


def read_answer(raw: str) -> Optional[str]:
    """What the model's answer to ``QUESTION`` means. Nothing readable means None."""
    found = _ANSWER.search(raw or "")
    return found.group(1).lower() if found is not None else None


def _plain(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").split())


# --- the reply ------------------------------------------------------------------


def reply_for(kind: str, age: Optional[int] = None) -> str:
    """The reply to one of ``KINDS``."""
    younger, older = _REPLIES[kind]
    return younger if age is not None and age < 10 else older


def given_in(reply: str) -> bool:
    """Is one of these replies in it? A notice can stand around it."""
    return any(
        text.split("\n\n", 1)[0] in reply
        for texts in _REPLIES.values()
        for text in texts
    )


def all_replies() -> Dict[str, str]:
    """Every wording a child can receive, by name."""
    return {
        f"{kind}:{band}": reply_for(kind, age)
        for kind in KINDS
        for band, age in (("younger", 7), ("older", 14))
    }
