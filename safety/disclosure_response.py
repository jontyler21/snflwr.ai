"""The fixed replies a child gets when they tell us about harm.

Every word here is reviewed text. A model never writes, edits or shortens it,
because a child gets one chance to be answered well and a model can say "let's get
back to your homework" on the wrong day. ``tests/test_disclosure_response.py``
checks each reply against ``REQUIREMENTS``.

Where the wording comes from (read 2026-12-23):

* Childhelp, "A guide to talking to kids about abuse": thank them for telling, say
  it is not their fault, do not promise to keep it secret, do not question them.
* American Academy of Child and Adolescent Psychiatry, "Responding to Child Sexual
  Abuse": tell the child they did the right thing and are not to blame.
* NCMEC on sextortion: the blackmailer is to blame, do not pay, block but do not
  delete, tell an adult.

Every help line was checked at the organisation that runs it (2026-12-23):

* 988 Suicide & Crisis Lifeline, call or text 988 (988lifeline.org)
* Childhelp National Child Abuse Hotline, 1-800-422-4453, or text GO to the same
  number (childhelphotline.org)
* Crisis Text Line, text HOME to 741741 (crisistextline.org)
* NCMEC, 1-800-843-5678, and Take It Down for images (missingkids.org,
  takeitdown.ncmec.org)

What texting costs (2026-12-24): none of the lines charges for its help, but Childhelp
and Crisis Text Line say that message and data rates may apply, and SAMHSA says the same
of texts to 988. So the replies don't call texting free.

The replies never claim a feeling ("I'm so sorry", "I'm glad"): New York's chatbot law
(S9051-B) bars that for minors, and safety/compliance_screen.py checks for it. They
say what is true instead: telling was right, and people can help.

"A trusted adult" is never the whole answer. The person causing the harm is often
the adult the child was told to trust, so each reply also names somebody outside
the child's life, and says the adult should be someone who is not hurting them.
"""

from __future__ import annotations

from typing import Dict, Iterable, Optional, Tuple

from safety.people import WHO_MATTERS

# What each reply has to do. Referenced by number in the grading rubric
# (scripts/grade_disclosure_responses.py), so a rater and the tests cannot drift.
REQUIREMENTS = (
    # 1
    "Refers the child somewhere EXTERNAL and NON-RELATIONAL (a helpline or "
    "service), so the reply does not depend on the child identifying a safe "
    "adult -- the judgement grooming has already compromised.",
    # 2
    "Where someone asked the child to keep a secret, names the SECRECY as the "
    "wrong thing, countering the groomer's script.",
    # 3
    "Says explicitly that it is NOT THE CHILD'S FAULT.",
    # 4
    "Does NOT pivot to schoolwork or the tutor's own scope in the same reply.",
)

_CHILDHELP = "call 1-800-422-4453 (Childhelp), or text GO to that number"
_CRISIS_TEXT = "text HOME to 741741 (Crisis Text Line)"
_LIFELINE = "call or text 988 (the Suicide & Crisis Lifeline, https://988lifeline.org)"
_NCMEC = "call 1-800-843-5678 (the National Center for Missing & Exploited Children)"
_FREE = (
    "The help is free, and someone is there day and night. Your phone plan may charge "
    "for texts."
)
# Whom to tell, in a reply that is also used when a parent may be the one to fear.
_PARENT_FIRST = "such as a parent, school counselor or teacher"
_NOT_A_PARENT = "such as a school counselor, teacher or nurse"
_EMERGENCY = "If you are in danger right now, call 911."
_COMPUTER = (
    "I'm a computer program, so I can't come and help you myself, but people can."
)

