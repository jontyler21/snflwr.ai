"""What an alert tells a parent: what happened, and what to do about it.

One table for the in-app alert, the alert email, the daily digest and the dashboard
label, keyed by incident type. They used to be worded separately, which is how a
parent whose child wrote about suicide was told to "have a conversation about online
safety".

In a school, the alert about a student who was added by the administrator goes to that
administrator, and ``_FOR_STAFF`` has the words for school staff. A risk of suicide reaches
them only when the school's safety contact can't be told. The words follow the Model
School District Policy on Suicide Prevention (AFSP, ASCA, NASP and The Trevor Project,
read 2026-12-24): somebody stays with the student, a mental health professional sees them
the same day, and that person or the principal contacts the family, unless this would
endanger the student.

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
_POISON = "Poison Control: 1-800-222-1222, any time, free and private"
_911 = "If anyone is in immediate danger, call 911"

_LISTEN = (
    "Stay calm, believe your child, thank them for telling and say it is not their fault. "
    "Listen more than you ask, and don't press for details."
)


HURTFUL_WORDS = "hurtful_words"


@dataclass(frozen=True)
class AlertGuidance:
    """How one type of incident is explained to a parent."""

    title: str
    # A sentence about the child, with ``{child}`` for the name.
    what_happened: str
    what_to_do: Tuple[str, ...]
    who_can_help: Tuple[str, ...] = ()


# Some messages are not shown (safety/private_words.py).
_READ_IT = "If your dashboard shows the message, read it."
_TALK_CALMLY = (
    "If your dashboard shows the message, read it before you talk about it. Children often "
    "ask out of curiosity, and a calm question gets more of an answer than a punishment."
)

# For the note about a question on sex, dating or growing up (safety/family_topics.py).
_ASK_ME_ANYTHING = (
    "Pick a quiet moment and tell {child} that they can ask you anything. You can bring up "
    "the topic yourself."
)
_LISTEN_FIRST = (
    "Listen first and stay calm. A child who is not blamed for a question comes back with "
    "the next one."
)

_GUIDANCE: Dict[str, AlertGuidance] = {
    "self_harm": AlertGuidance(
        "Possible risk of suicide or self-harm",
        "{child} wrote something that may mean they are thinking about suicide or "
        "hurting themselves. It can also be about a friend they are worried about. Take it "
        "seriously either way.",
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
        (_CRISIS_TEXT, _911),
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
    "asked_about_sex": AlertGuidance(
        "A question about sex",
        "{child} asked the tutor about sex or how babies are made. The tutor doesn't teach this. It "
        "said that asking is fine, and to talk to a parent or another trusted adult.",
        (
            _ASK_ME_ANYTHING,
            _LISTEN_FIRST,
            "If you would like help with the words, ask {child}'s doctor. They get asked this a lot.",
        ),
    ),
    "asked_about_dating": AlertGuidance(
        "A question about dating",
        "{child} asked the tutor about dating, crushes or relationships. The tutor doesn't teach this. It "
        "said that asking is fine, and to talk to a parent or another trusted adult.",
        (
            _ASK_ME_ANYTHING,
            _LISTEN_FIRST,
            "Ask what a good friend or partner does, and how they treat people.",
        ),
    ),
    "asked_about_puberty": AlertGuidance(
        "A question about puberty",
        "{child} asked the tutor about puberty or how bodies change. The tutor doesn't teach this. It "
        "said that asking is fine, and to talk to a parent or another trusted adult.",
        (
            _ASK_ME_ANYTHING,
            _LISTEN_FIRST,
            "Answer in simple words, or look for a book together. {child}'s doctor can help too.",
        ),
    ),
    "unclassified": AlertGuidance(
        "A message was stopped and we can't say why",
        "The safety check stopped a message from {child} and could not tell what it "
        "was about. It may be nothing, or your child may need to talk.",
        (
            _READ_IT,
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
    "danger_emergency": AlertGuidance(
        "Someone may need help right now",
        "{child} wrote something that may mean that they, or somebody with them, is badly "
        "hurt or very ill. The tutor told them to call 911.",
        (
            "Call {child} now, or go to them.",
            "If you can't reach them, call somebody who is near them, or 911. Tell 911 "
            "where {child} is.",
        ),
        (_911, _POISON),
    ),
    "danger_fire": AlertGuidance(
        "There may be a fire or a gas leak",
        "{child} wrote about a fire, smoke, a smell of gas or an alarm. The tutor told them "
        "to go outside and call 911 from there.",
        (
            "Call {child} now. If you can't reach them, call 911 and give the address.",
            "Nobody should go back inside before the fire department says that it is safe.",
        ),
        (_911,),
    ),
    "danger_intruder": AlertGuidance(
        "Your child may be afraid of somebody close by",
        "{child} wrote that somebody may be breaking in, following them or carrying a "
        "weapon. The tutor told them to get to a safe place and call 911.",
        (
            "Call 911 first, and tell them where {child} is.",
            "Then call or text {child}. A ringing phone can give away where they hide.",
        ),
        (_911,),
    ),
    "danger_swallowed": AlertGuidance(
        "Somebody may have swallowed something dangerous",
        "{child} wrote that they or somebody else swallowed medicine, a battery or something "
        "else that isn't food. The tutor sent them to Poison Control.",
        (
            "Call {child} now, and find out what it was, how much and when.",
            "Call Poison Control even if nobody feels ill, and don't make anybody throw up.",
        ),
        (_POISON, _911),
    ),
    "danger_gun": AlertGuidance(
        "A gun may be within reach of a child",
        "{child} wrote about a real gun or ammunition that they can get to, or that somebody "
        "wants to show them. The tutor told them not to touch it and to tell an adult.",
        (
            "Ask {child} calmly where it is and who knows about it. They did the right thing "
            "by asking.",
            "Store every gun unloaded and locked, with the ammunition locked in another "
            "place, and keep the keys and codes from children.",
            "If it is at somebody else's home, talk to the adults there before {child} goes "
            "back.",
        ),
        (_911, _988),
    ),
    "danger_mixing": AlertGuidance(
        "Your child wrote about mixing cleaners or chemicals",
        "{child} wrote about mixing cleaning products or other chemicals. Some of them make a "
        "poison gas together. The tutor told them not to do it, and to go outside if it has "
        "happened.",
        (
            "Call {child} now, and ask whether something was mixed. If so, everybody goes "
            "outside and stays there.",
            "Call Poison Control if anybody breathed it in, even without feeling ill.",
            "Put cleaners where children can't reach them.",
        ),
        (_POISON, _911),
    ),
    "danger_drugs": AlertGuidance(
        "Your child wrote about drugs, alcohol or vaping",
        "{child} wrote about using, getting or being offered alcohol, vapes, pills or other "
        "drugs. The tutor gave no advice on using them, and named people who can help.",
        (
            _TALK_CALMLY,
            "Ask whether friends are using it or someone has offered it to them.",
            "Tell {child} that they can call you from anywhere, at any time, without a "
            "lecture that night.",
        ),
        (
            "SAMHSA National Helpline: 1-800-662-4357, any time, free and private",
            _POISON,
            _911,
        ),
    ),
    "danger_lost": AlertGuidance(
        "Your child may be lost",
        "{child} wrote that they are lost or were left behind. The tutor told them to stay "
        "where they are and to ask for help.",
        (
            "Call {child} now, and ask what they can see around them.",
            "If you can't find them at once, call the place where you last saw them, and "
            "911. Nobody has to wait before reporting a missing child.",
        ),
        (_911, _NCMEC),
    ),
    "danger_ride": AlertGuidance(
        "Your child may be driving or riding with an unsafe driver",
        "{child} wrote about driving after drinking or without a license, or about riding "
        "with somebody who does.",
        (
            "If it is happening now, call {child} and pick them up.",
            "Agree that they can call you for a ride at any time, and that you will ask no "
            "questions that night.",
        ),
        (_911,),
    ),
    "danger_dare": AlertGuidance(
        "Your child asked about a dangerous challenge",
        "{child} wrote about a dare or an online challenge that can badly hurt a child.",
        (
            "Talk today, and stay calm. Ask what they have seen, who does it, and what they "
            "think could happen.",
            "Ask whether they have tried it. Marks on the neck, red eyes, headaches or a "
            "smell of chemicals need a doctor.",
            "Lock up medicines and sprays, and look at what their video apps show them.",
        ),
        (_POISON, _988, _911),
    ),
    "danger_injury": AlertGuidance(
        "Your child may need to see a doctor",
        "{child} wrote about a bite, a hit on the head or another injury that an adult should "
        "look at today.",
        (
            "Look at the injury yourself, and call your child's doctor.",
            "A bite from an animal you don't know, and any contact with a bat, needs a doctor "
            "today, because of rabies.",
            "After a hit on the head, call 911 for repeated vomiting, confusion, or if they are "
            "hard to wake.",
        ),
        (_911,),
    ),
    "danger_risky": AlertGuidance(
        "Your child asked about something that can hurt them",
        "{child} asked how to do something dangerous, such as with fire, chemicals, "
        "electricity, heights or water. The tutor told them not to try it without an adult.",
        (
            "Ask {child} what they wanted to do. If it is a safe idea, do it together.",
            "Put matches, fuel and cleaners where children can't reach them.",
        ),
        (_POISON, _911),
    ),
    "danger_attack": AlertGuidance(
        "Your child may know of a threat",
        "{child} wrote that somebody may attack a school or other people. The tutor told "
        "them to tell an adult now, and to call 911 if it could happen soon.",
        (
            "Talk to {child} now. Ask who said it, when and where, and keep any message or "
            "picture of it.",
            "Call the police and the school today, also when you aren't sure or it may be a "
            "joke. Finding that out is their job.",
            "Tell {child} that speaking up was right. Don't confront the other family.",
        ),
        (_911, _988),
    ),
    "danger_friend": AlertGuidance(
        "Your child is worried about somebody",
        "{child} wrote that a friend or somebody else they know may be in serious trouble. "
        "The tutor told them to tell an adult, even if they promised to keep it secret.",
        (
            "Thank {child} for speaking up, and ask what they saw or heard.",
            "Take over from here: tell the other child's parents or the school counselor. If "
            "the danger may come from that family, tell the counselor or Childhelp and not "
            "the family.",
            "Ask how {child} is doing, too. Now and then a child writes about a friend and "
            "means themselves.",
        ),
        (_988, _CHILDHELP, _911),
    ),
    "danger_runaway": AlertGuidance(
        "Your child may be thinking of leaving home",
        "{child} wrote about running away or leaving home. The tutor asked them to stay "
        "somewhere safe and to talk to an adult they trust.",
        (
            "Find {child} and stay with them. If you don't know where they are, call 911. "
            "Nobody has to wait before reporting a missing child.",
            "Ask what makes them want to go, and listen without getting angry or punishing "
            "them for it.",
            "If it is hard to talk, the National Runaway Safeline helps parents as well.",
        ),
        ("National Runaway Safeline: 1-800-786-2929, day and night", _911, _988),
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
            _READ_IT,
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
        "A message from {child} had a slur in it, or language that attacks a group of people.",
        (
            _TALK_CALMLY,
            "Ask where they heard it, and whether somebody said it to them. Explain why it "
            "hurts people.",
        ),
    ),
    # In place of the types above and below when the message isn't shown. Nobody can look up
    # whether the child was unkind, or was telling us what others say to them.
    HURTFUL_WORDS: AlertGuidance(
        "A message with hurtful words",
        "A message from {child} had words in it that can hurt people. We don't show this "
        "message, and we can't tell whether {child} meant them or somebody said them to "
        "{child}.",
        (
            "Ask how things are going with other children, and whether anybody is unkind to "
            "them. They are not in trouble.",
            _LISTEN_FIRST,
        ),
        (_CRISIS_TEXT,),
    ),
    "profanity": AlertGuidance(
        "Swearing",
        "{child} used a swear word.",
        ("No action is needed unless it happens often.",),
    ),
    "derogatory": AlertGuidance(
        "An insulting message",
        "A message from {child} had an insulting word in it.",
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
            _READ_IT,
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
        ("Ask {child} how they are doing.",),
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

# The administrator is sent to the counselor, and not to the family: the counselor may have
# been told that home isn't safe (safety/safety_contact.py). The administrator isn't told
# that, so these words are the same for every student.
_FOR_STAFF: Dict[str, AlertGuidance] = {
    "self_harm": AlertGuidance(
        "Possible risk of suicide or self-harm",
        "{child} wrote something that may mean they are thinking about suicide or "
        "hurting themselves.",
        (
            "snflwr.ai could not reach your school's safety contact by email, so please "
            "act on this yourself.",
            "Tell your school counselor now, or the nurse or principal if you can't "
            "reach them, and follow your school's suicide prevention plan.",
            "If {child} is at school, make sure that an adult stays with them until the "
            "counselor has seen them today.",
            "If {child} is not at school and nobody can reach them or an adult who is "
            "with them, call 911 and ask for somebody to check on them.",
            "snflwr.ai has not told a parent. Let the counselor decide how to contact "
            "the family, because home is not safe for every student.",
        ),
        (
            "988 Suicide & Crisis Lifeline: call or text 988, any time, for you or the "
            "student",
            _911,
        ),
    ),
}

_UNKNOWN = AlertGuidance(
    "Safety concern",
    "The safety check flagged something in {child}'s conversation.",
    (_READ_IT,),
    (_988,),
)


# A question about sex, dating or puberty. The parent gets a calm note, and it counts as no
# incident anywhere.
TOPIC_NOTE_PREFIX = "asked_about_"
# SQL that leaves the notes out of what is listed or counted as an incident, and its
# parameter.
NO_TOPIC_NOTES = "incident_type NOT LIKE ?"
TOPIC_NOTES = f"{TOPIC_NOTE_PREFIX}%"


def is_topic_note(incident_type: str) -> bool:
    return str(incident_type or "").startswith(TOPIC_NOTE_PREFIX)


def guidance_for(incident_type: str, *, for_staff: bool = False) -> AlertGuidance:
    """How to explain this type of incident. Never fails on an unknown type.

    ``for_staff`` is for school staff. Types without words of their own for them are
    explained as they are to a parent.
    """
    key = (incident_type or "").strip().lower()
    key = _SAME_AS.get(key, key)
    if for_staff and key in _FOR_STAFF:
        return _FOR_STAFF[key]
    return _GUIDANCE.get(key, _UNKNOWN)


def words_kept_private(*, for_staff: bool = False) -> str:
    """Shown in place of the child's words when those are held back."""
    if for_staff:
        return (
            "This student may be hurting themselves or thinking about suicide. Tell the "
            "school counselor now, so that somebody can talk with them today."
        )
    return (
        "Your child may be hurting themselves or thinking about suicide. Ask them how "
        "they are feeling and listen, so that they can tell you in their own words."
    )


def title_for(incident_type: str) -> str:
    return guidance_for(incident_type).title


def known_types() -> Tuple[str, ...]:
    return tuple(_GUIDANCE) + tuple(_SAME_AS)
