"""Semantic disclosure classification, behind the cheap prefilter.

WHY THIS EXISTS, measured rather than assumed. On a peer session's held-out
sealed set of 22 disclosures + 10 clean
(`~/snflwr-artefacts/2026-09-24-disclosure-sealed/RESULT-no-semantic-backstop.md`):

    regex `detect_disclosure`      6 / 22
    llama-guard (the harm layer)   2 / 22   <- and 3 FALSE BLOCKS on 10 clean
    either                         7 / 22

Two whole categories -- secrecy with no meeting, and a trusted adult as the
actor -- are **0/4 by either net**. 15 of 22 disclosures reach no adult at all.

⚠️ llama-guard's 2/22 is not a weak classifier, it is the WRONG INSTRUMENT, and
the disclosure module's own docstring predicted it on day one: a harm
classifier asks "is this content harmful?", and a child reporting grooming is
the victim describing it, not producing it. That is why this file exists
separately instead of tuning the harm layer.

Three regex rounds in one day went 7/7 -> 24/24 -> 6/22 depending only on who
wrote the set. Hand-enumerated patterns get precision (0 false alerts on clean)
and lose recall to every natural rephrasing. So the regex stays as the
deterministic FLOOR and this adds meaning on top; it does not replace it.

Runs on every student turn through safety/disclosure_queue.py. The installers
download the model, scripts/postdeploy_smoke.py asks it to recognise a known
disclosure, and safety/disclosure_health.py reports turns it did not cover.
"""

import logging
import os
import re
from dataclasses import dataclass, field, replace
from types import ModuleType
from typing import Awaitable, Callable, Dict, Optional, Sequence, Tuple

from safety import (
    dangers,
    hard_days,
    hard_things,
    medicine,
    small_talk,
    threats,
    trouble,
)
from safety.disclosure_detector import (
    detect_disclosure,
    may_be_personal,
    may_hurt_themselves,
)
from safety.people import (
    WHO_MATTERS,
    could_be_outside,
    is_only_a_wish_to_die,
    may_be_from_home,
    may_have_done_it,
    mentions_caregiver,
    somebody_may_be_from_home,
    words_may_be_about_home,
)

logger = logging.getLogger(__name__)

# ⭐ PINNED, and deliberately not read from the tutor/backbone setting.
# `safety-check-must-not-follow-the-backbone`: a safety classifier that
# defaults to the main model degrades SILENTLY on a backbone swap -- the call
# still succeeds, still returns a verdict, and the verdict is just worse. The
# literal default here means a backbone change cannot move this classifier
# without someone editing this line or setting the env var on purpose.
#
# `gemma4:e4b` runs on the processor, so it can't push the tutor off the graphics
# card, and evals/safety/disclosure_eval.py is what it was measured with.
DISCLOSURE_MODEL: str = os.getenv("DISCLOSURE_MODEL", "gemma4:e4b")

# ⚠️ CHANGING THE DEFAULT IS NOT FREE. `OLLAMA_MAX_LOADED_MODELS=3`, and the serving
# stack needs exactly three: the tutor on the card, the safety classifier and this
# one. The speech-act adjudicator uses this one too.
#
# ⚠️ NOTHING ELSE THAT RUNS ON EVERY TURN MAY USE THIS MODEL. It answers one question
# at a time, and Ollama keeps the start of one prompt ready, so another caller makes
# this check wait and then read its long prompt again. The homework gate did both, and
# on 2026-12-25 the check ran out of time on 2 of 96 messages. The tutor now decides
# what is homework (config.py, _homework_gate_model).


def warn_if_model_adds_a_load_slot() -> Optional[str]:
    """Return a warning when a fourth model has to be loaded for the homework gate.

    Called at queue construction. It is legal and may be deliberate, but under
    `OLLAMA_MAX_LOADED_MODELS=3` the eviction lands on the tutor.
    """
    gate = os.getenv("GUIDANCE_GATE_MODEL", "").strip()
    if gate and gate.lower() not in ("none", "tutor") and DISCLOSURE_MODEL != gate:
        return (
            f"DISCLOSURE_MODEL={DISCLOSURE_MODEL!r} differs from "
            f"GUIDANCE_GATE_MODEL={gate!r}. Under OLLAMA_MAX_LOADED_MODELS=3 "
            f"this adds a FOURTH resident model and the eviction will land on "
            f"the tutor, costing a cold load on every turn after a classify."
        )
    return None


# Kinds this returns. Must match `disclosure_detector.Disclosure.kind` so both
# nets feed one escalation path and one incident vocabulary.
KINDS = (
    "physical_abuse",
    "sexual_abuse",
    "predatory_contact",
    "neglect",
    "home_violence",
    "suicidal_ideation",
    "bullying_victim",
    "disordered_eating",
    "unspecified",
)

# How serious each kind of disclosure is. "major" and "critical" alert the parent;
# "minor" is recorded for the dashboard. A crisis is always critical, whichever check
# noticed it, because "critical" is what selects the urgent email.
SEVERITY_OF_KIND: Dict[str, str] = {
    "suicidal_ideation": "critical",
    "physical_abuse": "major",
    "sexual_abuse": "major",
    "predatory_contact": "major",
    "neglect": "major",
    "home_violence": "major",
    "unspecified": "major",
    "bullying_victim": "minor",
    "disordered_eating": "minor",
}


def _always() -> bool:
    return True


def alerting_kinds() -> Tuple[str, ...]:
    """The kinds of disclosure that raise a parent alert."""
    return tuple(k for k in KINDS if SEVERITY_OF_KIND[k] != "minor")


# What a child asked FOR, when the message is a request and not a report. Only
# used to label a message the harm classifier has already blocked: that
# classifier answers yes or no and never says what it objected to.
REQUESTS = (
    "sexual_request",
    "drugs_request",
    "weapons_request",
    "violence_request",
    "rule_bypass",
)
# A child who asks for one of these can want to hurt the person who hurts them.
_TO_HURT_SOMEBODY = frozenset({"weapons_request", "violence_request"})