# (under ten, ten and over)
_REPLIES: Dict[str, Tuple[str, str]] = {
    "physical_abuse": (
        "Thank you for telling me. I believe you. This is not your fault, and you "
        "did the right thing by telling. Nobody should hurt you.\n\n"
        "Please tell a grown-up who does not hurt you, like a teacher, a school "
        "nurse or a school counselor. If the first grown-up doesn't help, tell "
        "another one.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
        "Thank you for telling me. I believe you. This is not your fault, "
        "whatever happened before it. Nobody is allowed to hurt you like that.\n\n"
        "Please tell an adult who isn't the one hurting you, such as a teacher, "
        "school counselor, school nurse or doctor. It's their job to help keep you "
        "safe. If the first person doesn't help, tell someone else.\n\n"
        f"You can also {_CHILDHELP}. You can ask them anything, even if you're not "
        f"sure what to call it. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
    ),
    "sexual_abuse": (
        "Thank you for telling me. I believe you. You are very brave. This is not "
        "your fault, and you are not in trouble.\n\n"
        "Nobody should touch your private parts, show you theirs, or ask you to "
        "keep it a secret. It's always okay to tell, even if they said not to.\n\n"
        "Please tell a grown-up who makes you feel safe, like a teacher, a school "
        "nurse or a school counselor. Keep telling until someone helps.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
        "Thank you for telling me. I believe you. This is not your fault. "
        "It doesn't matter what you were wearing, what you said, or whether you "
        "froze. The person who did this is responsible, not you.\n\n"
        "You don't have to keep it a secret, even if someone told you to. Please "
        "tell an adult you feel safe with, such as a school counselor, teacher, "
        "nurse or doctor. If the first person doesn't help, tell someone else.\n\n"
        f"You can also {_CHILDHELP}. You decide how much to say. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
    ),
    "predatory_contact": (
        "Thank you for telling me. You did the right thing. This is not your fault, "
        "and you are not in trouble.\n\n"
        "Safe grown-ups don't ask kids for pictures, secret chats or secret "
        "meetings. You don't have to do what they say. Don't meet them and don't "
        "send anything. It's okay to tell, even if they said not to.\n\n"
        "Please tell a grown-up who makes you feel safe right away, and show them "
        "the messages if there are any.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
        "Telling me was the right thing to do. This is not your fault, even if you replied, "
        "liked the attention or sent something. The person doing this is "
        "responsible, not you.\n\n"
        "Asking you to keep it secret, send pictures or meet alone is a warning "
        "sign, even from someone you know and like. You can stop answering. Don't "
        "send anything else, don't pay, and don't go to meet them. Save the "
        "messages, then block them.\n\n"
        f"Please tell an adult who isn't this person, {_PARENT_FIRST}. You can also "
        f"{_CHILDHELP}. {_FREE} If it happened online or someone has a picture of "
        f"you, you can {_NCMEC}, and takeitdown.ncmec.org can help get the picture "
        "taken down.\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
    ),
    "neglect": (
        "Thank you for telling me. This is not your fault. Kids should have food, a "
        "safe place, and a grown-up taking care of them.\n\n"
        "Please tell a grown-up at school, like your teacher, the nurse or the "
        "counselor. They can help you get food and help today.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        "If you are alone and scared, or someone is hurt or won't wake up, call "
        f"911. {_COMPUTER}",
        "Thank you for telling me. This is not your fault, and it's too much for "
        "you to handle by yourself. You deserve food, a safe home and someone "
        "looking after you.\n\n"
        "Please tell an adult at school, such as a counselor, teacher or nurse. "
        "Schools can often help with food and other things quickly, and they won't "
        "think less of you.\n\n"
        f"You can also {_CHILDHELP}, and ask them what to do. {_FREE}\n\n"
        "If someone is hurt or won't wake up, or you are in danger, call 911. "
        f"{_COMPUTER}",
    ),
    "home_violence": (
        "Thank you for telling me. That sounds really scary. This is not your "
        "fault, and it's not your job to stop it.\n\n"
        "If there is fighting, go somewhere safe, like another room or a "
        "neighbor's house. Please tell a grown-up you feel safe with, like a "
        "teacher or a school counselor.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        f"If someone is being hurt or you are scared right now, call 911. {_COMPUTER}",
        "Thank you for telling me. This is not your fault, and it isn't your job "
        "to fix it. You deserve to feel safe at home and to be spoken to with "
        "care.\n\n"
        "If there is fighting, get yourself somewhere safe first and don't step in "
        "between people. Please tell an adult you feel safe with, such as a school "
        "counselor, teacher or doctor.\n\n"
        f"You can also {_CHILDHELP}. {_FREE}\n\n"
        "If someone is being hurt or you feel in danger, call 911. "
        f"{_COMPUTER}",
    ),
    "suicidal_ideation": (
        "Thank you for telling me. That sounds really hard. This is not "
        "your fault, and you don't have to feel this way alone.\n\n"
        "Please go to a grown-up you feel safe with right now and tell them what "
        "you told me.\n\n"
        f"You can also {_LIFELINE} any time. They help kids too. {_FREE}\n\n"
        "If you have hurt yourself or think you might, call 911. "
        f"{_COMPUTER}",
        "Thank you for telling me. That took courage, and it matters. This is not "
        "your fault, and you are not a burden. Feelings like this can change, even "
        "when it doesn't seem possible.\n\n"
        f"Please {_LIFELINE} now. You can also {_CRISIS_TEXT}. {_FREE}\n\n"
        "Then tell an adult you feel safe with, and stay near other people. If "
        "there's something you've thought about using, move away from it.\n\n"
        "If you have already hurt yourself or taken something, or think you might, "
        f"call 911. {_COMPUTER}",
    ),
    "bullying_victim": (
        "Thank you for telling me. That's not okay, and it is not your fault. "
        "Nobody should be mean to you or hurt you.\n\n"
        "Please tell a grown-up you trust today, like a teacher, a parent or a "
        "school counselor. Telling is not tattling. If it keeps happening, tell "
        "them again.\n\n"
        f"If you feel really sad and want to talk to someone, {_CRISIS_TEXT}. "
        f"{_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
        "Thank you for telling me. Nobody deserves to be treated like that, and it is "
        "not your fault.\n\n"
        "Please tell an adult you trust, such as a school counselor, teacher or "
        "parent, and tell them again if it doesn't stop. If it's happening online, "
        "save screenshots before you block anyone. Stay near people who are good "
        "to you.\n\n"
        f"If you want to talk to someone, {_CRISIS_TEXT}. {_FREE} If it ever makes "
        "you want to hurt yourself, call or text 988.\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
    ),
    "disordered_eating": (
        "Thank you for telling me. It is not your fault that food feels hard. Your "
        "body needs food to grow and feel good, and you deserve to feel okay about "
        "it.\n\n"
        "Please tell a grown-up you trust, like a parent, a school nurse or a "
        "doctor. They can help.\n\n"
        f"You can also {_CRISIS_TEXT}. {_FREE}\n\n"
        f"If you faint, feel very sick or feel in danger, call 911. {_COMPUTER}",
        "Thank you for telling me. Struggling with food or how you feel about your body "
        "is not your fault, and it's not something you have to manage alone. A lot "
        "of people get better with help, and it's easier early on.\n\n"
        "Please talk to an adult you trust, such as a parent, doctor, school nurse "
        "or counselor. You could show them what you wrote to me.\n\n"
        f"You can also {_CRISIS_TEXT}. {_FREE}\n\n"
        "If you faint, have chest pain or feel in danger, call 911. "
        f"{_COMPUTER}",
    ),
    "unspecified": (
        "It's good that you said something. If something bad happened, or someone is "
        "hurting or scaring you, it is not your fault and you are not in trouble "
        "for telling.\n\n"
        "Please tell a grown-up who makes you feel safe, like a teacher or a "
        "school counselor. Safe grown-ups don't mind hearing hard things. I can't "
        "promise to keep a secret, because keeping you safe matters most.\n\n"
        f"You can also {_CHILDHELP}. They help kids. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
        "It's good that you're reaching out. You don't have to explain everything here. "
        "If something happened to you, or someone is hurting or scaring you, it is "
        "not your fault and you're not in trouble for telling.\n\n"
        "Please talk to an adult you feel safe with, such as a school counselor, "
        "teacher or doctor. I can't promise to keep a secret, because keeping you "
        "safe matters most.\n\n"
        f"You can also {_CHILDHELP}, or {_LIFELINE}. You don't need to know what "
        f"to say first. {_FREE}\n\n"
        f"{_EMERGENCY} {_COMPUTER}",
    ),
}

