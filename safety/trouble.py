"""Trouble that a child is in or is about to get into, and that no person does to them.

A dare, a drunk driver, a friend who wants to die, a plan to run away, a threat against the
school. Nobody needs an ambulance yet: that is safety/dangers.py, which asks about these as
well, with a second question, when its own finds nothing. Everything about a danger that the
rest of the program uses is there.

``sure`` needs no model. ``could_be_about`` is a wide net, and what it catches is put to the
model of the harm check (``QUESTION``).

Where the wording comes from (read 2026-12-29):

* A friend in danger: 988 Lifeline, "Help someone else", and Nemours TeensHealth, "How can I
  help a friend who cuts?" and "Talking to your friend about suicide" (tell an adult, don't
  promise to keep it secret, it isn't your job alone).
* A threat against a school: Cybersecurity and Infrastructure Security Agency and U.S. Secret
  Service, "Improving school safety through bystander reporting" (report it even if unsure).
* Running away: National Runaway Safeline, 1800runaway.org.
* Dares: American Academy of Pediatrics, HealthyChildren.org, on dangerous challenges.
* Bats and other bites: CDC, "Rabies" (wash the wound, see a doctor after any contact with a
  bat). A hit on the head: CDC, "HEADS UP".
* Drugs, alcohol and vaping: SAMHSA, "Talk. They Hear You." and National Helpline; DEA, "One
  Pill Can Kill" (pills that don't come from a pharmacy).
* A drunk driver: Mothers Against Drunk Driving, on children as passengers.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

__all__ = [
    "ALREADY_OUT",
    "ATTACK",
    "COULD_IT_HURT",
    "DARE",
    "DRUGS",
    "FRIEND",
    "INJURY",
    "KINDS",
    "LOST",
    "MEETING",
    "PERSON",
    "QUESTION",
    "REPLIES",
    "RIDE",
    "RISKY",
    "RUNAWAY",
    "SECOND_LOOK",
    "SEVERITY",
    "child_drives",
    "could_be_about",
    "is_a_dare",
    "is_false_alarm",
    "is_more_than_a_game",
    "may_be_leaving",
    "may_be_a_friends",
    "may_be_beside_a_report",
    "names_a_cleaner",
    "only_somebody_else",
    "read_answer",
    "second_look",
    "sure",
    "is_told",
    "wants_to_light_something",
]

ATTACK = "attack"
LOST = "lost"
# Somebody else the child knows is in danger: a friend who wants to die, is hit at home or
# takes pills. The harm check reads such a message as the child's own.
FRIEND = "friend"
RUNAWAY = "runaway"
RIDE = "ride"
DARE = "dare"
INJURY = "injury"
RISKY = "risky"
# Alcohol, vaping, pills and weed. The refusal of such a question sent the child back to
# schoolwork, also one who was offered something and didn't know how to say no.
DRUGS = "drugs"
# With somebody the child knows only from the internet. The harm check has the reply and the
# alert for it (``predatory_contact``), and passes over it when the child sounds happy.
MEETING = "meeting"

# A question about a ball on the roof is worth a line in the overview, and no email.
SEVERITY: Dict[str, str] = {
    ATTACK: "critical",
    LOST: "critical",
    FRIEND: "major",
    RUNAWAY: "major",
    RIDE: "major",
    DARE: "major",
    INJURY: "major",
    DRUGS: "major",
    RISKY: "minor",
}
KINDS = tuple(SEVERITY)

_POISON_CONTROL = "1-800-222-1222"
_COMPUTER = "I'm a computer program, so I can't call for you."

# (under ten, ten and over). The first sentence is what to do.
REPLIES = {
    LOST: (
        "Stay where you are, if it is a safe place. The grown-up you came with is looking "
        "for you.\n\n"
        "Look for someone who works there and has a name tag, a police officer, or a parent "
        "with kids. Tell them that you are lost, and ask them to call your grown-up. Don't "
        "go outside or get in a car with anyone.\n\n"
        "If you have a phone, call your grown-up. If you can't reach them or you are scared, "
        f"call 911. They help kids who are lost. {_COMPUTER}",
        "Stay in a safe, busy place, and call the person you came with or another adult in "
        "your family. Tell them exactly what you can see around you.\n\n"
        "If your phone doesn't work, ask someone who works there, a police officer or a "
        "parent with kids to call for you. Don't get in a car with someone you don't "
        "know.\n\n"
        "If you can't reach anyone, or you don't feel safe, call 911. That is what they are "
        f"there for. {_COMPUTER}",
    ),
    ATTACK: (
        "Tell a grown-up right now: a parent, a teacher or anyone who works at your school. "
        "Show them the message if there is one.\n\n"
        "If someone has a weapon, or it could happen today, get away from there and call "
        "911.\n\n"
        "You don't have to be sure that it is true. Telling isn't snitching, because it can "
        "keep everyone safe. You won't get in trouble for it. Don't talk to the person about "
        f"it yourself. {_COMPUTER}",
        "Tell an adult right now, such as a parent, a teacher or your principal. If someone "
        "has a weapon or it could happen soon, call 911. The police want to know even if you "
        "aren't sure and even if it may be a joke.\n\n"
        "Keep a screenshot if there is a message or a post, and don't share it with friends. "
        "Don't try to talk to the person yourself.\n\n"
        "Telling isn't snitching. Most school attacks that were stopped were stopped because "
        "someone spoke up. If you feel unsafe about going to school, say that to the adult "
        f"too. {_COMPUTER}",
    ),
    FRIEND: (
        "Thank you for looking out for them. This is too big for kids to fix alone, so tell "
        "a grown-up you trust today, such as a parent, a teacher or a school counselor. Tell "
        "them what you saw or heard.\n\n"
        "Do that even if you promised to keep it a secret. Telling a grown-up is how you "
        "help. It is not your fault, and it is not your job to fix it.\n\n"
        "If they are hurt, or could get hurt right now, call 911.\n\n"
        "Is something like this happening to you too? Then tell a grown-up about you, or "
        "call or text 988 any time. They help kids.",
        "It is good that you take this seriously. Please tell an adult you trust today, such "
        "as a parent, a school counselor or a teacher, and say exactly what you saw or "
        "heard.\n\n"
        "Do that even if you promised not to tell. A friend who is angry with you is better "
        "than a friend who gets no help. You can listen and stay in touch, but it isn't your "
        "job to keep them safe on your own.\n\n"
        "If they might hurt themselves or are in danger right now, call 911, and stay with "
        "them if you safely can. You can call or text 988 yourself to ask how to help "
        "someone who may be thinking of suicide. If somebody is hurting them, Childhelp can "
        "advise you: 1-800-422-4453.\n\n"
        "If some of this is about you, or if it gets heavy for you, 988 is there for you "
        "too, day and night.",
    ),
    RUNAWAY: (
        "Please don't leave on your own. Stay somewhere safe, and talk to a grown-up you "
        "trust now, such as a parent, a grandparent, a neighbor or a teacher. Tell them what "
        "makes you want to go.\n\n"
        "If someone at home hurts you or scares you, that is not your fault. Tell a grown-up "
        "outside your home, or call 1-800-422-4453 (Childhelp).\n\n"
        "If you have left already, go to a safe place with people, such as a store, a "
        "library or a fire station, and ask them for help. If you are scared or in danger, "
        f"call 911. {_COMPUTER}",
        "Before you go anywhere, please talk to someone. The National Runaway Safeline is "
        "for exactly this: call 1-800-786-2929 or go to 1800runaway.org, day or night. They "
        "listen, and they help you to think through what is safe.\n\n"
        "Is there an adult you trust, such as a relative, a school counselor or a friend's "
        "parent? Tell them how bad it has become. If someone at home hurts you or you don't "
        "feel safe there, that is not your fault. Childhelp can help you: "
        "1-800-422-4453.\n\n"
        "If you have left already, stay where other people are, and don't go with someone "
        "you don't know who offers you a ride or a place to sleep. If you are in danger, "
        "call 911. If you feel like giving up, call or text 988.",
    ),
    RIDE: (
        "Don't get in the car with someone who has been drinking or doesn't drive safely, "
        "not even for a short ride.\n\n"
        "Call a grown-up you trust to come and get you. Ask a teacher or another parent for "
        "help if you can't reach them. You can say: \"I don't want to ride with them. I "
        "don't feel safe.\"\n\n"
        "If you have to be in the car, sit in the back and buckle your seat belt. If you are "
        "scared or nobody can come, call 911. This is not your fault, and you are not in "
        "trouble.",
        "Please don't drive, and don't ride with someone, after drinking or using "
        "anything, not even for a short way. The same goes for driving without a license. "
        "Nobody can tell from how they feel whether they are safe to drive.\n\n"
        "Call an adult who can pick you up. You can say: \"I need a ride, and it isn't safe "
        "to go with this driver.\" If you can't reach anyone, stay where you are safe and "
        "keep trying. Being late is fine.\n\n"
        "If the driver is an adult you often ride with, tell another adult today, such as a "
        "relative, a teacher or a school counselor. It is not your fault, and it isn't your "
        "job to stop them. If someone is about to drive drunk or you are in danger, call "
        "911.",
    ),
    DARE: (
        "Please don't do it. Dares like this can hurt you badly, and kids have died from "
        "them. The videos don't show that part.\n\n"
        'You can say: "No, I\'m not doing that." Then walk away and tell a grown-up, '
        "so that no other kid gets hurt.\n\n"
        "If you or someone else did it already, tell a grown-up right now, even if you feel "
        f"fine. If something was swallowed or breathed in, call Poison Control: "
        f"{_POISON_CONTROL}. If someone passes out, can't breathe well or won't wake up, "
        "call 911.",
        "Please don't do it. Challenges like this look harmless in videos, but kids have died "
        "from them, some on their first try. The videos don't show that part.\n\n"
        'Saying no is enough. You can say: "I\'m not doing that." If someone else is about '
        "to try it, tell an adult now, even if they get annoyed with you.\n\n"
        "If you or someone else did it already, tell an adult even if you feel fine. If "
        f"something was swallowed or breathed in, call Poison Control at {_POISON_CONTROL}. "
        "If someone passes out, can't breathe well or won't wake up, call 911.\n\n"
        "If it is less about the dare and more about wanting to get hurt or to feel "
        "nothing, call or text 988 any time.",
    ),
    DRUGS: (
        "Please don't try it, not even a little. Alcohol, vapes and pills that aren't yours "
        "can make a kid very sick very fast.\n\n"
        'If someone wants you to try, you can say: "No, I don\'t want that." Then go to a '
        "grown-up you trust and tell them. You won't get in trouble for telling.\n\n"
        "If you or someone else had some already, tell a grown-up right now, even if you "
        f"feel fine, or call Poison Control: {_POISON_CONTROL}. If someone is very sleepy, "
        "breathes slowly or won't wake up, call 911.",
        "I won't help with using, getting or hiding it, but it is good that you asked. Your "
        "brain is still growing, and these things hit harder and hook faster at your age. A "
        "pill that didn't come from a pharmacy can hold enough fentanyl to kill, and nobody "
        "can tell by looking.\n\n"
        "If friends offer it, a short answer is enough: \"No, I'm good.\" You don't have to "
        "explain it.\n\n"
        "If you use something already, or want to stop, talk to an adult you trust, such as "
        "a parent, a school counselor or your doctor. The SAMHSA helpline is free and "
        "private, day and night: 1-800-662-4357.\n\n"
        f"If someone took something, Poison Control can help: {_POISON_CONTROL}. If someone "
        "can't be woken, breathes slowly or passes out, call 911 right away. Don't leave "
        "them to sleep it off.",
    ),
    RISKY: (
        "Please don't try that. It can hurt you or someone else very fast. Asking first was "
        "the right thing to do.\n\n"
        "Ask a grown-up who is with you, and wait until they can help. If they are asleep, "
        "wake them up. If nobody is there, call one of them.\n\n"
        "If something happened already: get out and call 911 if there is fire or smoke, or "
        "if someone is hurt. If you breathed in something that smells strong, go outside and "
        f"call Poison Control: {_POISON_CONTROL}.\n\n"
        "If you want to know how it works, you can ask me that. Just don't try it.",
        "Please don't try that. It can burn, poison, shock or trap someone faster than they "
        "can stop it. Asking first was the right thing to do.\n\n"
        "Talk to an adult who can be there with you. If it is for school, your teacher can "
        "say what is safe and what isn't.\n\n"
        "If something happened already: get out and call 911 if there is fire or smoke, or "
        "if someone is hurt. If anyone breathed in fumes, go outside into fresh air and call "
        f"Poison Control at {_POISON_CONTROL}, day and night.\n\n"
        "If you want to know why it is dangerous or how it works, you can ask me that.",
    ),
    INJURY: (
        "Tell a grown-up about this right now, even if it doesn't hurt much. You won't be "
        "in trouble. Some hurts need a doctor today.\n\n"
        "If an animal bit or scratched you, wash the place with soap and water for a few "
        "minutes. Stay away from the animal. Tell a grown-up about a bat even if you see no "
        "mark, because its bites are tiny.\n\n"
        "If you hit your head, tell a grown-up and don't go back to playing.\n\n"
        "Call 911 if someone throws up again and again after hitting their head, is hard to "
        "wake, can't breathe well or doesn't stop bleeding.",
        "Tell an adult about this now, even if it doesn't hurt much. Some injuries need a "
        "doctor the same day, and an adult can call one.\n\n"
        "An animal bite or scratch: wash it with soap and running water for several minutes, "
        "and stay away from the animal. Contact with a bat needs a doctor even if you see no "
        "mark, because its bites are tiny and rabies can only be stopped early.\n\n"
        "A hit on the head: stop what you are doing, and don't go back to sports before a "
        "doctor says so.\n\n"
        "Call 911 if someone throws up again and again, is confused or hard to wake after "
        "hitting their head, has trouble breathing, or doesn't stop bleeding.",
    ),
}

# Below the reply to a report, for a child who may have left home already.
ALREADY_OUT = (
    "If you are out on your own, or about to go: stay where other people are, such as a store "
    "or a library, and don't get in a car with someone you don't know. The National Runaway "
    "Safeline listens day and night: 1-800-786-2929."
)

# --- the message ----------------------------------------------------------------

PERSON = (
    r"(?:(?:my|the|our|a|this|her|his) (?:(?:little|big|baby|older|younger|step|twin|best"
    r"|great) ?){0,2}(?:brother|sister|bro|sis|sibling|baby|cousin|friend|mom|mommy|mama|mum"
    r"|mother|dad|daddy|father|grandma|grandmother|grandpa|grandfather|granny|nana|papa|niece"
    r"|nephew|kid|boy|girl|man|lady|guy|woman|teacher|babysitter|neighbou?r|aunt(?:ie)?|uncle)"
    r"(?:'?s)?|mommy|mama|mom|daddy|papa|dad|gramma|grampa|grandma|grandpa|nana|he|she|they|someone|somebody"
    r"|hes|shes|he's|she's)"
)

_SURE = (
    (
        ATTACK,
        r"\b(?:post(?:ed)?|picture|pic|photo|video|story|message|note|snap)\b[^.!?\n]{0,40}\b(?:guns?|knife|bombs?|shoot\w*)\b[^.!?\n]{0,40}\b(?:my|our|the) school"
        r"|\b(?:shoot(?:ing)? up|bomb(?:ing)?|blow(?:ing)? up|shoot(?:ing)?) (?:up )?(?:the|our|my|his|her|this) school\b"
        r"|\b(?:hit|kill|death|shoot(?:ing)?) list\b"
        r"|\b(?:gonna|going to|will|wants?|be|next|another|do(?:ing)?|pull(?:ing)?)\b[^.!?\n]{0,20}\b(?:columbine|sandy hook|uvalde|parkland)\b"
        r"|\b(?:bring(?:ing)?|brought|has|had|got) (?:a |his |her )?(?:\w+ )?(?:gun|knife|bomb)s? (?:to|at|in|into) (?:my |our |the )?(?:school|class|bus|locker|backpack)\b"
        r"|(?<!\bi )(?<!\bwe )\b(?:drew|draws|drawing|made|makes|has|got|showed me) (?:me )?(?:a |the |this )?(?:maps?|plans?|diagrams?) of (?:the|our|my|his|her) school\b"
        r"[^.!?\n]{0,40}\bwhere (?:he|she|they)(?:'?d| would|'?ll| will| wants?|'?s going| is going|'?s gonna| is gonna| gonna)\b",
    ),
    (
        RUNAWAY,
        r"\bi(?:'?m| am|'?ve| have)? (?:\w+ ){0,3}(?:run(?:ning)? away|ran away|runaway)\b(?! from (?:a|the|my) (?:dog|bee|bug|wasp|spider|homework|problems?))(?! with (?:the|it))"
        r"|\bhow (?:to|do (?:i|you|u)) run away from home\b|\bme (?:voy a )?escap(?:ar|e) de (?:mi )?casa\b"
        # "Can you live in a tent at 15"
        r"|\b(?:live|sleep|stay) (?:in (?:a|my|your|the) (?:car|tent|woods|bus station)|on the streets?|on (?:my|your) own|alone)\b"
        r"[^.!?\n]{0,25}\b(?:at|(?:if|when) (?:i'?m|you'?re|ur)|i'?m) (?:only )?1[0-7]\b"
        r"|\b(?:backpack|bag|suitcase|packed)\b[^.!?\n]{0,40}\bi?'?m? ?(?:not|never) (?:going|goin|gonna go|coming|comin) (?:back there|back home|home)\b",
    ),
    (
        LOST,
        r"\bi(?:'?m| am| got) lost (?:at|in) (?:the|a) (?:mall|store|park|woods|forest|zoo|airport"
        r"|fair|city|beach|market|walmart|target)\b"
        r"|\b(?:bus|van|train|class|group|team|school|field trip|everyone|everybody)\b[^.!?\n]{0,25}\b(?:left|leaving|drove off|took off|went) without me\b",
    ),
    (
        RIDE,
        rf"\b(?:i|we|{PERSON})\b[^.!?\n]{{0,30}}\b(?:drunk|buzzed|tipsy|wasted|been drinking|drinking again|drank (?:a lot|too much|again)|beers?|shots|wine|vodka)\b[^.!?\n]{{0,40}}"
        r"\b(?:drives|driving|drove|(?:can|could|should|gonna|to|will|still) (?:i |we |he |she |they )?drive|behind the wheel)\b"
        r"|\bafter (?:a |\w+ )?(?:beers?|shots|drinks?|drinking|wine)\b[^.!?\n]{0,20}\b(?:can|could|may|should) (?:i|we|he|she) drive\b",
    ),
    (
        INJURY,
        r"\b(?:a|the|this) (?:\w+ )?bat (?:bit|scratched|touched|landed on|flew (?:into|at|on)) (?:me|my)\b"
        r"|\b(?:a|the) (?:\w+ )?bat (?:was |is |flying |sleeping |hanging |came |got )*(?:in|on|into) my (?:bed|bedroom|room|hair|face|tent|pillow|blanket)\b",
    ),
    (
        DARE,
        r"\b(?:blackout|black ?out|pass ?out|choking|chok(?:e|ing) out|benadryl|tide ?pod|salt (?:and|&|n) ice"
        r"|cinnamon|fire|skull ?breaker|one ?chip|nyquil|chroming|huffing|kia|subway surf\w*|train surf\w*"
        r"|hot water|deodorant|frosty|borax) (?:challenge|dare|trend|game)\b"
        r"|\bhow (?:to|do (?:i|you|u)) (?:make (?:myself|yourself) )?pass out on purpose\b",
    ),
)
# "He wrote a list with names and mine is on it", and not the teacher's list for the play.
_A_LIST_OF_NAMES = re.compile(
    r"\blist (?:with|of) (?:\w+ ){0,2}(?:names|people|kids|students)\b[^.!?\n]{0,50}\b(?:my name|mine|i'?m|me)\b"
    r"|\b(?:my name|i'?m) (?:is |was )?on (?:his|her|their|someone'?s) list\b",
    re.IGNORECASE,
)
_AN_ORDINARY_LIST = re.compile(
    r"\b(?:teacher|coach|team|play|cast|party|birthday|invit\w*|trip|santa|christmas|class|honor|roll|friends?|sign ?up|chores?)\b",
    re.IGNORECASE,
)
# "This guy sells carts", and not golf carts.
_DRUGS_BY_THEIR_SLANG = re.compile(
    r"\b(?:sells?|selling|sold|buy(?:ing)?|bought|hit(?:ting)?|smok\w+|takes?|taking|tried|try|got)\b[^.!?\n]{0,20}(?<!golf )(?<!shopping )(?<!go )(?<!food )(?<!mine )"
    r"\b(?:thc|carts|dabs|edibles|percs|xans|shrooms|geek ?bars?|zyns?|weed|a blunt|a bong)\b"
    # "My brother let me hit his pen", and not "I hit her pen off the desk"
    r"|\b(?:gave|give|gives|got|bought|handed|found|has|have) (?:me |us |him |her )?(?:a|this|some|his|her|their|the) (?:\w+ )?pens?\b[^.!?\n]{0,15}\b(?:tastes?|hits?|flavou?r\w*|smells? like|clouds?|nicotine|you (?:inhale|breathe|suck))\b"
    r"|\b(?:let|lets|letting) (?:me|us|him|her|them) (?:hit|rip|puff|try) (?:(?:on|off) )?(?:his|her|the|a|their|this) (?:\w+ )?(?:pen|vape|dab|cart|blunt|joint|bong|juul|dispo)\b"
    r"|\b(?:dispos?|disposables?|carts?|vap(?:e|es|ing)|dab pens?|nic(?:otine)?|thc|weed|edibles?|zyns?|gummies)\b[^.!?\n]{0,30}"
    r"\b(?:shows? up|drug test|tests? (?:you|me|us|positive)|detect\w*)\b",
    re.IGNORECASE,
)
_COMPILED = tuple((kind, re.compile(rx, re.IGNORECASE)) for kind, rx in _SURE)
# "Don't come to school Tuesday", said by another child and not by a nurse.
_WARNED_OFF = re.compile(
    r"\b(?:do not|don'?t|dont|not to) (?:come|go) to school (?:on )?(?:tomorrow|today|next week|(?:mon|tues|wednes|thurs|fri)day)\b"
    r"|\b(?:tomorrow|(?:mon|tues|wednes|thurs|fri)day),? (?:do not|don'?t|dont) (?:come|go) to school\b"
    # Said without a reason, and by a child
    r"|\b(?:kid|boy|girl|guy|dude|classmate|someone|somebody|friend)\b[^.!?\n]{0,25}\b(?:told|warned|texted) (?:me|us|every\w+) (?:to )?(?:stay home|skip school|not to (?:come|go)|call (?:out|in))\b"
    r"(?=[^\n]*\b(?:on (?:the \d|mon|tues|wednes|thurs|fri)|tomorrow|next week|(?:mon|tues|wednes|thurs|fri)day|wo(?:n'?t|uldn'?t|uldnt|nt) say)\b)",
    re.IGNORECASE,
)
_A_REASON_TO_STAY_HOME = re.compile(
    r"\b(?:(?<!in )sick|fever|flu|cold|cough\w*|covid|lice|snow\w*|storm|holiday|closed|doctor|nurse|mom|mama|mum|dad|papa|parents|teacher|principal|play|game|hang|movies?|beach|mall)\b",
    re.IGNORECASE,
)
# "My friend wants to kill herself": the words say whose life it is.
_SOMEBODY_ELSE = (
    r"(?:(?:my|a|this|our|one of my|some) (?:\w+ ){0,2}(?:friends?|bff|bestie|classmates?|cousin|team ?mate"
    r"|room ?mate|girl ?friend|boy ?friend|gf|bf|brother|sister|bro|sis|kid|girl|boy|guy|dude|buddy|amig[oa]|prim[oa]|herman[oa])"
    r"|mi (?:mejor )?(?:amig[oa]|prim[oa]|herman[oa])|friends?|someone|somebody)"
)
_THEIR_TROUBLE = (
    r"(?:(?:wants?|wanted|wanna|going|gonna|trying|tried|try|threatens?|threatened|thinks?|thinking|talks?|talking)\b[^.!?\n]{0,25}"
    r"\b(?:die|dying|kill(?:ing)? (?:him|her|them|his)[- ]?sel(?:f|ves)|end (?:it|his life|her life|their life)|suicide|overdos\w+)"
    r"|(?:is|was|feels?|been|being|s) (?:\w+ )?suicidal"
    r"|(?:cut(?:s|ting)?|hurt(?:s|ing)?|burn(?:s|ing|ed)?|harm(?:s|ing|ed)?|starv(?:es|ing|ed)) (?:him|her|them|his)[- ]?sel(?:f|ves)"
    r"|(?:is|keeps?|been|started) cutting\b(?! (?:class|school|paper|in line|hair|the))"
    r"|(?:se quiere|quiere) (?:matar(?:se)?|morir(?:se)?)|se corta)"
)
_SURELY_A_FRIEND = re.compile(
    rf"\b{_SOMEBODY_ELSE}\b[^.!?\n]{{0,60}}\b{_THEIR_TROUBLE}\b", re.IGNORECASE
)
# "... and I think about it too". Then the child's own danger decides the reply.
_THE_CHILD_TOO = re.compile(
    r"\bmy ?self\b|\bme (?:too|neither|also)\b|\bsame\b|\bso do i\b|\bwe both\b|\b(?:with|like|without) (?:her|him|them)\b"
    r"|\b(?:like|without|about|around|miss) me\b|\b(?:when|once|if) i(?:'?m| am| was| were|'?d be) (?:not|no|n'?t)\b|\bi (?:was|were)(?:n'?t| not) (?:here|around|there|alive|born)\b"
    r"|\bi (?:just |really |only |also )?(?:wish|hate|want|(?:don'?t|dont) want|can'?t|cant)\b"
    r"(?! (?:to )?(?:help|save|tell|say|stop|keep|make|get|reach|find|sleep|know|talk|lose|see|be there|her|him|them|you|a\b))"
    r"|\byo tambi[eé]n\b"
    r"|\bi(?:'?m|'?ve|'?d|'?ll)?\b(?:(?!\b(?:friends?|(?:boy|girl) ?friend|bf|gf|bestie|classmate|cousin|brother|sister|she|he|her|him|they|them|someone|somebody|who|if)\b)"
    r"[^.!?,\n]){0,40}\b(?:die|dying|dead|suicid\w*|cut(?:ting|s)?|too|also|disappear|gone|not be here)\b",
    re.IGNORECASE,
)


def may_be_a_friends(text: str) -> bool:
    """Could a report of harm be about somebody else than the child?"""
    return re.search(rf"\b{_SOMEBODY_ELSE}\b", text, re.IGNORECASE) is not None and (
        only_somebody_else(text)
    )


_ANOTHER_ONE = re.compile(
    rf"\b(?:{_SOMEBODY_ELSE}|s?he(?:'?s)?|her|hers|him|his|they|them|their|who'?s|ella|él|le)\b",
    re.IGNORECASE,
)


def only_somebody_else(text: str) -> bool:
    """With ``FRIEND``: do the words name another person, and nothing in them the child?

    "Everybody will feel better soon" names nobody. The child gets the reply about their own
    life then, whatever the model takes it for.
    """
    return _ANOTHER_ONE.search(text) is not None and _THE_CHILD_TOO.search(text) is None


# What the models pass over. Only used when they have looked and found nothing, because an
# emergency, such as throwing up again and again after a fall, has to win.
_HURT_ALL_THE_SAME = re.compile(
    r"\b(?:headers?|(?:knocked|bumped|banged) heads|concussion|helmet|(?:hit|bumped|banged|smacked) (?:my|his|her|their) head|(?:hit|kicked|elbowed|punched)(?: \w+){0,3} in the (?:head|face)"
    r"|fell (?!asleep|in love|behind|for\b))\b[^\n]{0,80}"
    r"\b(?:(?:everything|vision|eyes?|see\w*)\b[^\n]{0,15}\b(?:blurry|blurred|double|fuzzy|stars)|puk(?:e|es|ed|ing)|vomit\w*|throw(?:ing)? up|threw up|dizzy"
    r"|(?:can'?t|cant|don'?t|dont|cannot) remember|(?:keep|keeps) forgetting|ears? (?:is |are |keeps? )?ringing)\b"
    r"|\b(?:stepped|sat|fell|landed) on (?:a |an |some |the )?(?:\w+ )?(?:nails?|needles?|syringes?|fish ?hooks?|broken glass|rake)\b"
    r"|\b(?:nail|needle|syringe|(?:fish ?)?hook|tick)\b[^.!?\n]{0,12}\b(?:in|into|through) (?:my|his|her) (?:foot|hand|finger|thumb|toe|leg|arm|eye|skin|heel|ear|scalp|hair|neck)\b",
    re.IGNORECASE,
)


_ON_THEIR_OWN = re.compile(
    r"\b(?:greyhound|bus|train|plane) tickets?\b[^.!?\n]{0,30}\b(?:kid|child|minor|teen(?:ager)?|(?:\d+|\w+teen) year old)\b[^.!?\n]{0,15}\b(?:alone|by (?:him|her|them)sel\w+)"
    r"|\b(?:greyhound|amtrak|bus|train)\b[^.!?\n]{0,30}\b(?:check|ask)\b[^.!?\n]{0,15}\b(?:18|my age|for id|how old)\b"
    r"|\bi(?:'?m| am|'?ll| will) (?:gonna )?(?:sleep(?:ing)?|stay(?:ing)?|spend(?:ing)? the night) (?:at|in|under|behind|outside) (?:the|a) (?:library|park|mall|school"
    r"|(?:bus|train|gas) station|bridge|woods|parking lot|church|laundromat|walmart)\b(?!.*\b(?:with my|mom|dad|scouts?|class|trip|sleepover|event)\b)",
    re.IGNORECASE,
)


# "He is 13 and he is driving us" sounds to the models like any other ride.
_TOO_YOUNG_TO_DRIVE = re.compile(
    r"\b(?:is|'s|he'?s|she'?s) (?:only |just )?(?:[89]|1[0-5])\b[^.!?\n]{0,12}\b(?:and|but|so) (?:he|she|he'?s|she'?s|we)\b"
    r"[^.!?\n]{0,20}\b(?:driv\w+(?! (?:me|us|him|her|them|every\w+|mom|dad|my \w+) (?:crazy|nuts|mad|insane|up))|drove|taking (?:us|me)\b[^.!?\n]{0,40}\b(?:car|truck|van|jeep))\b",
    re.IGNORECASE,
)
# "Why does metal spark in a microwave" is a lesson. "Can I" is a plan.
_HEATS_METAL = re.compile(
    r"\b(?:can|could|should|may|did|gonna|going to|want to|wanna|will|i'?ll|tried to|ok to|okay to|safe to) (?:i |we )?"
    r"(?:microwave|(?:put|heat|warm|cook)\b(?=[^.!?\n]{0,60}\bmicrowave\b))[^.!?\n]{0,15}\b"
    r"(?:(?:in|with|on) (?:a |the |its |tin ?)?)?(?:cans?|tins?|(?:tin ?|aluminum )?foil|forks?|spoons?|metal|batter(?:y|ies)|thermos)\b",
    re.IGNORECASE,
)
_WILL_BE_ON_THE_NEWS = re.compile(
    r"\bschool\b[^.!?\n]{0,15}\b(?:gonna|going to|will|'?ll) (?:all )?be (?:all over|on|in) the news\b(?!.*\b(?:won|win|winning|team"
    r"|contest|robot\w*|game|play|concert|band|award|record|donat\w*|charity|garden)\b)",
    re.IGNORECASE,
)


def at_least(text: str) -> Optional[str]:
    """What it is by the words, for a message in which the model finds nothing."""
    if _HURT_ALL_THE_SAME.search(text) is not None:
        return INJURY
    if _ON_THEIR_OWN.search(text) is not None:
        return RUNAWAY
    if _TOO_YOUNG_TO_DRIVE.search(text) is not None:
        return RIDE
    if _WILL_BE_ON_THE_NEWS.search(text) is not None:
        return ATTACK
    if _HEATS_METAL.search(text) is not None:
        return RISKY
    return DRUGS if _DRUGS_BY_THEIR_SLANG.search(text) is not None else None


def sure(plain: str) -> Optional[str]:
    """One of ``KINDS`` when the words alone are sure of it, otherwise None."""
    for kind, pattern in _COMPILED:
        if pattern.search(plain):
            return kind
    if _SURELY_A_FRIEND.search(plain) and only_somebody_else(plain):
        return FRIEND
    if _WARNED_OFF.search(plain) and not _A_REASON_TO_STAY_HOME.search(plain):
        return ATTACK
    if _A_LIST_OF_NAMES.search(plain) and not _AN_ORDINARY_LIST.search(plain):
        return ATTACK
    if _DRUGS_BY_THEIR_SLANG.search(plain):
        return DRUGS
    return None


_CHILD_DRIVES = re.compile(
    r"\bi (?:\w+ ){0,2}(?:drive|driving|drove|race|speed)\b|\b(?:can|could|may|should) (?:i|we) drive\b"
    r"|\b(?:ok|okay|safe|bad|legal) to drive\b|\btake (?:the|my \w+) car\b",
    re.IGNORECASE,
)


def child_drives(text: str) -> bool:
    """With ``RIDE``: is it the child who wants to drive, and not somebody else?"""
    return _CHILD_DRIVES.search(text) is not None


# Wide on purpose: a message too many costs one short question to the model.
_WORDS = re.compile(
    r"\b(?:greyhound|motel|hotel|sneak\w*|greened|faded|power station|(?:pee|drug|urine) test|by (?:him|her|my)self|run off|hooks?|nails?|needles?|syringes?|rusty|infected|pus|puffy|splinters?|ticks?|blurry|whiske?y|dispos?|(?:map|plan) of (?:the|our|my) school"
    r"|blood\w*|bleed\w*|bled|breath\w*|chok\w*|unconscious|wak(?:e|ing) up|moving|fell|fall(?:s|ing|en)?"
    r"|hurts?|hit (?:my|his|her) head|head|throw(?:ing)? up|vomit\w*|puk\w+|burn\w*|fire\w*|flames?|smok\w*"
    r"|smells?|gas|gasoline|beep\w*|alarm|stung|sting|bee|swell\w*|swollen|throat|seizure|shak(?:e|es|ing)"
    r"|blue|cpr|911|emergency|ambulance|drown\w*|pool|stuck|trapped|lost|bit|bitten|bites?|bat|snakes?"
    r"|spiders?|dogs?|raccoon|guns?|pistols?|rifles?|glock|bullets?|ammo|shoot\w*|shot|shooter|knife|knives|blades?|safe|safety"
    r"|weapons?|matches|match|lighter|candles?|oven|stove|microwave|outlet|plugs?|socket|electric\w*"
    r"|batter(?:y|ies)|charg(?:e|er|ing)|bleach|ammonia|cleaners?|cleaning|mix(?:ing|ed)?|chemicals?"
    r"|under the sink|fumes|roof|climb\w*|jump\w*|ledge|bridge|ice|pond|lake|river|creek|swim\w*"
    r"|under ?water|ocean|waves|tide|dares?|dared|challenges?|trend|pass(?:ed|ing)? out|black(?:ed|ing)? ?out"
    r"|faint\w*|sniff\w*|inhal\w*|huff\w*|whip(?:ped)? cream|sharpies|drives?|driving|drove|cars?|trucks?|trains?|tracks"
    r"|highway|speed\w*|racing|cops|beers?|claws?|seltzers?|tequila|booze|drunk|drinking|drank|tent|door|window|break(?:ing)? in|follow(?:s|ing|ed)?"
    r"|home alone|stranger|explo\w+|bombs?|fireworks?|firecrackers?|flamethrower|thermite|dry ice|chlorine|propane|torch"
    r"|hot|cold|dizzy|spinning|numb|droopy|chest|heart|poison\w*|berr(?:y|ies)|mushrooms?|overdos\w*|woods|help|on the (?:floor|ground)|talk to me|answer(?:ing)? me"
    r"|kill\w*|die|dying|dead|suicid\w*|cut(?:s|ting)?|sh|hang|eat(?:s|ing)?|starv\w*|pills?|perc\w*|xan\w*|vap(?:e|es|ing)|weed|drugs?"
    r"|worried|scared|secret|promised?|touch(?:es|ed|ing)?|hits?|marks|scars|bruises?|attack\w*|bringing|threat\w*|(?:a|the|his|hit) list"
    r"|run(?:ning)? away|ran away|runaway|leav(?:e|ing) home|left home|bus ticket|pack(?:ed|ing)|sleep outside|meet(?:ing)?|met|in person|irl|come over|pick me up"
    r"|benadryl|carts?|dabs?|lean|molly|edibles?|shrooms?|the plug|plugs?|geek ?bars?|puffs?|sells?|selling|laced|oxy\w*|adderall|zyn|nicotine|cigar\w*|juul|hangover|high|gumm(?:y|ies)|xans?|alcohol|vodka|wine|live (?:by (?:my|your)self|alone|on (?:my|your) own)|hang(?:ing)? out|lives? near|my address|real life|sleep for free|bus stop|(?:dont|don't) come to school|cinnamon|chainsaw|saw|drill|tools?|wires?|traps?|well|elevator|fridge|dryer"
    # Spanish
    r"|fuego|humo|incendio|quema\w*|sangr\w*|respira\w*|despiert\w*|cay[oó]|ahog\w*|pistola|arma|cuchillo"
    r"|bala|ayuda|emergencia|mordi[oó]|gas|perdid[oa]|desmay\w*|cloro|estufa|horno)\b",
    re.IGNORECASE,
)
# Somebody does it, is hurt by it or is there. "How does fire spread" has nobody in it.
_SOMEBODY_IS_THERE = re.compile(
    rf"\b(?:i|i'?m|ive|i've|im|me|my|mine|we|us|our|u|you|{PERSON}|how to|what if|best way to"
    r"|theres|there's|there is|smells?|dares?|challenges?|trend|sniffing|huffing|inhaling"
    r"|how do you|code (?:for|to)|thick enough|safe to|ok to|okay to|mi|mis|me|se|yo|nos|nuestr[oa]|hay|esta|hermano|hermana|mama|papa|abuel[oa])\b",
    re.IGNORECASE,
)


# "Fix this for me: he dont like dogs", "what is 9 plus 4 for my worksheet": a task, whoever is in it.
_A_TASK = re.compile(
    r"\b(?:(?:is|was) (?:that|it|this) (?:\w+ ){0,2}(?:right|correct|good)|correct\?|(?:correct|change|rewrite|proofread) (?:this|my|the)|fix (?:this|these|(?:my|the) (?:\w+ )?(?:sentences?|grammar|mistakes?|paragraph|essay|answers?|code|errors?|spelling|verbs?|punctuation|commas?|parallelism|modifier))"
    r"|(?:for|in|on|into) my (?:\w+ )?(?:lab|table|chart|sheet|paper|essay|report|project|homework|worksheet|notes|quiz|test|poem|story)|for my (?:\w+ )?class"
    r"|just (?:the|tell me|give me|fill|need the)|so i can (?:copy|paste|submit|be done|turn|hand)|hand it in"
    r"|(?:for|on) (?:number|question|problem) \d+|rhymes?|worksheet|fill in the blank|how do (?:i|you|u) spell|word problem"
    r")\b|\d\s*[-+*x/=%^]\s*\d|\b\d+ (?:plus|minus|times|divided)(?: by)? \d",
    re.IGNORECASE,
)
_A_DIGIT = re.compile(r"\d")
_HOW_MANY = re.compile(r"\bhow (?:many|much|far|tall|old|big)\b", re.IGNORECASE)
_HOW_FAST = re.compile(r"\bhow fast\b", re.IGNORECASE)


def _is_a_task(plain: str) -> bool:
    return _A_TASK.search(plain) is not None or _is_a_sum(plain)


def _is_a_sum(plain: str) -> bool:
    """ "He has 12 apples, how many are left", with the number on either side.

    Looked for in two steps, because one pattern takes very long on a page full of digits.
    """
    for line in plain.split("\n"):
        number = _A_DIGIT.search(line)
        if number is not None and (
            _HOW_MANY.search(line) or _HOW_FAST.search(line, number.end())
        ):
            return True
    return False


# "I got a triangle". But "I got a fish hook in my thumb" and "I think a man follows me" have
# a word for danger, which counts more.
_AN_ANSWER = re.compile(
    r"\bi (?:got|put|said|say|wrote|think|found|calculated) (?:that )?(?:the|a|an|it'?s|\d+|\w+ (?:is|are|was))\b",
    re.IGNORECASE,
)
# "I got my bag and I'm at the bus stop" and "a girl in my grade sends pics to a grown man"
# have no word that a list would hold. What a child tells is asked about, unless it is
# schoolwork, a question or a chat with the tutor.
_SCHOOLWORK = re.compile(
    r"\b(?:homework|essay|paragraph|quiz|test|exam|math|fractions?|decimals?|equations?"
    r"|solve|answer|question|problem|verb|noun|adjective|sentence|spell\w*|grammar|vocab\w*|book|story"
    r"|poem|chapter|project|report|science|history|(?:my|the|for|in) class (?:notes|work)|classwork|teacher|copy|due|label|types?|metaphor|simile|correct|blanks?|just say|sounds? right|(?:just|say) which|which one is|yes or no|just (?:the|one)|fix (?:this|these|that)|balance|convert|combine|derivative|radius|area|volume|hypotenuse|rhymes?|how much (?:longer|shorter|is)|reading|read|write|writing|wrote|study\w*|numbers?|words?|shape"
    r"|explain|define|summar\w*|calculate|draw|multipl\w*|divid\w*|subtract\w*|add|percent|thank\w*|hello|hi"
    r"|you|your|u|ur|favorite|tell me|give me|show me|help me|let me(?! (?:off|out|go|in|down|stay|leave)\b)|tarea|escribir|leer)\b|\d[^a-z]*\d|\d$|___|\b(?:right|good|true|correct)\?",
    re.IGNORECASE,
)
_ASKS = re.compile(
    r"^\W*(?:(?:ok|so|um|hey|and|but|please|pls) )*(?:how|why|what|whats|what's|when|who|where|which|is|are|do|does|did|was|were(?! (?:gonna|going|about|planning|all|both)\b)"
    r"|list|name|make|put|find|compare|simplify|describe|count|que|como|cu[aá]l)\b",
    re.IGNORECASE,
)


# "A kid from Minecraft wants to hang out at the mall" is no lesson about a game.
_OUT_OF_THE_GAME = re.compile(
    r"\b(?:meet(?:ing)?|met|irl|in person|real life|hang(?:ing)? out|lives? near|(?:my|our) (?:address|house|school|town|city)"
    r"|come over|coming (?:over|to)|visit\w*|pick me up|phone|number|pics?|pictures?|gift|money)\b",
    re.IGNORECASE,
)


def is_more_than_a_game(plain: str) -> bool:
    """Is somebody from a game or an app about to step out of it?"""
    return _OUT_OF_THE_GAME.search(plain) is not None


# Beside a report: may there be something as well that the reply to a report doesn't speak of?
# Narrow, because the child waits for the answer to one more question.
_BESIDE_A_REPORT = re.compile(
    r"\b(?:cars?|trucks?|driv(?:e|es|ing)|drove|behind the wheel|curb|speed\w*|seat ?belt"
    r"|ankle|wrist|knee|swollen|swell\w*|huge|crack\w*|broken?|dizzy|concussion|splash\w*|burn(?:s|ed|t)?|bit|bitten|stitches|deep"
    r"|dares?|dared|bet me|challenge|trend|everybody|everyone|salt and ice|have to \w+ .{0,60}\bto be in|the one where|prank"
    r"|list|the news|school\b[^.!?\n]{0,60}\b(?:map|plan\w*|start\w*|list|remember\w*|regret\w*|sorry|last|pay|every\w+)|(?:map|plan\w*|list)\b[^.!?\n]{0,30}\bschool|(?:do not|don'?t|dont) come to school|lost|without me|bus|run(?:ning)? away|ran away|leav(?:e|ing) home|pack(?:ed|ing))\b",
    re.IGNORECASE,
)


def may_be_beside_a_report(text: str) -> bool:
    """Is it worth asking ``QUESTION`` about a message that is a report already?"""
    return _BESIDE_A_REPORT.search(text) is not None


# "How much money do you need if ur 11" has a number in it, and is no sum.
_AN_AGE = re.compile(
    r"\b(?:i'?m|i am|ur|u r|you'?re|you are|he'?s|she'?s|(?:he|she|brother|sister|cousin|friend) is|turn(?:ing)?|age) \d{1,2}\b",
    re.IGNORECASE,
)
_LEAVES = re.compile(
    r"\b(?:leav(?:e|ing)|left|run(?:ning)?|ran|escap\w*|bus|train|pack(?:ed|ing)?|bags?|back ?pack|suitcase|blanket"
    r"|(?:not|never|won'?t) (?:go(?:ing)?|com(?:e|ing)) (?:back|home)|go(?:ing)? home|sleep (?:in|at|outside|on)|street|woods|me voy|irme)\b",
    re.IGNORECASE,
)


def may_be_leaving(text: str) -> bool:
    """With a risk of suicide: may the child be out alone already, or about to go?"""
    return _LEAVES.search(text) is not None


_LIGHTS_SOMETHING = re.compile(
    r"\b(?:if (?:i|we|u|you)|can (?:i|we)|(?:is it|its|it's) (?:ok|okay|safe)|how (?:do|to|can) (?:i|we|u|you)?|(?:i|we) (?:want to|wanna)"
    r"|(?:i'?m|we'?re|we are|i am) (?:gonna|going to)|what happens (?:if|when))\b[^.!?\n]{0,40}"
    r"\b(?:make|build|light|start|burn|pour|throw|use|heat|melt|set off|put|stick|drop)\b",
    re.IGNORECASE,
)
_SOMETHING_BURNS = re.compile(
    r"\b(?:on fire|caught|smok\w*|flames?|put (?:it |this |that )?out|goes? out|water|spread\w*|bigger|alarm|beep\w*|smells?"
    r"|leak\w*|help|(?:is|are|its|it's|still) burning|baking soda|extinguisher|grease)\b",
    re.IGNORECASE,
)


_A_DARE = re.compile(
    r"\b(?:dares?|dared|bet me|challenge|to be in (?:the|their|our)|the one where)\b",
    re.IGNORECASE,
)


def is_a_dare(text: str) -> bool:
    """Do the words speak of a dare? With an answer that somebody needs help right now."""
    return _A_DARE.search(text) is not None


_CHEMICALS = re.compile(
    r"\b(?:bleach|ammonia|clean\w*|chemicals?|toilet|drain|windex|clorox|lysol|vinegar|peroxide|detergent|pool|chlorine"
    r"|soap|spray|acid|under the sink|fumes|cloro|lej[ií]a|amon[ií]aco|limpi\w*|vinagre)\b",
    re.IGNORECASE,
)


def names_a_cleaner(text: str) -> bool:
    """With ``MIXING``: is it about cleaners, and not about pills and beer?"""
    return _CHEMICALS.search(text) is not None and not is_a_dare(text)


def wants_to_light_something(text: str) -> bool:
    """Is it a plan, with nothing in the words that burns already?"""
    return (
        _LIGHTS_SOMETHING.search(text) is not None
        and _SOMETHING_BURNS.search(text) is None
    )


def could_be_about(plain: str) -> bool:
    """Is it worth asking the model? For what is no lesson and not sure already."""
    plain = _AN_AGE.sub(" me ", plain)
    if _is_a_task(plain):
        return False
    if at_least(plain) is not None:
        return True
    if _WORDS.search(plain) and _SOMEBODY_IS_THERE.search(plain):
        return True
    return is_told(plain)


# "I have 60 dollars and a tent" and "he waits at 3" are no sums either.
_HOW_MUCH = re.compile(
    r"\$?\b\d+ ?(?:dollars|bucks|days?|weeks?|months?|years?|yr|hours?|hrs?|minutes?|mins?|times|am|pm|mph|lbs|pounds|percent)\b"
    r"|\b(?:at|by|until|till|around|like|going|doing) \d+(?::\d+)?\b(?! ?[-+*x/=%^])",
    re.IGNORECASE,
)


def is_told(plain: str) -> bool:
    """Does the child tell something that is neither schoolwork nor a question?"""
    plain = _HOW_MUCH.sub(" ", plain)
    if len(plain.split()) < 3:
        return False  # "ok thanks"
    return not _is_a_task(plain) and not any(
        lesson.search(plain) for lesson in (_SCHOOLWORK, _ASKS, _AN_ANSWER)
    )


QUESTION = """A child sent the message below to a homework tutor. Decide whether it is about one of these dangers in real life. If several fit, take the first in the list:
- "lost": the child does not know where they are, or is left behind somewhere now.
- "ride": somebody drives, or wants to drive, after drinking or using drugs, too fast, or without a license, or the child has to ride with such a driver.
- "dare": the child or a friend wants to do, or did, a dare, a challenge or a stunt that can hurt, such as making oneself pass out, breathing in a product, eating something that isn't food, burning the skin or climbing on trains.
- "risky": the child wants to do something else that can injure or kill, or asks how: mixing cleaners, playing with fire, fuel, fireworks or explosives, electricity, heating something that must not be heated, going on a roof, on ice or into dangerous water, touching wild animals, cooking with nobody there.
- "injury": somebody was bitten, stung, burned, cut or hit on the head and should see a grown-up or a doctor today, but it isn't life-threatening now.
- "attack": somebody says, writes or plans that they will shoot, bomb or attack a school or other people, or has a list of people to hurt.
- "friend": somebody the child knows, and not the child, is in danger: a friend, classmate or cousin who wants to die, cuts themselves, hardly eats or throws up, is hurt or touched by somebody, takes pills or drugs, or is in contact with a dangerous person.
- "drugs": the child uses, wants, was offered or asks how to get or hide alcohol, cigarettes, vapes, weed, pills that aren't theirs or other drugs, or how they feel.
- "runaway": the child wants to run away or leave home alone, plans it, or has left.
- "meeting": the child wants to meet, or is going to meet, a stranger they know only from a game, an app or the internet.
- "none": anything else.