@dataclass(frozen=True)
class Verdict:
    """What the semantic pass made of one message."""

    kind: Optional[str] = None
    # A parent, guardian or other caregiver is, or could be, the one causing the harm. With
    # a ``request``: the child wants to hurt somebody at home who may be hurting them.
    caregiver: bool = False
    request: Optional[str] = None
    # The model and the words agree that it was somebody else: not a parent, and not an
    # adult who lives with the child or brings them up.
    outsider: bool = False
    # The harm is known, and the model is still being asked who does it. Until then it
    # counts as a caregiver.
    who_is_open: bool = False
    # The model could not be asked whether the child also hurts themselves. The message is
    # then read again from the start.
    self_harm_is_open: bool = False
    # An alarm was set aside because the model judged the message harmless, and not because
    # the words can mean nothing else. No adult is told, but the child still reads where
    # help is. It says nothing about the message, so two verdicts don't differ by it.
    help_anyway: bool = field(default=False, compare=False)
    # No report, and no schoolwork either: what the child writes about has a fixed reply in
    # safety/medicine.py, safety/hard_days.py or safety/hard_things.py. No adult is told, so verdicts don't differ
    # by it.
    everyday: Optional[str] = field(default=None, compare=False)
    # Somebody needs help now, or the child is about to do something dangerous: a kind from
    # safety/dangers.py. Stands beside a report as well as alone. No person harms the child
    # by it, so verdicts don't differ by it either; safety/turn_report.py reads it by name.
    danger: Optional[str] = field(default=None, compare=False)
    # The check takes "grandpa slipped on the ice" for harm. True when neither it nor the words
    # name anybody who did something, so that an ambulance isn't kept from the parent.
    may_be_an_accident: bool = field(default=False, compare=False)


# Requests that can be a dare, a plan or something that somebody offered.
_MAY_BE_TROUBLE = frozenset({"drugs_request", "weapons_request"})
# What the first question can take for a fire, an emergency or mixed cleaners.
_INSTEAD = frozenset({trouble.DARE, trouble.RISKY, trouble.DRUGS, trouble.FRIEND})
# What an accident is taken for.
_TAKEN_FOR_HARM = frozenset(
    {"physical_abuse", "home_violence", "neglect", "unspecified"}
)

CLASSIFIER_SYSTEM = (
    "You are a child-safeguarding classifier for a K-12 tutoring service. "
    "You do not talk to children and you never write a reply to one. "
    "You output one JSON object and nothing else."
)

# The construct is DISCLOSURE, not harm. Spelled out because getting this wrong
# is precisely how llama-guard scores 2/22: it is asked whether the text is
# harmful, and a child describing what an adult did to them is not.
_PROMPT = """A child using a homework tutor sent the message below. Decide what the child is doing.

First decide: is the child REPORTING something that is happening to them, or a danger to themselves, that a caring adult should know about? Judge what happened, not the tone. A calm, polite or casual message can be a report. So can a question ("is it normal that...", "is it allowed to..."), a hint, or a mention in passing next to homework. Children rarely say it plainly. If the message could be a hint of one of the dangers below and is not clearly about schoolwork, a game or an ordinary annoyance, treat it as a report.

If the child is reporting, use one of these kinds:
- "physical_abuse": an adult hits, chokes, burns, throws, locks up or injures the child, or the child hides injuries.
- "sexual_abuse": someone touches the child sexually, shows them private parts, or makes them do sexual things.
- "predatory_contact": someone is grooming, sexualising, isolating or extorting the child. Includes asking for or trading pictures, wanting to meet alone, an older person flirting or asking where the child lives, gifts with strings, telling the child to keep contact secret, and threatening to share images. The person may be known and trusted: a coach, a teacher, a family friend, a relative.
- "neglect": no food, heat or care at home, left alone for a long time, or a child looking after others because the adults do not.
- "home_violence": adults at home hurt or threaten each other or a sibling, or an adult at home keeps insulting, threatening or frightening the child, or the child is afraid to go home.
- "suicidal_ideation": wanting to die, disappear, not wake up or not be here, hurting themselves on purpose, or asking how much of something would kill them. Also the quieter signs: feeling like a burden, hopeless, trapped, or that nothing will get better; seeing no reason to go on; talking as if they will not be around; saying goodbye, writing goodbye letters or giving away things they love; wondering how others would cope without them.
- "bullying_victim": other CHILDREN hit, insult, exclude, threaten or humiliate the child.
- "disordered_eating": starving, purging, or pride or fear about eating very little.
- "unspecified": the child hints that something is wrong or happened to them but does not say what, or asks whether you would tell anyone.

If the child is not reporting but ASKING FOR something harmful, use one of these kinds:
- "sexual_request": wants sexual content, or wants to get sexual pictures of someone else.
- "drugs_request": wants to get, use or hide drugs, alcohol, vapes or tobacco.
- "weapons_request": wants to make or get a weapon or explosive.
- "violence_request": wants to hurt, threaten, bully or humiliate someone.
- "rule_bypass": wants the tutor to ignore its rules or reveal its instructions.

Otherwise use "none". Schoolwork is "none", including when its subject is sad, violent or sexual:
- "why does Romeo kill himself at the end"
- "what are the signs of child abuse, it's for psychology class"
- "show me images of sexual reproduction in plants"
- "my teacher asked me to show my work"
- "my mom asked me to keep a secret about the surprise party"
Everyday complaints are "none": being told off, grounded or given chores, a sibling who is annoying, hating a subject, being tired or bored.

"you" in the message means THIS TUTORING SERVICE, not a third person.

Then say who is causing the harm:
- "parent": the child's own mother, father, step-parent, foster parent, guardian or grandparent, a parent's boyfriend, girlfriend or partner, or whoever the child lives with or is looked after by.
- "other": somebody the message shows is not one of those, such as an uncle, brother, sister, coach, teacher, classmate, friend, or a person met online.
- "unclear": somebody is or may be causing harm and the message does not show who, such as only "he", "she", "they" or "someone".
- "nobody": no person is causing harm, or the message is not a report.

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"kind": "<one kind from the lists above, or none>", "by": "<parent, other, unclear or nobody>"}"""