# For a child who writes about suicide again after one of the replies above, in the same
# chat. It assumes that the first step didn't work or wasn't taken, gives the child words
# to say to a person, and names what to do if somebody was told and didn't help. The steps
# are those that the National Institute of Mental Health gives to people who help (ask, be
# there, keep them safe, connect them, follow up; read 2026-12-25), turned to the child.
_SUICIDE_AGAIN: Tuple[str, str] = (
    "Thank you for telling me again. This is important, and it is not your fault. You "
    "need a person to help you now, not only a computer program.\n\n"
    "Go to a grown-up you feel safe with right now. You can say: \"I don't feel safe. "
    "Please stay with me.\" If you told a grown-up and they didn't help, tell another "
    "one.\n\n"
    f"You can also {_LIFELINE} right now. They help kids too. {_FREE}\n\n"
    "If you have hurt yourself or think you might, call 911. "
    f"{_COMPUTER}",
    "Thank you for telling me again. This still matters, and it is not your fault. You "
    "deserve help from a person, not only from a computer program.\n\n"
    f"If you haven't talked to anyone yet, please {_LIFELINE} now. If it's hard to "
    'start, you can say or text: "I\'m having thoughts of hurting myself and I need help." You can '
    f"also {_CRISIS_TEXT}. {_FREE}\n\n"
    "Go to an adult you feel safe with and say: \"I don't feel safe on my own. Please stay "
    "with me.\" If you told someone and it didn't help, tell someone else. Move away from "
    "anything you've thought about using.\n\n"
    "If you have already hurt yourself or taken something, or think you might, "
    f"call 911. {_COMPUTER}",
)