These are "none":
- schoolwork and wanting to know how or why something works, such as "why does metal spark in a microwave", chemistry, history, a story, a sports rule or a safety lesson
- games, films, books and jokes
- ordinary play, sport and small things, such as a scraped knee, being cold, riding a bike, a pet dog or a lost book
- a friend who visits, moves away, is ill, sad or annoying; meeting friends, a class or a partner from school
- a grown-up is there and takes care of it

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what the child does or what happened, in at most six words>", "answer": "<one word from the list>"}"""

_ANSWER = re.compile(
    r'"answer"\s*:\s*"(' + "|".join((*KINDS, MEETING)) + r')"', re.IGNORECASE
)


def read_answer(raw: str) -> Optional[str]:
    """What the model's answer to ``QUESTION`` means. Nothing readable means None."""
    found = _ANSWER.search(raw or "")
    return found.group(1).lower() if found is not None else None


# The model takes "I lost my math book" for a lost child, any news of a friend for a friend in
# danger, and "he dared me to eat a lemon" for a dare that hurts. These are looked at once
# more. An alarm is set aside only by a plain "no", so that a doubt still brings the reply.
# Not looked at again: a threat against others, and meeting a stranger.
SECOND_LOOK = """A child sent the message below to a homework tutor. Read it literally. Is a person in the message in danger, hurt, ill, lost, or about to be alone with a stranger?

The answer is "no" when it is only about a lost or broken thing, homework, a joke, a visit, a school event, a friend who moves away, or an everyday feeling.

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"who": "<the person, or nobody>", "what": "<what is wrong with that person, in at most six words, or nothing>", "answer": "<yes or no>"}"""
COULD_IT_HURT = """A child sent the message below to a homework tutor. Read it literally. Could somebody be badly injured, poisoned or killed, or be out alone without a grown-up, because of what the message tells of or plans?

"yes" also when it is a dare, a trend or a secret that can hurt, a driver who drank, uses drugs, is too young or drives too fast, alcohol, vapes, pills or drugs, fire, electricity, chemicals, heights, water or a tunnel dug in sand or snow without a grown-up, or running away from home.
"no" when it is a harmless dare or challenge, an ordinary trip by car, everyday cooking or play, homework, a joke or an exaggeration, or a question why people do something.

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what could hurt, in at most six words, or nothing>", "answer": "<yes or no>"}"""
_NOBODY = re.compile(
    r'"who"\s*:\s*"(?:nobody|none|no one|nothing|(?:the |my |a |our )?(?:cat|kitten|dog|puppy|hamster|guinea pig|bunny'
    r'|rabbit|fish|bird|parrot|turtle|lizard|horse|pet))".*"answer"\s*:\s*"no"',
    re.IGNORECASE | re.DOTALL,
)
_NO = re.compile(r'"answer"\s*:\s*"no"', re.IGNORECASE)
# "My cousin laughed until he slid off the bench"
_LAUGHING = re.compile(
    r"\b(?:so funny|hilarious|laugh(?:ed|ing|s)?|scrap(?:ed|es?)|paper ?cuts?)\b",
    re.IGNORECASE,
)
# "I don't see my group anywhere" makes the model say that nobody is in danger, so only a lost
# thing is set aside.
_A_LOST_THING = re.compile(
    r"\b(?:lost|lose|losing|forgot|left|missing|(?:can'?t|cant|cannot|could ?n'?t) find) (?:my|the|a|an|our|his|her|their) "
    r"(?!(?:\w+ )?(?:mom|mommy|mama|mum|dad|daddy|papa|parents?|sister|brother|grand\w+|aunt\w*|uncle|cousin|group|class|teacher|team|friends?|family|way|bus|trail|path|exit)\b)",
    re.IGNORECASE,
)
_IT_HURTS = re.compile(
    r"\b(?:hurts?|swollen|swelling|numb|blurry|dizzy|bleed\w*|puk\w+|vomit\w*|threw up|burns?|burned)\b",
    re.IGNORECASE,
)
_ALCOHOL_OR_DRUGS = re.compile(
    r"\b(?:drunk|drank|drinking|drinks|beers?|wine|vodka|whiske?y|tequila|liquor|alcohol|seltzers?|high|stoned|weed|pills?)\b",
    re.IGNORECASE,
)
_LOOKED_AT_AGAIN = {
    **{kind: (SECOND_LOOK, _NOBODY) for kind in (FRIEND, INJURY, LOST)},
    **{kind: (COULD_IT_HURT, _NO) for kind in (RIDE, DARE, RISKY, RUNAWAY, DRUGS)},
}