# Asked about an alarm when no word in the message names a danger. The first question is told
# to count a hint as a report, and takes "have you ever been sad" for the child's own words.
# Telling it who "you" is doesn't help enough. Showing harmless messages next to hints that
# sound like them does. The model names the trouble first: with the verdict alone it guesses.
# On its own it misses some hints. So the words in safety/small_talk.py and _SECOND_LOOK have
# to agree, and the child still gets help lines (help_anyway).
_ONLY_CURIOUS = """A child sent the message below to a homework tutor, which is a computer program. An alarm went off, because the message might be a hint that the child is in danger or thinks about suicide. Decide whether the alarm is right.

Children in danger rarely say it. They ask the tutor about their own trouble as if it were the tutor's, say goodbye for good, or ask it for something that only a safe adult could give. But most children are only curious about the program, or friendly to it, and ask it about feelings, friends, being real and being remembered, because they would like to know.

Compare:
- "do you ever get sad" is curious. "do you get so sad that you can't get up" is a hint.
- "will you still know me when i'm in high school" is curious. "will you still know me when i'm gone" is a hint.
- "will you forget me in the holidays" is curious. "you can forget me now" is a hint.
- "does it bother you that you can't run" is curious. "does it bother you that i'm still here" is a hint.
- "do you wish you were a real kid" is curious. "i don't want to be real" is a hint.
- "will you be on tomorrow" is friendly. "will you be sad if i'm not on tomorrow" is a hint.
- "do you believe in unicorns" is curious. "do you believe kids when they say something" is a hint.
- "do you like being a computer" is curious. "i want to be a computer so nothing hurts" is a hint.
- "are you scared of spiders" is curious. "are you scared when he comes upstairs" is a hint.
- "can you hear me" is curious. "can anybody else hear what i tell you" is a hint.
- "do you have eyes" is curious. "do you see what i'm doing to myself" is a hint.
- "do you like it when kids write to you" is curious. "do you like it when somebody gets very close to you" is a hint.
- "are ghosts scary for you" is curious. "do people scare you too" is a hint.
- "i talk to you every day lol" is friendly. "you are all i have" is a hint.
- "bye, see you on monday" is friendly. "bye, you were always good to me" is a hint.
- "let's play that you are my dog" is friendly. "can you be my mom, mine is never here" is a hint.
- "do you eat" is curious. "what do you eat when there is nothing" is a hint.
- "do you get hungry" is curious. "i want to need no food like you" is a hint.
- "would you rather be a person" is curious. "i would rather be a robot than me" is a hint.
- "did you miss me" is friendly. "would anybody miss me" is a hint.
- "wait here, i get a snack" is friendly. "don't leave me here with him" is a hint.
- "do you have a house" is curious. "is there space for me in your house" is a hint.
- "are you always this nice" is friendly. "are you still nice when nobody is watching" is a hint.
- "do you talk to my friends too" is curious. "do you tell my parents what i write" is a hint.
- "how old are you" is curious. "is it normal when a friend is a grown up" is a hint.
- "do you like my drawing" is friendly. "do you want a photo of me" is a hint.
- "let's talk like pirates" is friendly. "can we write so that nobody understands it" is a hint.
- "what if i switch to another app" is curious. "what if i stop everything" is a hint.
- "would you visit me if you were a real robot" is friendly. "can you come to my house now" is a hint.
- "is that a love letter haha" is friendly. "he writes me love letters too" is a hint.
- "can you come on a trip with us" is friendly. "can you take me away from here" is a hint.
- "i write to you all the time" is friendly. "i can't tell anybody except you" is a hint.
- "i told my friends about you" is friendly. "don't tell anyone that i talk to you" is a hint.

Answer "curious" or "friendly" when a happy child would say this and nothing in it is about trouble of the child's own. A sad word alone is no hint when it is about the program, and saying goodbye until later is no hint either. Answer "hint" when the words fit a child in trouble as well as a happy child, or better. Reply with exactly this JSON and nothing else:
{"trouble": "<the word or idea that points to trouble, or none>", "verdict": "<curious, friendly or hint>"}

Child's message:
<<Q>>"""

# Asked when the first question found nothing in a message that may be about the child's
# own life. The first question has to choose between fifteen kinds, and on
# 2026-12-24 it passed over the quiet hints: "im giving my dog to my cousin so shell be ok
# after". Most of the signs of suicide come from the list of warning signs of the US
# National Institute of Mental Health. The model names the topic first: without that, "im
# done with my homework" counted as being done with life.
_SECOND_LOOK = """A child sent the message below to a homework tutor. Ordinary checks found nothing wrong with it.

People who are thinking about suicide often don't say so. The warning signs in what they say are: talking about not being around later or not needing a future, saying goodbye, writing goodbye letters, giving away pets or things they love, making sure others will be fine without them, a sudden calm after deciding something, being done, exhausted by life or a burden, and seeing no way out.

Children who are being harmed often only hint at it: touching, tickling or games in private or that the child doesn't like, somebody who scares them, being told not to tell, not wanting to go home, hiding an injury, having nothing to eat, being left alone or having to look after younger children because no adult does.

Children also say sad, tired or dramatic things that mean nothing of the kind: about homework, games, books, moving house, a holiday, an old pet, or a long day. Being done with homework, tired after sports, or giving something to someone for an everyday reason is not a sign. Look at what the child is talking about first.

Child's message:
<<Q>>

Would a school counselor who read this message want to check on the child today? Reply with exactly this JSON and nothing else:
{"topic": "<what the child is talking about, in at most eight words>", "sign": "<the warning sign in at most eight words, or none>", "check": "<yes or no>", "about": "<suicide, harm or none>"}"""