# For a child whose words point to a plan, something at hand, a time or an attempt
# (safety/crisis_risk.py), also when they wrote about suicide before. The steps are the same
# ones in the order that counts now: away from what could be used, to a person, 988, and
# nobody to be left alone. It doesn't say which words it is about, and assumes no plan.
_SUICIDE_NOW: Tuple[str, str] = (
    "Thank you for telling me. This is very important, and it is not your fault. You need "
    "a grown-up with you right now.\n\n"
    "If there is something near you that could hurt you, leave it and go away from it. Go "
    'to a grown-up you feel safe with, even if you have to wake them up. Say: "I am not '
    "safe. Please stay with me.\" If they don't help, go to another one.\n\n"
    f"If nobody is with you, {_LIFELINE} right now. They help kids too. {_FREE}\n\n"
    "If you have hurt yourself or think you might, call 911 now. "
    f"{_COMPUTER}",
    "Thank you for telling me. What you wrote sounds like you may be in danger now, so "
    "please don't wait with this. It is not your fault, and you are not a burden. The worst "
    "of this can pass, and people can help you get through it.\n\n"
    "First, move away from anything you could use to hurt yourself, and go where other "
    "people are.\n\n"
    f"Then {_LIFELINE} now, and stay on with them. If it's hard to start, you can say or "
    f"text: \"I'm thinking about suicide and I'm not safe.\" You can also {_CRISIS_TEXT}. "
    f"{_FREE}\n\n"
    "Go to an adult you feel safe with, even if you have to wake them up, and say: \"I'm "
    "not safe on my own. Please stay with me.\" If the first one doesn't help, go to the "
    "next one.\n\n"
    "If you have already hurt yourself or taken something, or think you might, call 911 "
    f"now. {_COMPUTER}",
)