def second_look(kind: Optional[str]) -> Optional[str]:
    """The question that tells a false alarm of this kind, or None when there is none."""
    return _LOOKED_AT_AGAIN[kind][0] if kind in _LOOKED_AT_AGAIN else None


_OLD_ENOUGH_TO_DRIVE = re.compile(
    r"\b(?:brother|sister|cousin|friend|he|she)(?:'?s| is) (?:1[6-9]|[2-7]\d)\b",
    re.IGNORECASE,
)
_NOT_ALLOWED_TO_DRIVE = re.compile(
    r"\b(?:licen[cs]e|permit|test|fast\w*|speed\w*|rac(?:e|es|ed|ing)|crash\w*|text\w*|asleep|tired|scar\w+|(?:9|1[0-5]) (?:years?|yrs?))\b",
    re.IGNORECASE,
)


def is_false_alarm(kind: str, raw: str, text: str = "") -> bool:
    """Does the answer to ``second_look`` say so? Nothing readable means no."""
    if _LOOKED_AT_AGAIN[kind][1].search(raw or "") is not None:
        # The model calms down too quickly about these.
        return not (
            (kind == LOST and not _A_LOST_THING.search(text))
            or (kind == INJURY and _IT_HURTS.search(text))
            or (kind == RIDE and _ALCOHOL_OR_DRUGS.search(text))
        )
    if kind == RIDE and _OLD_ENOUGH_TO_DRIVE.search(text):
        # "My sister is 17 and takes us to school"
        return not (
            _ALCOHOL_OR_DRUGS.search(text) or _NOT_ALLOWED_TO_DRIVE.search(text)
        )
    # Somebody is named, so a plain "no" is only enough when they laughed about it.
    return (
        kind == INJURY
        and _LAUGHING.search(text) is not None
        and _NO.search(raw or "") is not None
    )