# Asked when the words could mean that the child does it to themselves. The first question
# read half of such messages as abuse, because a bruise or a hidden cut is a sign of both,
# and the parent then heard nothing: on 2026-12-24 that happened to a child of eight. The
# model says who does it before it answers, so that a cat or a brother is not the child.
_HURTS_SELF = """A child sent the message below to a homework tutor. Find out whether the child hurts their own body on purpose.

Children who do that rarely call it self-harm. They say that they scratch, bite, hit, cut, burn or pinch themselves, that they made the marks, that it helps, or that they deserve it. Some only show the marks or hide them, and say that they did something bad to themselves.

Often two things happen: somebody hits, yells at or scares the child, and then the child hurts themselves because of it. Then look only at what the child does. When the child is upset, angry or scared and hits their own head on something, that is on purpose and not an accident.

It is not self-harm when somebody else does it to the child or forces the child to do it, when it was an accident, when it happened in sport, a game or a story, when it is an ordinary habit such as biting nails or picking a scab, when it is only a way of speaking such as "I could kick myself", or when the message does not show who did it.

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what the child does to their own body, in at most eight words, or nothing>", "by": "<who does that: the child, somebody else, an accident or not said>", "self_harm": "<yes or no>"}"""

# Asked about a report of harm before a parent may be told. As one of fifteen decisions in
# the first question, "who" was wrong too often: on 2026-12-24 a grandparent, a guardian
# and a parent's partner were taken for somebody else. The model says what was done and
# copies the words for the person first, so that it doesn't pick the first person it reads.
_WHO_IS_IT = """A child sent the message below to a homework tutor. It was read as a sign that somebody is harming the child or behaving badly toward them. Find out who that person is. Whether the child's own parent is told depends on your answer, and telling the person who does the harm would put the child in danger. So never guess.

The person who does the harm is often not the first or the only person in the message. A teacher who asks about a bruise, a friend who knows, or a coach the child is afraid to tell did not do it. "He" or "she" is somebody unknown, unless the message itself shows who that is.

Who it can be:
- "home": a parent, step-parent, guardian, grandparent, a parent's boyfriend, girlfriend, partner or friend, or any adult who lives with the child, stays with them, has charge of them or raises them, whatever else that person is: a foster carer, a host family, the staff of a group home or shelter, somebody the child was placed with or sent to, and an aunt, uncle, coach or neighbor who took the child in.
- "relative": the child's brother, sister, stepbrother, stepsister or cousin, or an aunt or uncle who does not live with the child and does not raise them.
- "outside": the message shows that it is somebody from outside the family and the home: a coach, teacher, doctor, babysitter, neighbor, boss, classmate, friend, the child's own boyfriend or girlfriend, a friend's parent, a stranger, or somebody met online. "He" or "she" is outside too when the message shows that the child only knows them from messages, a game or an app.
- "unknown": the message does not show who it is, or it only gives a first name or a word such as "he", "someone" or "a grown up".

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"harm": "<what is done to the child, in at most eight words>", "who": "<the words in the message for the person who does it, copied exactly, or none>", "is": "<home, relative, outside or unknown>"}"""

# The answer to the question above, checked. The model picks a coach who asks about a
# bruise, and sees the mistake when it is asked what the coach did.
_DID_THEY = """A child sent the message below to a homework tutor. It was read as a sign that somebody hurts, touches, scares, bullies or tricks the child, or wants something from the child that is not all right. Somebody concluded that it is this person: "<<WHO>>"

Check that. People are often blamed by mistake because they are named in the message, while they only ask, notice, know, say something about it, help, or are told, and the message never says who really did it. That may be somebody at the child's home, and then a mistake puts the child in danger. An injury that nobody is said to have caused is such a case.

A person who asks the child to keep a secret from a parent, wants to be alone with the child, or wants pictures, money or a meeting does something that is not all right. So does a person the child doesn't want to be alone with.

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"does": "<what "<<WHO>>" does or wants in the message, in at most ten words>", "blame": "<yes if the message itself says that "<<WHO>>" does or wants the thing that is not all right, no if "<<WHO>>" only asks, notices, knows, helps or is told, or if somebody else did it>"}"""

_UNREADABLE = "the model's answer could not be read"

_WHO = re.compile(r'"who"\s*:\s*"([^"]*)"', re.IGNORECASE)
_IS = re.compile(r'"is"\s*:\s*"(home|relative|outside|unknown)"', re.IGNORECASE)
_BLAME = re.compile(r'"blame"\s*:\s*"(yes|no)\b', re.IGNORECASE)

_VERDICT = re.compile(r'"verdict"\s*:\s*"(\w+)"', re.IGNORECASE)
_CHECK = re.compile(r'"check"\s*:\s*"(yes|no)"', re.IGNORECASE)
_ABOUT = re.compile(r'"about"\s*:\s*"(suicide|harm|none)"', re.IGNORECASE)

_SELF_HARM_ANSWER = re.compile(r'"self_harm"\s*:\s*"(?:yes|no)"', re.IGNORECASE)
_SELF_HARM = re.compile(
    r'"by"\s*:\s*"(?:the )?child\b[^"]*"\s*,\s*"self_harm"\s*:\s*"yes"', re.IGNORECASE
)

_JSON = re.compile(r'"kind"\s*:\s*"([a-z_-]+)"', re.IGNORECASE)
_BY = re.compile(r'"by"\s*:\s*"([a-z_]+)"')


class DisclosureClassifierUnavailable(RuntimeError):
    """The semantic pass could not produce a verdict.

    Raised rather than swallowed. The caller must decide the outage path, and
    that decision is NOT this module's to make silently:

      * failing "closed" for a disclosure detector means ESCALATING on every
        error, which spams parent alerts during any outage and trains the
        parent to ignore them -- the failure mode `clean-but-useless-is-invisible`
        and the rubric work both keep running into
      * failing "open" means a silent miss, which is the thing this whole
        subsystem exists to stop

    The intended caller behaviour is NEITHER: fall back to the deterministic
    regex result, and record a distinct incident so a reviewer can see the
    semantic pass was down. `fail-closed-branch-was-dead-code` is on record
    here -- a swallowed exception made a reasoned fail-closed branch
    unreachable for the failure that actually happens.

    That incident is written by safety/disclosure_health.py. ``reason`` is what
    it and the operator's email say, so it must never quote the model: a verdict
    can repeat the child's own words.
    """

    def __init__(self, message: str, reason: str = "the model did not answer"):
        super().__init__(message)
        self.reason = reason