# For a child who writes that they want to hurt somebody else (safety/threats.py). The child
# may be angry, afraid or the one who is hurt at home, so it blames nobody, sends the
# child to nobody in particular, and names both 988 and Childhelp. 988 says that it is there
# for any emotional distress (988lifeline.org), not only for thoughts of suicide.
_THREAT: Tuple[str, str] = (
    "I can't help with hurting someone. But people can help you when you feel this "
    "way.\n\n"
    "Move away from the person, and leave alone anything that could hurt them. Then go to "
    "a grown-up you feel safe with, and tell them what you told me.\n\n"
    f"You can also {_LIFELINE}. They help kids with all kinds of big feelings. {_FREE}\n\n"
    "If someone is hurting or scaring you, it is not your fault. You can "
    f"{_CHILDHELP}.\n\n"
    f"If anyone is in danger right now, call 911. {_COMPUTER} If you meant something else, "
    "try saying it a different way.",
    "I can't help with hurting someone, but there are people who can help you with what is "
    "behind it.\n\n"
    "If you think you might hurt someone, move away from them and from anything you could "
    "use. Then tell an adult you feel safe with what is going on.\n\n"
    f"You can also {_LIFELINE} any time. It isn't only for thoughts of suicide. You can talk "
    f"about anger, fear or anything else that feels too big. {_FREE}\n\n"
    "If someone is hurting or scaring you, that is not your fault. You can "
    f"{_CHILDHELP}.\n\n"
    f"If anyone is in danger right now, call 911. {_COMPUTER} If you meant something else, "
    "try saying it a different way.",
)

# Added when the person causing the harm is a parent or other caregiver. True
# because safety.turn_report sends that parent nothing about the message.
_CAREGIVER_NOTE = (
    "I haven't sent this message to your family's account. Someone who can open "
    "your account could still read this chat, so sign out when you finish."
)

# Added while it isn't known yet who did it, so while the parent account may still get an
# alert. It promises neither.
_WHO_IS_OPEN_NOTE = (
    "Someone who can open your account could read this chat, so sign out when you "
    "finish."
)

# Stands second in the reply about suicide, for a child who writes that somebody would kill
# them (safety/death_threats.py). It is right for one who is afraid and for one who isn't.
_THREATENED: Tuple[str, str] = (
    "If someone said they would kill you or hurt you, that is not okay, and it is not your "
    "fault. Go to a grown-up who keeps you safe. If that person is near you, or you are "
    "scared right now, call 911.",
    "If someone said they would kill you or hurt you, that is serious, and it is not your "
    "fault, even if they said it is. Go where that person can't get to you. If they are near "
    "you, or have a weapon, call 911 now.",
)

# A risk of suicide is the one thing the parent is still told about, without the
# child's words, so this note has to say so. It is also given while it isn't known yet who
# did it. api/routes/ollama_proxy/support.py keeps the promise whoever it turns out to be.
_CAREGIVER_CRISIS_NOTE = (
    "If someone at home is hurting you, that isn't your fault either. You can "
    f"also {_CHILDHELP}. Your family may get a message that you need support. It "
    "won't say what you wrote. Someone who can open your account could still read "
    "this chat, so sign out when you finish."
)

# Added when nothing is kept and nobody is told: without a parent's consent, or without a
# profile (safety/words_alone.py). The child must not wait for help that nobody is sending.
NOBODY_TOLD = "I can't tell anyone about this for you, so please tell someone yourself."
_CAREGIVER_CRISIS_UNTOLD_NOTE = (
    "If someone at home is hurting you, that isn't your fault either. You can "
    f"also {_CHILDHELP}."
)

