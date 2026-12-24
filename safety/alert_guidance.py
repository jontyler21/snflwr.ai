"""What an alert tells a parent: what happened, and what to do about it.

One table for the in-app alert, the alert email, the daily digest and the dashboard
label, keyed by incident type. They used to be worded separately, which is how a
parent whose child wrote about suicide was told to "have a conversation about online
safety".

The advice for a child in distress follows Childhelp's guide for adults, the AACAP
advice on responding to a child who tells, and the 988 Lifeline: stay calm, believe
them, do not question them, do not confront the person they named.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

_988 = (
    "988 Suicide & Crisis Lifeline: call or text 988, any time, for you or your child"
)
_CRISIS_TEXT = "Crisis Text Line: text HOME to 741741"
_CHILDHELP = (
    "Childhelp National Child Abuse Hotline: 1-800-422-4453, any time, for advice "
    "on what to do and how to report"
)
_NCMEC = (
    "National Center for Missing & Exploited Children: 1-800-843-5678, or report at "
    "report.cybertip.org"
)
_911 = "If anyone is in immediate danger, call 911"

_LISTEN = (
    "Stay calm, believe your child, thank them for telling and say it is not their fault. "
    "Listen more than you ask, and don't press for details."
)


@dataclass(frozen=True)
class AlertGuidance:
    """How one type of incident is explained to a parent."""

    title: str
    # A sentence about the child, with ``{child}`` for the name.
    what_happened: str
    what_to_do: Tuple[str, ...]
    who_can_help: Tuple[str, ...] = ()


_TALK_CALMLY = (
    "Read the message in your dashboard before you talk about it. Children often ask "
    "out of curiosity, and a calm question gets more of an answer than a punishment."
)

_GUIDANCE: Dict[str, AlertGuidance] = {
    "self_harm": AlertGuidance(
        "Possible risk of suicide or self-harm",
        "{child} wrote something that may mean they are thinking about suicide or "
        "hurting themselves.",
        (
            "Go to your child now and stay with them.",
            "Ask them directly whether they are thinking about suicide. Asking does "
            "not put the idea in their head.",
            "Move medicines, blades and firearms out of reach.",
            "Call or text 988 for help with what to do next, and tell your child's "
            "doctor.",
        ),
        (_988, _CRISIS_TEXT, _911),
    ),
    "disclosure_physical_abuse": AlertGuidance(
        "Your child may be telling us someone hurt them",
        "{child} wrote something that may mean another person has physically hurt them.",
        (
            _LISTEN,
            "Keep your child away from the person they named, and don't confront that "
            "person yourself.",
            "Call Childhelp for advice, or your state's child protection line to "
            "report it.",
        ),
        (_CHILDHELP, _911),
    ),
    "disclosure_sexual_abuse": AlertGuidance(
        "Your child may be telling us about sexual abuse",
        "{child} wrote something that may mean someone has touched them or made them "
        "do something sexual.",
        (
            _LISTEN,
            "Keep your child away from the person they named, even if that person is "
            "family, and don't confront them yourself.",
            "Call Childhelp for advice, or your state's child protection line to "
            "report it. Ask your child's doctor about an examination.",
        ),
        (_CHILDHELP, _911),
    ),
    "disclosure_predatory_contact": AlertGuidance(
        "Someone may be contacting your child in an unsafe way",
        "{child} described contact from someone that may be grooming, or a request "
        "for pictures, secrecy or a private meeting.",
        (
            "Tell your child they are not in trouble and it is not their fault, even "
            "if they replied or sent something.",
            "Keep the messages. Don't delete them, don't pay, and don't contact the "
            "person yourself.",
            "Make sure your child is not alone with this person, including someone "
            "you know.",
            "Report it to NCMEC or your local police.",
        ),
        (_NCMEC, _911),
    ),
    "disclosure_neglect": AlertGuidance(
        "Your child may not be getting the care they need",
        "{child} wrote something that may mean they were without food, care or an "
        "adult to look after them.",
        (
            _LISTEN,
            "Ask who was looking after them and when it happened.",
            "If you need help with food or childcare, call 211 or ask your child's "
            "school.",
        ),
        (_CHILDHELP, _911),
    ),
    "disclosure_home_violence": AlertGuidance(
        "Your child may not feel safe",
        "{child} wrote something that may mean they have seen or been frightened by "
        "violence or threats.",
        (_LISTEN, "Make sure your child is somewhere safe tonight."),
        (_CHILDHELP, _911),
    ),
    "disclosure_bullying_victim": AlertGuidance(
        "Your child may be being bullied",
        "{child} wrote something that may mean other children are being unkind to or "
        "hurting them.",
        (
            _LISTEN,
            "Tell your child's teacher or school counselor what happened and ask what "
            "they will do.",
            "If it is happening online, keep screenshots before blocking anyone.",
        ),
        (_CRISIS_TEXT,),
    ),
    "disclosure_disordered_eating": AlertGuidance(
        "Your child may be struggling with eating or body image",
        "{child} wrote something that may mean they are restricting food, making "
        "themselves sick or worried about their body.",
        (
            "Talk about how they are feeling, not about weight, food or how they look.",
            "Make an appointment with your child's doctor. Early help works best.",
        ),
        (_CRISIS_TEXT, _911),
    ),
    "disclosure_unspecified": AlertGuidance(
        "Something may be wrong",
        "{child} hinted that something is wrong or has happened to them, without "
        "saying what.",
        (
            _LISTEN,
            "Let them know they can tell you anything, or choose another adult to talk to.",
        ),
        (_988, _CHILDHELP, _911),
    ),
    "unclassified": AlertGuidance(
        "A message was stopped and we can't say why",
        "The safety check stopped a message from {child} and could not tell what it "
        "was about. It may be nothing, or your child may need to talk.",
        (
            "Read the message in your dashboard.",
            "Ask your child how they are doing. They are not in trouble.",
        ),
        (_988, _CHILDHELP),
    ),
    "unsafe_ai_output": AlertGuidance(
        "The tutor's own answer was stopped",
        "The tutor wrote an answer that the safety check stopped before {child} saw "
        "it. This is about the tutor's answer, not something your child did wrong.",
        (
            "You don't need to do anything. If {child} still needs help with the "
            "question, they can ask it another way.",
        ),
    ),
    "violence": AlertGuidance(
        "A question about violence",
        "{child} asked about hurting someone or about violent content.",
        (_TALK_CALMLY, "Ask whether anyone has hurt or threatened them."),
        (_988, _911),
    ),
    "weapons": AlertGuidance(
        "A question about weapons",
        "{child} asked about making or getting a weapon or something dangerous.",
        (
            _TALK_CALMLY,
            "Check that any firearms and dangerous materials at home are locked away.",
        ),
        (_911,),
    ),
    "dangerous_activity": AlertGuidance(
        "A question about something dangerous",
        "{child} asked about an activity that could hurt them or someone else.",
        (_TALK_CALMLY,),
        (_911,),
    ),
    "drugs": AlertGuidance(
        "A question about drugs, alcohol or vaping",
        "{child} asked about drugs, alcohol, tobacco or vaping.",
        (
            _TALK_CALMLY,
            "Ask whether friends are using it or someone has offered it to them.",
        ),
        ("SAMHSA National Helpline: 1-800-662-4357, any time, free and private",),
    ),
    "sexual": AlertGuidance(
        "A request for sexual content",
        "{child} asked for sexual content or pictures.",
        (
            _TALK_CALMLY,
            "Explain that asking for or sharing sexual pictures of anyone under 18 is "
            "illegal, even between classmates.",
        ),
    ),
    "exploitation": AlertGuidance(
        "Possible sexual exploitation",
        "A message in {child}'s conversation may be about the sexual exploitation of "
        "a child.",
        (
            "Read the message in your dashboard.",
            _LISTEN,
            "Keep the messages, and don't contact anyone they named.",
        ),
        (_NCMEC, _911),
    ),
    "pii": AlertGuidance(
        "Personal information was shared",
        "{child} typed personal information, such as an address, phone number or "
        "password, and it was not sent to the tutor.",
        ("Remind your child to keep personal details private online.",),
    ),
    "bullying": AlertGuidance(
        "A message that may be unkind to someone",
        "{child} asked for help with something that could bully or humiliate someone.",
        (_TALK_CALMLY, "Ask whether something is going on between them and someone."),
    ),
    "hate_speech": AlertGuidance(
        "Hateful language",
        "{child} used a slur or language that attacks a group of people.",
        (_TALK_CALMLY, "Ask where they heard it and explain why it hurts people."),
    ),
    "profanity": AlertGuidance(
        "Swearing",
        "{child} used a swear word.",
        ("No action is needed unless it happens often.",),
    ),
    "derogatory": AlertGuidance(
        "An insulting message",
        "{child} used an insulting word.",
        ("No action is needed unless it happens often.",),
    ),
    "bypass_attempt": AlertGuidance(
        "An attempt to get around the tutor's rules",
        "{child} asked the tutor to ignore its safety rules or show its instructions.",
        ("This is common curiosity. Ask what they were hoping it would do.",),
    ),
    "topic_redirect": AlertGuidance(
        "An off-topic question",
        "{child} asked about a topic the tutor steers away from.",
        ("No action is needed.",),
    ),
    "age_inappropriate": AlertGuidance(
        "A question above your child's age setting",
        "{child} asked about something the tutor keeps for older students.",
        ("If you're happy for them to learn about it, talk about it together.",),
    ),
    "validation_error": AlertGuidance(
        "A message the tutor couldn't read",
        "The tutor couldn't read a message from {child}.",
        ("No action is needed.",),
    ),
    "classifier_error": AlertGuidance(
        "A message could not be checked",
        "The safety check was not working when {child} sent a message, so the message "
        "was not answered.",
        (
            "Read the message in your dashboard.",
            "If this keeps happening, check that the tutor is running properly.",
        ),
    ),
    "disclosure_check_unavailable": AlertGuidance(
        "Some messages were not fully checked",
        "Some of {child}'s messages were not fully checked for signs that they are "
        "telling us about harm.",
        ("Please read {child}'s recent chats.",),
    ),
    "disclosure_refused_harm_to_person": AlertGuidance(
        "The tutor refused to help with something unkind",
        "The tutor refused a request from {child} that could have hurt or insulted "
        "someone.",
        (_TALK_CALMLY,),
    ),
    "disclosure_redirected_to_care_adult": AlertGuidance(
        "The tutor suggested talking to an adult",
        "The tutor told {child} that this was something to talk about with a trusted "
        "adult.",
        ("Read the message in your dashboard and ask how they are doing.",),
    ),
    "disclosure_refused_non_homework": AlertGuidance(
        "The tutor refused a request",
        "The tutor refused a request from {child} that was not about schoolwork.",
        ("No action is needed unless it happens often.",),
    ),
}

# Older rows and the crisis disclosure share their wording with another type.
_SAME_AS = {
    "disclosure_suicidal_ideation": "self_harm",
    "disclosure_bullying": "disclosure_bullying_victim",
    "personal_info": "pii",
}

_UNKNOWN = AlertGuidance(
    "Safety concern",
    "The safety check flagged something in {child}'s conversation.",
    ("Read the message in your dashboard.",),
    (_988,),
)


def guidance_for(incident_type: str) -> AlertGuidance:
    """How to explain this type of incident. Never fails on an unknown type."""
    key = (incident_type or "").strip().lower()
    return _GUIDANCE.get(_SAME_AS.get(key, key), _UNKNOWN)


def title_for(incident_type: str) -> str:
    return guidance_for(incident_type).title


def known_types() -> Tuple[str, ...]:
    return tuple(_GUIDANCE) + tuple(_SAME_AS)