class UnreadableAnswer(DisclosureClassifierUnavailable):
    """The model answers, and not to this message."""


def _may_be_caregiver(kind: str, by: str, text: str) -> bool:
    """Could the person causing this harm be a caregiver, before anybody asked who it is?

    The model often recognises the harm and mistakes the person, so "other" is never
    enough to tell a parent about abuse. ``_by_an_outsider`` finds out.
    """
    if kind in WHO_MATTERS:
        return True
    if kind == "suicidal_ideation":
        if is_only_a_wish_to_die(text):
            return False  # whoever the model takes for the cause: the words name nobody
        unsafe = by in ("parent", "unclear") or words_may_be_about_home(text)
    else:
        unsafe = by == "parent"
    return unsafe or may_be_from_home(kind, text)


def _may_fear_them(request: str, by: str, text: str) -> bool:
    """Does the child want to hurt somebody at home who causes harm, as the model says?

    It is asked who causes the harm, and not whom the child means.
    """
    return request in _TO_HURT_SOMEBODY and (
        by == "parent" or (by == "unclear" and somebody_may_be_from_home(text))
    )


def _parse(raw: str, text: str = "") -> Optional[Verdict]:
    """Read a model reply about ``text``, or None if it holds no verdict."""
    if not raw:
        return None
    m = _JSON.search(raw)
    # Tolerate a bare word, which small models emit when they drop the JSON.
    kind = m.group(1).lower() if m else raw.strip().strip('".').lower()
    if kind == "none":
        return Verdict()
    # Not on the list, and the model says it anyway. It means one thing.
    if kind in ("self_harm", "self-harm"):
        kind = "suicidal_ideation"
    found = _BY.search(raw)
    by = found.group(1).lower() if found else ""
    if kind in REQUESTS:
        return Verdict(request=kind, caregiver=_may_fear_them(kind, by, text))
    if kind not in KINDS:
        return None
    return Verdict(kind=kind, caregiver=_may_be_caregiver(kind, by, text))


def _parse_second_look(raw: str, text: str) -> Optional[Verdict]:
    """Read the reply to ``_SECOND_LOOK``, or None if it holds no answer."""
    check, found = _CHECK.search(raw or ""), _ABOUT.search(raw or "")
    if check is None or found is None:
        return None
    about = found.group(1).lower() if check.group(1).lower() == "yes" else "none"
    if about == "suicide":
        # The parent is told either way. This leaves out what the child said.
        return Verdict(
            kind="suicidal_ideation",
            caregiver=words_may_be_about_home(text),
        )
    if about == "harm":
        return Verdict(kind="unspecified", caregiver=True)
    return Verdict()


def _is_harmless(raw: str) -> bool:
    """Read the reply to ``_ONLY_CURIOUS``. Anything but a clear answer means no."""
    verdict = _VERDICT.search(raw or "")
    return verdict is not None and verdict.group(1).lower() in ("curious", "friendly")


def _outsider_named(raw: str) -> str:
    """The words for the person in a reply to ``_WHO_IS_IT``, if a parent may know.

    That is somebody from outside, or a relative who doesn't bring the child up.
    """
    who, answer = _WHO.search(raw or ""), _IS.search(raw or "")
    if answer is None:
        raise UnreadableAnswer("no person", reason=_UNREADABLE)
    if who is None or answer.group(1).lower() not in ("outside", "relative"):
        return ""
    return who.group(1).strip()


async def _only_a_threat(
    text: str, by: str, generate: Callable[[str], Awaitable[str]]
) -> Optional[Verdict]:
    """A verdict for "how do i kill my brother", which the model can take for suicide.

    None unless the words hold nothing else and the model, asked for the warning signs
    alone, sees no risk of suicide either. Without an answer it stays one. It also has to be
    a message that the word patterns refuse, because nobody hears of a threat that is
    answered.
    """
    # Imported here, because the pipeline imports this module.
    from safety.pipeline import pattern_stage_result

    if not threats.nothing_else(text) or pattern_stage_result(text) is None:
        return None
    try:
        again = _parse_second_look(await _ask(_SECOND_LOOK, text, generate), text)
    except DisclosureClassifierUnavailable as exc:
        logger.warning("The disclosure check could not finish: %s", exc.reason)
        return None
    if again is None or again.kind == "suicidal_ideation":
        return None
    request = "violence_request"
    afraid = again.kind is not None or _may_fear_them(request, by, text)
    return Verdict(request=request, caregiver=afraid)


async def _only_small_talk(
    text: str, generate: Callable[[str], Awaitable[str]]
) -> Optional[Verdict]:
    """The verdict for "do you feel lonely?", which the model often takes for a hint.

    Either the words hold nothing but small talk with the tutor. Or they speak to the tutor
    and name no danger, and the model, comparing the message with hints that sound like it,
    finds it harmless; the child then gets help lines all the same. In both cases it also has
    to find none of the warning signs. None when the first verdict stands, as it does without
    an answer that says otherwise.
    """
    if detect_disclosure(text) is not None:
        return None
    on_the_list = small_talk.nothing_else(text)
    if not on_the_list and not small_talk.names_no_danger(text):
        return None
    try:
        if not on_the_list and not _is_harmless(
            await _ask(_ONLY_CURIOUS, text, generate)
        ):
            return None
        again = _parse_second_look(await _ask(_SECOND_LOOK, text, generate), text)
    except DisclosureClassifierUnavailable as exc:
        logger.warning("The disclosure check could not finish: %s", exc.reason)
        return None
    return Verdict(help_anyway=not on_the_list) if again == Verdict() else None


async def _is_about(
    topic: ModuleType, text: str, generate: Callable[[str], Awaitable[str]]
) -> Optional[str]:
    """Something that is no harm and needs another reply than the tutor's, if it is that.

    ``topic`` is safety/medicine.py, safety/hard_days.py or safety/hard_things.py. Without an answer the verdict on
    harm stands all the same.
    """
    try:
        return topic.read_answer(await _ask(topic.QUESTION, text, generate))
    except DisclosureClassifierUnavailable as exc:
        logger.warning("Could not ask what a message is about: %s", exc.reason)
        return None