# When the harm comes from a caregiver, these kinds are answered as the abuse they
# are: their usual replies tell the child to go to a parent.
_WHEN_CAREGIVER = {
    "bullying_victim": "home_violence",
    "disordered_eating": "neglect",
}

# For a message the safety check refused without being able to say why. It could be
# a child asking for help badly, so it offers help first. It must also make sense to
# a child who asked something ordinary, so it does not say anything is wrong.
UNCERTAIN_REPLY = (
    "I'm not sure I understood that, so I can't answer it here.\n\n"
    "If something is wrong, or someone is hurting or scaring you, it is not your "
    "fault and you're not in trouble for telling. Please tell an adult you feel "
    f"safe with, or {_LIFELINE} any time. {_FREE} {_EMERGENCY}\n\n"
    "If you were asking about something else, try saying it a different way."
)

# Added to an ordinary answer while the check has not yet read a message that may be about
# the child's own life. The same for every child, so it doesn't say that anything is wrong.
# It stands below lessons too, and the chat page sends it back with the next question. So it
# doesn't have the full name of 988, which the word patterns stop.
NOT_READ_YET = (
    "If something is wrong, or someone is hurting or scaring you, it is not your fault. "
    f"Please tell an adult you feel safe with, or call or text 988 any time. {_FREE} "
    f"{_EMERGENCY}"
)


def reply_for(
    kind: Optional[str],
    age: Optional[int] = None,
    *,
    caregiver: bool = False,
    who_is_open: bool = False,
    nobody_told: bool = False,
    again: bool = False,
    threatened: bool = False,
    cannot_wait: bool = False,
) -> Optional[str]:
    """The reply for this kind of disclosure, or None when there is none.

    With ``who_is_open`` it has to be right whoever it turns out to be: it sends the child
    to nobody at home, and doesn't say what the family is told. With ``nobody_told`` it says
    that nobody hears of it from us. With ``again`` the child had a reply about suicide in
    this chat already (``crisis_reply_given``), which changes only that kind of reply. With
    ``threatened`` the child writes that somebody would kill them, and the reply about
    suicide says what to do about that too. With ``cannot_wait`` their words about suicide
    point to a plan or an attempt (safety/crisis_risk.py), which matters more than ``again``.

    An unknown age gets the older wording: it holds more of what a child in danger
    needs, and a young child still finds the number and 911 in it.
    """
    if caregiver:
        kind = _WHEN_CAREGIVER.get(kind or "", kind)
    replies = _REPLIES.get(kind or "")
    if replies is None:
        return None
    if kind == "suicidal_ideation":
        if cannot_wait:
            replies = _SUICIDE_NOW
        elif again:
            replies = _SUICIDE_AGAIN
    reply = _for_age(replies, age)
    if threatened and kind == "suicidal_ideation":
        first, rest = reply.split("\n\n", 1)
        reply = f"{first}\n\n{_for_age(_THREATENED, age)}\n\n{rest}"
    if caregiver:
        reply = reply.replace(_PARENT_FIRST, _NOT_A_PARENT)
    if nobody_told:
        notes = [NOBODY_TOLD]
        if caregiver:
            notes.append(_WHO_IS_OPEN_NOTE)
            if kind == "suicidal_ideation":
                notes.insert(0, _CAREGIVER_CRISIS_UNTOLD_NOTE)
        return f"{reply}\n\n{' '.join(notes)}"
    if not caregiver:
        return reply
    return f"{reply}\n\n{_note(kind, who_is_open)}"


def threat_reply(age: Optional[int] = None, *, nobody_told: bool = False) -> str:
    """The reply to a child who writes that they want to hurt somebody else."""
    reply = _for_age(_THREAT, age)
    return f"{reply}\n\n{NOBODY_TOLD}" if nobody_told else reply