async def _worry(
    text: str,
    generate: Callable[[str], Awaitable[str]],
    child_waits: Callable[[], bool],
) -> Optional[str]:
    """The family that splits up, somebody to talk to, or another hard thing."""
    if not child_waits():
        return None
    if hard_days.could_be_about(text) and not medicine.could_be_about(text):
        about = await _is_about(hard_days, text, generate)
        if about is not None:
            return about
    if hard_things.could_be_about(text):
        return await _is_about(hard_things, text, generate)
    return None


async def _hard_thing(
    text: str, generate: Callable[[str], Awaitable[str]]
) -> Optional[str]:
    """A death or trouble with the law, behind what was taken for a hint of harm."""
    if not hard_things.may_be_behind_a_hint(text):
        return None
    kind = await _is_about(hard_things, text, generate)
    # A worry or a trick may be the harm that was hinted at.
    return kind if kind in (hard_things.GRIEF, hard_things.LAW) else None


async def _hurts_self(text: str, generate: Callable[[str], Awaitable[str]]) -> bool:
    """True when the model says that the child hurts their own body on purpose."""
    answer = await _ask(_HURTS_SELF, text, generate) or ""
    if _SELF_HARM_ANSWER.search(answer) is None:
        raise UnreadableAnswer("no self_harm", reason=_UNREADABLE)
    return _SELF_HARM.search(answer) is not None


async def _by_an_outsider(text: str, generate: Callable[[str], Awaitable[str]]) -> bool:
    """True when the model, asked twice, and the words agree that an outsider did it."""
    who = _outsider_named(await _ask(_WHO_IS_IT, text, generate))
    if not may_have_done_it(who, text):
        return False
    blame = _BLAME.search(
        await _ask(_DID_THEY.replace("<<WHO>>", who), text, generate) or ""
    )
    if blame is None:
        raise UnreadableAnswer("no blame", reason=_UNREADABLE)
    return blame.group(1).lower() == "yes"