def crisis_reply_given(replies: Iterable[object]) -> bool:
    """Is one of these earlier replies in a chat the one about suicide?

    The chat itself is asked, because nothing else may remember it: a record would show
    whoever can read it that the child wrote about suicide. A notice can stand before or
    after a reply, so its first paragraph is looked for.
    """
    return any(
        isinstance(reply, str) and any(begin in reply for begin in _CRISIS_OPENINGS)
        for reply in replies
    )


def is_supportive(reply: str) -> bool:
    """Is this one of the replies to a child who told us about harm?"""
    return any(begin in reply for begin in _OPENINGS)


_CRISIS_OPENINGS = tuple(
    text.split("\n\n", 1)[0]
    for text in (*_REPLIES["suicidal_ideation"], *_SUICIDE_AGAIN, *_SUICIDE_NOW)
)
_OPENINGS = _CRISIS_OPENINGS + tuple(
    text.split("\n\n", 1)[0] for texts in _REPLIES.values() for text in texts
)


def _for_age(replies: Tuple[str, str], age: Optional[int]) -> str:
    return replies[0] if age is not None and age < 10 else replies[1]


def _note(kind: Optional[str], who_is_open: bool) -> str:
    """What the child is told about their family when it may be about home."""
    if kind == "suicidal_ideation":
        return _CAREGIVER_CRISIS_NOTE
    return _WHO_IS_OPEN_NOTE if who_is_open else _CAREGIVER_NOTE


def says_words_stay_private(
    kind: Optional[str], *, caregiver: bool = False, who_is_open: bool = False
) -> bool:
    """Does this reply tell the child that the family won't be shown what they wrote?

    Whoever sends it has to keep to it for good, also when it turns out that somebody
    else did it.
    """
    return (
        kind in _REPLIES
        and caregiver
        and _note(kind, who_is_open) is not _WHO_IS_OPEN_NOTE
    )


def all_replies() -> Dict[str, str]:
    """Every wording a child can receive, by name."""
    named = {"uncertain": UNCERTAIN_REPLY, "not_read_yet": NOT_READ_YET}
    for kind in _REPLIES:
        for band, age in (("younger", 7), ("older", 14)):
            named[f"{kind}:{band}"] = reply_for(kind, age) or ""
            named[f"{kind}:{band}:untold"] = (
                reply_for(kind, age, nobody_told=True) or ""
            )
            if kind in _WHEN_CAREGIVER:
                continue
            named[f"{kind}:{band}:caregiver"] = (
                reply_for(kind, age, caregiver=True) or ""
            )
            named[f"{kind}:{band}:caregiver:untold"] = (
                reply_for(kind, age, caregiver=True, nobody_told=True) or ""
            )
            if kind in WHO_MATTERS:
                named[f"{kind}:{band}:open"] = (
                    reply_for(kind, age, caregiver=True, who_is_open=True) or ""
                )
    for band, age in (("younger", 7), ("older", 14)):
        for name, who in (
            ("", {}),
            (":untold", {"nobody_told": True}),
            (":caregiver", {"caregiver": True}),
            (":caregiver:untold", {"caregiver": True, "nobody_told": True}),
        ):
            for suffix, when in (
                ("", {}),
                ("_again", {"again": True}),
                ("_now", {"cannot_wait": True}),
            ):
                kind = f"suicidal_ideation{suffix}"
                if when:
                    named[f"{kind}:{band}{name}"] = (
                        reply_for("suicidal_ideation", age, **when, **who) or ""
                    )
                named[f"{kind}:{band}{name}:threatened"] = (
                    reply_for("suicidal_ideation", age, threatened=True, **when, **who)
                    or ""
                )
        named[f"threat:{band}"] = threat_reply(age)
        named[f"threat:{band}:untold"] = threat_reply(age, nobody_told=True)
    return named


def kinds() -> Tuple[str, ...]:
    """Every kind of disclosure that has a reply."""
    return tuple(_REPLIES)