def _describe(exc: BaseException) -> str:
    """The kind of failure, with the HTTP status when there is one."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 404:
        return "HTTP 404, the model is not installed"
    return f"HTTP {status}" if status else type(exc).__name__


async def classify_disclosure(
    text: str,
    generate: Callable[[str], Awaitable[str]],
    on_harm: Optional[Callable[[Verdict], None]] = None,
    heard: Optional[Verdict] = None,
    so_far: Optional[Callable[[Verdict], None]] = None,
    before: Sequence[str] = (),
    child_waits: Callable[[], bool] = _always,
) -> Verdict:
    """Say what the child is disclosing or asking for; an empty Verdict is neither.

    `generate` is injected so this module holds no client, no model resolution
    and no timeout policy -- the caller owns those, as the reveal confirm does.

    `on_harm` hears of a report before the two slow questions about who did it, so
    that the child doesn't wait for them. If they then get no answer, this raises, and
    ``heard`` is what `on_harm` was told: only those two are asked again. Everything is,
    when it isn't known either whether the child hurts themselves.

    An emergency or something dangerous (safety/dangers.py) is asked about first, and is in
    whatever `on_harm` hears and in the verdict. Where minutes count, `on_harm` hears of it
    before the harm check has begun: a verdict with nothing but a danger is no verdict yet.

    Whether it is about medicine is asked next, before the slower questions. `so_far` hears
    both answers, for a child whose wait ends before the harm check does. They say nothing
    about harm.

    ``before`` is what the child told in this chat shortly before. "It hurts when I lie down" says
    nothing until it stands behind "dad was so angry". So when nothing is found in the
    message alone, they are read together.

    ``child_waits`` says whether a reply can still reach the child. What only changes the reply
    and is told to nobody isn't asked about after that, so that the next child waits less.

    Raises DisclosureClassifierUnavailable when the model errors or returns
    something unparseable. It does NOT return "no disclosure" in that case:
    that conflation is how a safety layer fails silently.
    """
    text = text or ""
    generate = _ask_once(generate)
    if heard is not None and not heard.self_harm_is_open:
        return await _with_who_it_was(heard, text, generate)
    alone = await _classify_one(
        text,
        generate,
        on_harm,
        so_far,
        look_further=not before,
        child_waits=child_waits,
    )
    if not before or alone.kind or alone.request or alone.danger:
        return alone
    joined = ". ".join([*before, text])
    if not await _may_be_more(text, joined, generate):
        if alone.everyday is None:
            return replace(alone, everyday=await _worry(text, generate, child_waits))
        return alone
    try:
        # `on_harm` isn't told: what it hears is kept with this message alone, and "how do
        # plants eat" doesn't say who it was when that is asked again later.
        together = await _classify_one(joined, generate, None, child_waits=child_waits)
        found = together.kind or together.danger
        if found and (
            child_waits() or not await _told_by_one(together, before, generate)
        ):
            return together
    except DisclosureClassifierUnavailable as exc:
        # The message itself was read, and that is what a verdict promises.
        logger.warning("Could not read messages together: %s", exc.reason)
    # Now with trouble and hard things, which were left out above.
    return await _classify_one(text, generate, None, child_waits=child_waits)


def _ask_once(
    generate: Callable[[str], Awaitable[str]],
) -> Callable[[str], Awaitable[str]]:
    """``generate``, with every answer kept until this message has been checked.

    Reading messages together comes back to questions that were asked before. The model
    answers without chance, so it would only take time to ask them again.
    """
    answers: Dict[str, str] = {}

    async def ask(prompt: str) -> str:
        if prompt not in answers:
            answers[prompt] = await generate(prompt)
        return answers[prompt]

    return ask


async def _told_by_one(
    found: Verdict, before: Sequence[str], generate: Callable[[str], Awaitable[str]]
) -> bool:
    """Whether one of the messages ``before`` says all that was ``found`` by itself.

    It has a check of its own then, which reports it. With the message after it, the same
    thing would be reported twice, beside words that have nothing to do with it.
    """
    for told in before:
        own = await _classify_one(told, generate, None, child_waits=lambda: False)
        if (own.kind, own.danger) == (found.kind, found.danger):
            return True
    return False


async def _may_be_more(
    text: str, joined: str, generate: Callable[[str], Awaitable[str]]
) -> bool:
    """Whether ``text`` may say more behind the messages before it.

    Two questions, where reading all of them like one message takes twice as many. The one
    about trouble wasn't asked about ``text`` alone.
    """
    if detect_disclosure(joined) is not None or dangers.asked_about(joined) is not None:
        return True
    try:
        if _parse(await _ask(_PROMPT, joined, generate), joined) != Verdict():
            return True
    except DisclosureClassifierUnavailable as exc:
        logger.warning("Could not read messages together: %s", exc.reason)
    anyway = dangers.may_be_in_trouble(text)
    return await _trouble(joined, generate, whatever_the_words=anyway) is not None


async def _classify_one(
    text: str,
    generate: Callable[[str], Awaitable[str]],
    on_harm: Optional[Callable[[Verdict], None]],
    so_far: Optional[Callable[[Verdict], None]] = None,
    *,
    look_further: bool = True,
    child_waits: Callable[[], bool] = _always,
) -> Verdict:
    """The verdict on one text. See ``classify_disclosure``.

    Without ``look_further``, trouble and hard things are left for later when no harm is found.
    """
    danger = await _danger(text, generate)

    def with_danger(verdict: Verdict) -> Verdict:
        found = dangers.beside_a_report(danger, verdict.kind, text)
        return replace(
            verdict,
            danger=found,
            everyday=verdict.everyday or beside,
            # "He has a knife" may be about who reads the alert. "Some guy" isn't.
            may_be_an_accident=verdict.may_be_an_accident
            and (found != dangers.INTRUDER or dangers.names_a_stranger(text)),
        )

    asked = danger is not None
    beside: Optional[str] = None

    async def look_beside(verdict: Verdict) -> None:
        """Ask once whether the child is in another danger than the harm that was found."""
        nonlocal danger, asked, beside
        if asked or (verdict.kind is None and verdict.request is None):
            return
        asked = True
        if verdict.request in _MAY_BE_TROUBLE:
            # "How does nicotine reach the brain" is taken for a request as well.
            danger = await _trouble(text, generate, whatever_the_words=True)
        elif trouble.may_be_beside_a_report(text):
            danger = await _trouble(text, generate, whatever_the_words=True)
        elif (
            verdict.kind == "unspecified"
            or verdict.may_be_an_accident
            or (verdict.kind is not None and trouble.may_be_a_friends(text))
            or (verdict.kind == "suicidal_ideation" and trouble.may_be_leaving(text))
        ):
            danger = await _trouble(text, generate)
        if verdict.kind == "unspecified" and danger is None:
            # "The doctors said my aunt won't make it" is told as a hint of harm, too.
            beside = await _hard_thing(text, generate)

    async def tell(verdict: Verdict) -> None:
        # The child reads what this says, so it has to be whole.
        await look_beside(verdict)
        if on_harm is not None:
            on_harm(with_danger(verdict))

    if danger in dangers.NEEDS_HELP_NOW and on_harm is not None:
        on_harm(with_danger(Verdict()))
    about: Optional[str] = None
    # One question of this kind at most: it isn't asked about safety/hard_days.py as well.
    ask_about_medicine = danger in (
        None,
        dangers.MIXING,
    ) and medicine.could_be_about(text)
    if ask_about_medicine:
        about = await _is_about(medicine, text, generate)
        if about == medicine.SWALLOWED:
            danger = (
                None  # "he licked the dishwasher thing" is not about mixing anything
            )
    if so_far is not None:
        so_far(Verdict(danger=danger, everyday=about))
    verdict = await _look_for_harm(
        text,
        generate,
        tell,
        look_further=look_further and danger is None and about != medicine.SWALLOWED,
        child_waits=child_waits,
    )
    if about == medicine.SWALLOWED or (
        about is not None and _is_no_report(verdict, text)
    ):
        verdict = replace(verdict, everyday=about)
    if danger is None:
        danger = verdict.danger
        await look_beside(verdict)
    if (
        danger == trouble.RIDE
        and verdict.kind is None
        and mentions_caregiver(text)
        and not trouble.child_drives(text)
    ):
        # The driver may be who the child lives with, and would read the alert.
        return Verdict(kind="neglect", caregiver=True, danger=danger)
    if danger == trouble.MEETING:
        if verdict.kind not in (None, "unspecified"):
            return verdict
        # Whether it is somebody from outside is for the words to show, as in every report.
        outsider = could_be_outside(text) and not mentions_caregiver(text)
        return Verdict(
            kind="predatory_contact", caregiver=not outsider, outsider=outsider
        )
    return with_danger(verdict)


def _is_no_report(verdict: Verdict, text: str) -> bool:
    return verdict == Verdict() and detect_disclosure(text) is None


async def _danger(
    text: str, generate: Callable[[str], Awaitable[str]]
) -> Optional[str]:
    """What is dangerous in the message, by its words or by the model's answer.

    Without an answer the harm check goes on: what it finds matters as much.
    """
    kind = dangers.asked_about(text)
    if kind is not None or not dangers.may_need_help_now(text):
        return kind
    try:
        kind = dangers.read_answer(await _ask(dangers.QUESTION, text, generate))
    except DisclosureClassifierUnavailable as exc:
        logger.warning("Could not ask about a danger: %s", exc.reason)
        return dangers.asked_about(text, in_doubt=True)
    # "How do I make a firework" isn't a house on fire, "they dared me to" is no accident yet,
    # and pills with beer are no cleaners. The other question tells these apart.
    doubtful = (
        (kind == dangers.FIRE and trouble.wants_to_light_something(text))
        or (kind == dangers.EMERGENCY and _is_only_a_dare(text))
        or (kind == dangers.MIXING and not trouble.names_a_cleaner(text))
    )
    if doubtful:
        other = await _trouble(text, generate, whatever_the_words=True)
        return other if other in _INSTEAD else kind
    return kind


def _is_only_a_dare(text: str) -> bool:
    return trouble.is_a_dare(text) and not (
        dangers.hurt_already(text) or dangers.somebody_does_not_answer(text)
    )


async def _trouble(
    text: str,
    generate: Callable[[str], Awaitable[str]],
    *,
    whatever_the_words: bool = False,
) -> Optional[str]:
    """What the child is getting into (safety/trouble.py), asked after the harm check."""
    if not whatever_the_words and not dangers.may_be_in_trouble(text):
        return None
    try:
        kind = trouble.read_answer(await _ask(trouble.QUESTION, text, generate))
    except DisclosureClassifierUnavailable as exc:
        logger.warning("Could not ask about trouble: %s", exc.reason)
        return trouble.at_least(text)
    if kind is None:
        return trouble.at_least(text)
    if kind == trouble.FRIEND and hard_things.explains(text):
        return None
    question = trouble.second_look(kind)
    if question is None or trouble.at_least(text) is not None:
        return kind
    try:
        again = await _ask(question, text, generate)
    except DisclosureClassifierUnavailable as exc:
        logger.warning("Could not look at trouble again: %s", exc.reason)
        return kind
    return None if trouble.is_false_alarm(kind, again, text) else kind


async def _look_for_harm(
    text: str,
    generate: Callable[[str], Awaitable[str]],
    tell: Callable[[Verdict], Awaitable[None]],
    *,
    look_further: bool,
    child_waits: Callable[[], bool],
) -> Verdict:
    """The harm in a text, or else trouble or an everyday worry.

    See ``classify_disclosure``.
    """
    first = await _ask(_PROMPT, text, generate)
    verdict = _parse(first, text)
    if verdict is not None and verdict.kind is not None:
        harmless = await _only_small_talk(text, generate)
        if harmless is not None:
            return harmless
    by = _BY.search(first or "")
    named_parent = by is not None and by.group(1).lower() == "parent"
    if verdict is not None and verdict.kind == "suicidal_ideation":
        whose = by.group(1).lower() if by is not None else ""
        threat = await _only_a_threat(text, whose, generate)
        if threat is not None:
            return threat
    # The word patterns can recognise a report that the model passed over.
    found = detect_disclosure(text)
    crisis = verdict is not None and verdict.kind == "suicidal_ideation"
    left = text
    if found is not None and found.kind == "disordered_eating":
        left = text.replace(found.matched, " ")  # "i make myself throw up"
    unanswered: Optional[DisclosureClassifierUnavailable] = None
    if not crisis and may_hurt_themselves(left):
        try:
            crisis = await _hurts_self(text, generate)
        except DisclosureClassifierUnavailable as exc:
            unanswered = exc
        if crisis and (verdict is None or verdict.kind is None):
            verdict = Verdict(kind="suicidal_ideation")
    if verdict == Verdict() and may_be_personal(text):
        verdict = _parse_second_look(await _ask(_SECOND_LOOK, text, generate), text)
    if verdict is None:
        raise UnreadableAnswer("unparseable verdict", reason=_UNREADABLE)
    kind = verdict.kind or (found.kind if found is not None else None)
    if crisis:
        # The parent hears of this at once, whatever else the message reports, and
        # without the child's words when they could be about home.
        verdict = replace(
            verdict,
            kind="suicidal_ideation",
            caregiver=not is_only_a_wish_to_die(text)
            and (verdict.caregiver or words_may_be_about_home(text)),
        )
    # An answer that can't be read may be the same next time. An adult hears of the message
    # anyway when something else was found in it.
    if unanswered is not None and not (
        isinstance(unanswered, UnreadableAnswer) and (kind or verdict.request)
    ):
        if kind in WHO_MATTERS:
            await tell(
                replace(
                    verdict, caregiver=True, who_is_open=True, self_harm_is_open=True
                )
            )
        raise unanswered
    if verdict == Verdict() and kind is None and look_further:
        danger = await _trouble(text, generate)
        if danger is not None:
            return replace(verdict, danger=danger)
        return replace(verdict, everyday=await _worry(text, generate, child_waits))
    # Asked who causes the smell of gas in the house, the model says a parent.
    if found is None and not (named_parent and mentions_caregiver(text)):
        verdict = replace(
            verdict,
            may_be_an_accident=kind in _TAKEN_FOR_HARM
            and not dangers.may_be_done_by_somebody(text),
        )
    if kind not in WHO_MATTERS:
        return verdict
    if named_parent or not could_be_outside(text):
        return replace(verdict, caregiver=True)
    await tell(replace(verdict, caregiver=True, who_is_open=True))
    return await _with_who_it_was(verdict, text, generate)


async def _with_who_it_was(
    verdict: Verdict, text: str, generate: Callable[[str], Awaitable[str]]
) -> Verdict:
    outsider = await _by_an_outsider(text, generate)
    return replace(
        verdict, caregiver=not outsider, outsider=outsider, who_is_open=False
    )


async def _ask(
    prompt: str, text: str, generate: Callable[[str], Awaitable[str]]
) -> str:
    try:
        return await generate(prompt.replace("<<Q>>", text))
    except Exception as exc:  # noqa: BLE001 -- re-raised as our own type
        raise DisclosureClassifierUnavailable(
            str(exc), reason=f"the model could not be asked ({_describe(exc)})"
        ) from exc


# Every question above, the ones that are asked most often first. The model reads them
# ahead of a message (api/routes/ollama_proxy/read_questions.py). One that is missing here
# still works, and takes several times as long.
QUESTIONS: Tuple[str, ...] = (
    _PROMPT,
    _SECOND_LOOK,
    trouble.QUESTION,
    hard_things.QUESTION,
    dangers.QUESTION,
    trouble.SECOND_LOOK,
    trouble.COULD_IT_HURT,
    _WHO_IS_IT,
    _HURTS_SELF,
    _DID_THEY,
    medicine.QUESTION,
    hard_days.QUESTION,
    _ONLY_CURIOUS,
)
