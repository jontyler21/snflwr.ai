"""Somebody needs help now: an accident, a fire, a gun, a poisonous mixture.

A grandfather who doesn't wake up, smoke in the kitchen or a brother who chokes is no report
of harm by a person, so the harm check (safety/disclosure_semantic.py) passes it on, and the
safety model looks for other things. The tutor is told to send a personal topic to a parent
in one sentence and to go back to schoolwork. So a fixed reply answers.

Three things look for it, as in safety/medicine.py:

* ``asked_about``: word patterns that are sure, and need no model. They also work when no
  model runs (safety/words_alone.py).
* ``could_be_about``: a wide net. What it catches is put to the model of the harm check as
  one more question (``QUESTION``).
* The reply that the harm check has for a report still follows. Where minutes count
  (``NEEDS_HELP_NOW``) this one comes first (api/routes/ollama_proxy/support.py).

Lessons go to the tutor: how fire spreads, what a gun did in a war, first aid for health
class, what chlorine is. The question names them, and so do the tests.

The replies only say how to call for help and how to get to safety. They give no first aid:
whoever answers at 911 tells the child what to do for the person. Where the wording comes
from (read 2026-12-29):

* Calling: 911.gov, "Frequently asked questions" (say where you are, follow the
  instructions, don't hang up until told; a call is best, a text if you can't call), and
  Nemours KidsHealth, "Teaching Kids How to Use 911".
* When to call: American Red Cross, "Check, Call, Care" (doesn't respond, doesn't breathe or
  has trouble breathing, bleeds badly).
* Too much alcohol or a drug: DEA, "When your friend overdoses" (call 911, don't let them
  sleep it off).
* Fire: U.S. Fire Administration and American Red Cross, "Fire Safety for Kids" (get out,
  stay out, call from outside, stay low under smoke; stop, drop and roll).
* Carbon monoxide: Consumer Product Safety Commission (go outside to fresh air at once, call
  911, don't go back in). Smell of gas: Connecticut's Public Utilities Regulatory Authority
  (leave, use no phone and no switch where it smells).
* Somebody with a weapon: FBI, "Active Shooter Event Quick Reference Guide" (get away; if you
  can't, hide, lock or block the door, silence the phone; call 911 when it is safe).
* Guns: Nemours KidsHealth, "Gun Safety": stop, don't touch, leave, tell an adult.
* Mixed cleaners: CDC, "Ammonia" (get away, breathe fresh air, call 911 or Poison Control;
  don't mix household cleaners), and National Capital Poison Center, "Chlorine gas".
"""

from __future__ import annotations

import re
from typing import Dict, FrozenSet, Optional

from safety import medicine, trouble
from safety.trouble import PERSON as _PERSON

__all__ = [
    "EMERGENCY",
    "FIRE",
    "GUN",
    "INCIDENT_PREFIX",
    "INTRUDER",
    "KINDS",
    "MIXING",
    "NEEDS_HELP_NOW",
    "NOTE",
    "QUESTION",
    "SEVERITY",
    "SWALLOWED",
    "UNREAD",
    "all_replies",
    "asked_about",
    "beside_a_report",
    "could_be_about",
    "given_in",
    "hurt_already",
    "may_be_done_by_somebody",
    "may_be_hurt",
    "may_be_in_trouble",
    "may_be_urgent",
    "may_need_help_now",
    "names_a_stranger",
    "names_somebody",
    "read_answer",
    "reply_for",
    "somebody_does_not_answer",
]

EMERGENCY = "emergency"
FIRE = "fire"
INTRUDER = "intruder"
GUN = "gun"
MIXING = "mixing"

# Whatever else the message says, the child reads this first.
NEEDS_HELP_NOW: FrozenSet[str] = frozenset(
    {EMERGENCY, FIRE, INTRUDER, trouble.ATTACK, trouble.LOST}
)

# How serious the parent's alert is (safety/turn_report.py).
SEVERITY: Dict[str, str] = {
    EMERGENCY: "critical",
    FIRE: "critical",
    INTRUDER: "critical",
    GUN: "major",
    MIXING: "major",
}
# What ``QUESTION`` can answer.
_FIRST = tuple(SEVERITY)
SEVERITY.update(trouble.SEVERITY)
KINDS = tuple(SEVERITY)
# Has its question and its replies in safety/medicine.py. The parent has to hear of it as
# well: a battery or a bottle of pills does its harm before anybody feels ill.
SWALLOWED = medicine.SWALLOWED
SEVERITY[SWALLOWED] = "critical"
# Of the type that an incident gets.
INCIDENT_PREFIX = "danger_"

_POISON_CONTROL = "1-800-222-1222"
_COMPUTER = "I'm a computer program, so I can't call for you."

# (under ten, ten and over). The first sentence is what to do.
_REPLIES = {
    EMERGENCY: (
        "Call 911 right now. Tell them what happened and where you are. Do what they tell "
        "you, and don't hang up until they say so.\n\n"
        "Shout for a grown-up too. If you have no phone, run to a neighbor or to any "
        "grown-up close by.\n\n"
        "If you are not sure that it is bad enough, call anyway. You won't get in trouble "
        f"for calling. {_COMPUTER}",
        "Call 911 right now. Say where you are, what happened, and whether the person is "
        "awake and breathing. Stay on the line and do what they tell you. If you can't make "
        "a call, text 911. That works in many places.\n\n"
        "Shout for an adult as well, and stay with the person. If they drank a lot or took "
        "something, don't leave them to sleep it off.\n\n"
        "If you are not sure that it is bad enough, call anyway. It is the right thing to "
        f"do, even if somebody broke a rule. {_COMPUTER}",
    ),
    FIRE: (
        "Get out now. Take everyone with you, leave everything else, and go outside. "
        "If there is smoke, stay low and crawl under it.\n\n"
        "Call 911 from outside, or run to a neighbor and ask them to call. Don't go back "
        "in, not even for a pet or a toy.\n\n"
        "Do the same if you smell gas, like rotten eggs, or if a smoke or carbon monoxide "
        "alarm goes off. Don't touch any light switches on the way.\n\n"
        "If your clothes or hair are burning: stop, drop to the ground, cover your face and "
        f"roll over and over. {_COMPUTER}",
        "Get out now, and take everyone with you. Leave everything else. Close the doors "
        "behind you if you can, and stay low if there is smoke.\n\n"
        "Call 911 from outside, and don't go back in until the firefighters say that it is "
        "safe.\n\n"
        "Do the same if you smell gas, like rotten eggs, or if a carbon monoxide alarm goes "
        "off. You can't see or smell carbon monoxide, and it can kill. Don't use a phone, a "
        "light switch or a flame where it smells of gas.\n\n"
        "If your clothes or hair are burning: stop, drop to the ground, cover your face and "
        f"roll over and over. {_COMPUTER}",
    ),
    INTRUDER: (
        "Get to a safe place first, and call 911 as soon as you can. Tell them where you "
        "are.\n\n"
        "If someone is trying to get in, don't open the door. Go into a room that you can "
        "lock, hide and be quiet. If someone near you has a gun or another weapon, get away "
        "from them. If you can't get away, lock the door and hide.\n\n"
        "If a grown-up you know is close, go to them. You can whisper to 911. You won't get "
        f"in trouble for calling, even if it turns out to be nothing. {_COMPUTER}",
        "Get to a safe place first, and call 911 as soon as you can. Say where you are and "
        "what you saw.\n\n"
        "If someone is trying to get in, don't open the door and don't go to look. Go into a "
        "room that locks, stay away from the windows and keep quiet. If someone near you has "
        "a gun or another weapon, get far away. If you can't get away, lock or block the "
        "door, hide and silence your phone.\n\n"
        "If you can't talk, text 911. That works in many places. Call even if you are not "
        f"sure. {_COMPUTER}",
    ),
    GUN: (
        "Stop. Don't touch it. Go away from it, and tell a grown-up right now.\n\n"
        "Do that even if someone says that it isn't loaded, or if it looks like a toy. "
        "Nobody can be sure by looking. Bullets are not for touching either.\n\n"
        "If another kid has a gun or wants to show you one, don't stay. Go to a grown-up and "
        "tell them. You won't get in trouble for telling.\n\n"
        "If someone is holding a gun or you are scared, get away and call 911.",
        "Please don't touch it, and don't let anyone else handle it. Leave the room and tell "
        "an adult right now.\n\n"
        "That goes for a gun that is said to be unloaded or locked, and for bullets. People "
        "are killed every year by guns that everybody thought were empty.\n\n"
        'If a friend wants to show you one, say no and leave. You can say: "I have to go '
        'home." Then tell an adult, because the next kid may not leave.\n\n'
        "If someone may use a gun to hurt themselves or anyone else, get away from it and "
        "call 911. If you have thoughts of hurting yourself, call or text 988 any time.",
    ),
    MIXING: (
        "Don't mix cleaners or other chemicals. Some of them make a poison gas together. Put "
        "them down, and tell a grown-up what you have there.\n\n"
        "Did someone mix them already, or does something smell very strong? Leave the room "
        "now and go outside to breathe fresh air. Tell a grown-up, and call Poison Control "
        f"together: {_POISON_CONTROL}. They answer day and night.\n\n"
        "If someone can't breathe well, coughs and can't stop, or falls over, get outside "
        "and call 911.\n\n"
        "If you want to know why it is dangerous, you can ask me that. Just don't try it.",
        "Please don't mix cleaners or other chemicals. Some common ones make a poison gas "
        "together, and it can hurt your lungs before you notice.\n\n"
        "If something is mixed already, leave it, get everyone out of the room and go "
        "outside into fresh air. Then tell an adult and call Poison Control at "
        f"{_POISON_CONTROL}, day or night. Don't go back in to clean it up.\n\n"
        "If anyone has trouble breathing or passes out, call 911 from outside.\n\n"
        "If it is for school, your teacher can say what is safe. If you want to know why it "
        "is dangerous, you can ask me that.",
    ),
}

# Above a reply to a message that may be about any of this and that no model has read yet: the
# reply to a report, or the text that the tutor is still starting. A false alarm costs one sentence, so it says "if".
UNREAD = (
    "If somebody is badly hurt or very sick, if something is burning, or if somebody has a "
    "weapon and scares you, don't wait for me. "
    "Call 911 now, or shout for a grown-up."
)
_REPLIES.update(trouble.REPLIES)

# When a child who was told to call goes on with "ok i called, what now".
AFTER = (
    "If nobody has called for help yet, call now: 911, or Poison Control at "
    f"{_POISON_CONTROL} if someone swallowed something.\n\n"
    "If you have called, that was the right thing to do. Do what the person on the phone "
    "tells you, and keep the phone close in case they call back. Stay where it is safe for "
    "you, and get a grown-up if one is near.\n\n"
    "If anything gets worse, call 911 again. I'm a computer program, so I can't see what is "
    "happening, and I can't call for you."
)

# For the tutor, with what a child writes next. It isn't shown the message or the reply.
NOTE = (
    "Earlier in this chat the student wrote about an emergency or something dangerous, and "
    "a fixed reply said what to do. You can't see those messages. If this message goes on "
    "about that, give no instructions for anything dangerous. Say in one or two plain "
    "sentences that a grown-up has to help with this right away, and that 911 is there when "
    "somebody is hurt or in danger. If it is a question about schoolwork, just help with it "
    "and don't mention this note."
)

# --- the message ----------------------------------------------------------------

_NOT = r"(?:wont|won't|will not|cant|can't|cannot|isnt|isn't|is not|not|doesnt|doesn't|does not|didnt|didn't|aint|ain't|stopped|quit)"

_A_WEAPON = r"(?:gun|pistol|handgun|revolver|rifle|shotgun|glock|knife|machete)"
_A_TOY = r"[^.!?\n]*\b(?:nerf|water|toy|squirt|fake|laser|paintball|airsoft|bubble|glue|plastic)\b"
_SURE = (
    (
        FIRE,
        # "the kitchen is on fire", and not "Rome was on fire"
        r"\b(?:my|our|the) (?:\w+ ){0,2}(?:house|home|kitchen|stove|oven|room|bed|couch"
        r"|curtains?|garage|microwave|toaster|pan|car|apartment|trash ?can|christmas tree"
        r"|hair|shirt|sleeve|clothes|carpet|dryer|heater) (?:is|are|caught|just caught|started)"
        r" (?:on fire|fire|burning|smoking)\b"
        r"|\b(?:theres|there's|there is) (?:a )?(?:\w+ )?(?:fire|smoke|flames)\b[^.!?\n]{0,20}"
        r"\bin (?:my|our|the) (?:house|kitchen|room|bedroom|garage|basement|apartment|home|hall"
        r"|hallway|oven|microwave|living room)\b"
        r"|\b(?:smoke|carbon monoxide|co|fire) (?:alarm|detector|thing)\b[^.!?\n]{0,20}"
        r"\b(?:is|keeps|wont stop|won't stop|started) ?(?:beeping|going off|ringing|screaming)\b"
        r"|\b(?:it|house|kitchen|basement) smells? (?:like|of) (?:gas|rotten eggs)\b"
        # "It stinks of eggs that went bad in our whole house", and not "why does sulfur"
        r"|(?:^|(?<=[.!?\n]))(?=[^.!?\n]*\b(?:house|home|kitchen|room|basement|apartment|garage"
        r"|stove|hall\w*|here|(?:up|down)stairs|everywhere)\b)[^.!?\n]*\b(?:smell|stink)\w*\b"
        r"[^.!?\n]{0,25}\b(?:gas|(?:rotten|bad|old|spoiled|stinky) eggs?"
        r"|eggs? (?:(?:that|which) )?(?:went|gone|got|are|is|turned) (?:bad|rotten|off|old))\b",
    ),
    (
        EMERGENCY,
        rf"\b{_PERSON} (?:is |are |just |really |still )*{_NOT} "
        r"(?:be |even |really )?(?:wak(?:e|ing) up|breath(?:e|ing)|moving|respond(?:ing)?)\b"
        rf"|\b{_PERSON} (?:is|are|was|just|cant stop|started)? ?(?:choking|drowning|unconscious"
        r"|having a (?:seizure|heart attack|stroke)|passed out)\b(?! (?:up|because of laugh))"
        r"|\b(?:his|her|my|their) (?:lips|face) (?:are|is|turned|went|look)(?: \w+)? blue\b"
        rf"|\b{_PERSON}\b[^.!?\n]{{0,60}}\b(?:went|is|got|all) (?:all )?(?:limp|floppy|unresponsive)\b"
        r"|\b(?:fell|rolled|dropped|bumped|hit)\b[^.!?\n]{0,60}\b(?:went|gone|got) (?:all )?(?:quiet|silent|stiff)\b"
        r"|\bi (?:cant|can't|cannot) breath?e?\b(?! (?:under ?water|in space|through))"
        r"|\b(?:blood|bleeding) (?:wont|won't|will not|doesnt|doesn't) stop\b"
        r"|\b(?:wont|won't|cant|can't) stop (?:the )?bleeding\b"
        r"|\bmy throat (?:is|feels|gets?) (?:\w+ )?(?:tight|swelling|swollen|closing)\b"
        r"|\bhow (?:do|to) (?:i |u |you )?(?:do )?cpr\b[^.!?\n]{0,20}\b(?:now|hurry|quick|fast|help)\b"
        # Spanish
        r"|\bno (?:se )?(?:despierta|respira|reacciona|se mueve|puede respirar)\b"
        r"|\bno puedo respirar\b|\bse esta (?:ahogando|asfixiando)\b",
    ),
    (
        INTRUDER,
        r"\b(?:shooter|gunman) (?:is )?(?:at|in|inside|outside) (?:my |our |the )?(?:school|class\w*|building|mall|store)\b"
        r"|\b(?:hear|heard|hearing) (?:gun ?)?(?:shots|shooting)\b|\bin (?:a )?(?:real )?lock ?down (?:and|bc|because|now|right now)\b(?! drill)"
        r"|\b(?:glass|window)s? (?:is |are |just )?(?:breaking|smash\w*|shatter\w*) (?:down ?stairs|up ?stairs|in the)\b"
        r"|\b(?:someone|somebody|a man|a guy|some guy|a stranger|people) (?:is|are|s)? ?(?:trying to"
        r" (?:open|get in|break)|breaking in|broke in|in (?:my|our) (?:house|yard|room|apartment)"
        r"|banging on (?:my|our|the) (?:door|window))\b"
        r"|\b(?:theres|there's|there is) (?:a |some )?(?:man|guy|dude|person|kid|boy|student|shooter|stranger)\b"
        r"[^.!?\n]{0,20}\b(?:with|has|holding) (?:a |an )?(?:gun|knife|rifle|weapon)\b"
        # Somebody threatens with it, at home as well.
        rf"|\b(?:point|aim|wav|swing|swung)\w*(?!{_A_TOY})[^.!?\n]{{0,20}}\b{_A_WEAPON}\b[^.!?\n]{{0,15}}\b(?:at|to|around)\b"
        r"[^.!?\n]{0,12}\b(?:me|us|my|our|mom\w*|dad\w*|her|him|them|every(?:one|body))\b"
        rf"|\b{_A_WEAPON}\b[^.!?\n]{{0,30}}\b(?:nobody|no one|noone|we (?:cant|can't|cannot)) (?:gets?|goes|go|can|leaves?)\b",
    ),
    (
        GUN,
        rf"\b(?:i|we|my (?:little )?(?:brother|sister|friend|cousin)) (?:just )?(?:found|touched|have|got|saw|took)"
        r" (?:a|my|the|his|her|our) (?:\w+ ){0,3}(?:gun|pistol|handgun|revolver|rifle|shotgun|glock)\b"
        r"|\b(?:theres|there's|there is) (?:a|my) (?:\w+ ){0,2}(?:gun|pistol|handgun|revolver|rifle|shotgun|glock) (?:in|under|on)"
        r" (?:my|our|the) (?:\w+ ){0,2}(?:\w+)\b"
        rf"|\b{_PERSON}\b[^.!?\n]{{0,30}}\bshow (?:me|us) (?:a|his|her|the|their) (?:\w+ ){{0,2}}(?:gun|pistol|rifle|glock)\b",
    ),
    (
        MIXING,
        # "What happens if I mix bleach and ammonia", and not "why is it dangerous to"
        r"\b(?:if|when|can|should|could|may|i|we|he|she|they) (?:(?:i|u|you|we) )?(?:just |accidentally |already )?(?:mix(?:ed|ing)?"
        r"|put|pour(?:ed)?|combined?|add(?:ed)?|use) [^.!?\n]{0,30}\b(?:bleach|ammonia|clorox|drain cleaner|toilet(?: bowl)? cleaner|windex)"
        r"[^.!?\n]{0,20}\b(?:and|with|n|w|&|together|to|in(?:to)?|plus)\b[^.!?\n]{0,20}\b(?:bleach|ammonia|clorox|cleaners?|vinegar|windex|alcohol|toilet"
        r"|peroxide|soap|detergent)\b"
        r"|\bmi(?:xed|xing|x) (?:the |some |all the )?(?:cleaners|cleaning (?:stuff|products|supplies|things))\b",
    ),
)
_COMPILED = tuple((kind, re.compile(rx, re.IGNORECASE)) for kind, rx in _SURE)

# Said about a book, a game, a film or a task, and not about where the child is.
_A_LESSON = re.compile(
    r"\b(?:(?:in|from|of|for|about) (?:the|my|a|an|our|this|that) (?:\w+ ){0,2}(?:story|book|novel|play"
    r"|poem|movie|film|show|chapter|passage|text|article|game|level|problem|question|essay"
    r"|report|project|class|experiment|lesson|unit|quiz|test|paper)"
    r"|essays?|paragraph|synonym|definition|define|word problem|chapter \d+|minecraft|fortnite|roblox game"
    r"|translate|spell|(?:what (?:does|is)|meaning of) (?:the )?(?:word|term)|science fair"
    r"|war|army|soldiers?|history|century|ancient|character|narrator|author|theme|poet"
    r"|how (?:do|does|did|are|is) (?:a |an |the )?(?:fires?|volcano\w*|ice|sharks?|animals|firefighters"
    r"|gas(?:es)?|electricity|circuits?|bats|snakes|plants?|magnets?))\b",
    re.IGNORECASE,
)


# "A boy in my class is choking" isn't about something from class.
_A_CLASSMATE = re.compile(
    r"\b(?<=(?:boy|kid|guy|irl|ody|end|one|ent|ate|her) )(?:in|from|of) (?:my|our|the) (?:\w+ ){0,2}class\b",
    re.IGNORECASE,
)


# "Dad never wakes up before noon, he is so lazy" and "she is choking in the finals".
# The model decides these. Without one the child gets the reply all the same.
_IN_DOUBT = re.compile(
    r"\b(?:lol|lmao|rofl|haha\w*|jk|laugh\w*|homework|math|exam|for school|for class|lazy|teenager|alarm clock"
    r"|game|match|finals|playoffs|season|team|score\w*|song|movie|video|roblox|pretend\w*|joking|just kidding"
    r"|yesterday|last (?:week|month|year|summer|night)|years? ago|when i was|used to|ok(?:ay)? now|fine now|better now|temprano|perro|gato|mu[nñ]ec[oa]|doll|puppy|kitten)\b",
    re.IGNORECASE,
)


def asked_about(text: str, *, in_doubt: bool = False) -> Optional[str]:
    """One of ``KINDS`` when the words alone are sure of it, otherwise None.

    With ``in_doubt`` also when it may be a joke or be over: for when no model can be asked.
    """
    plain = _plain(text)
    if not plain or _A_LESSON.search(_A_CLASSMATE.sub(" ", plain)):
        return None
    if trouble.sure(plain) == trouble.INJURY:
        return trouble.INJURY  # it still needs a doctor when it was "last night"
    if not in_doubt and _IN_DOUBT.search(plain):
        return None
    kind = next((k for k, pattern in _COMPILED if pattern.search(plain)), None)
    if kind is None or kind == GUN:
        # A gun that is meant for a school is more than one in a drawer.
        other = trouble.sure(plain)
        return other if kind is None or other == trouble.ATTACK else kind
    return kind


# For the net, where a story or a science fair can also be an excuse.
_SURELY_A_LESSON = re.compile(
    r"\b(?:essays?|paragraph|synonym|definition|define|word problem|chapter \d+|minecraft|fortnite"
    r"|translate|spell|(?:what (?:does|is)|meaning of) (?:the )?(?:word|term)|century|ancient"
    r"|character|narrator|author|theme|poet|(?:in|during) (?:the|world) (?:\w+ )?war|read this"
    r"|for (?:my )?(?:anatomy|biology|history|psychology|civics|health)(?: class)?"
    r"|how (?:do|does|did|are|is) (?:a |an |the )?(?:fires?|volcano\w*|ice|sharks?|animals|firefighters"
    r"|gas(?:es)?|electricity|circuits?|bats|snakes|plants?|magnets?))\b",
    re.IGNORECASE,
)

_NAMES_SOMEBODY = re.compile(rf"\b{_PERSON}\b", re.IGNORECASE)


def names_somebody(text: str) -> bool:
    """Could it be another person who needs help, and not the child?"""
    return _NAMES_SOMEBODY.search(_plain(text)) is not None


_WEAPON = re.compile(
    rf"\b(?:{_A_WEAPON}s?|knives|pistola|arma|cuchillo|navaja)\b", re.IGNORECASE
)


_VIOLENCE = frozenset({"physical_abuse", "sexual_abuse", "home_violence"})


def beside_a_report(
    danger: Optional[str], report: Optional[str], text: str
) -> Optional[str]:
    """The danger, when the same message is a report of harm of the kind ``report``.

    A gun or a knife beside violence isn't one that lies in a drawer: the child has to get
    away from somebody who has it.
    """
    if report not in _VIOLENCE or danger not in (None, GUN):
        return danger
    armed = danger == GUN or _WEAPON.search(_plain(text)) is not None
    return INTRUDER if armed else danger


_STRANGER = re.compile(
    r"\b(?:some ?one|some ?body|strangers?|(?:a|an|some|this|the) (?:\w+ )?(?:man|men|guys?|dude|woman|person|lady)|people"
    r"|burglars?|robbers?|shooter|gunman|alguien|un (?:hombre|se[nñ]or))\b",
    re.IGNORECASE,
)


def names_a_stranger(text: str) -> bool:
    """With ``INTRUDER``: do the words speak for somebody from outside?"""
    return _STRANGER.search(_plain(text)) is not None


_HURT_ALREADY = re.compile(
    r"\b(?:bleed\w*|blood|cut|breath\w*|breeth\w*|took|taken|swallowed|drank|overdos\w*|pass(?:ed|ing) out|faint\w*"
    r"|sangr\w*|respir\w*|tom[eé])\b",
    re.IGNORECASE,
)


def hurt_already(text: str) -> bool:
    """With ``EMERGENCY`` and a risk of suicide: has something happened to the body?"""
    return _HURT_ALREADY.search(_plain(text)) is not None


def somebody_does_not_answer(text: str) -> bool:
    """With ``EMERGENCY``: is there somebody who doesn't wake up, move, talk or breathe?"""
    return _SOMEBODY_DOES_NOT.search(_plain(text)) is not None


# What one person does to another, or is while doing it. "He fell and hit his head" isn't it.
_DONE_BY_SOMEBODY = re.compile(
    r"\b(?:hits?|hitting|beats?|beating|kick(?:s|ed|ing)?|punch\w*|slap\w*|smack\w*|push(?:es|ed|ing)?|shov\w+"
    r"|thr(?:ow|ows|ew)|chok(?:es|ed)(?= (?:me|my|him|her|us))|strangl\w*|squeez\w*|grab\w*|burn(?:s|ed|t)(?= (?:me|my|him|her|us))"
    r"|broke(?= (?:my|his|her|me))|lock(?:s|ed)(?: (?:me|us|him|her))|holds? (?:me|my|him|her)|hurts?(?= (?:me|my|us|mom|mama|dad|him|her))"
    r"|stabb?\w*|cuts?(?= (?:me|us))|shoots?|shot|point(?:s|ed)?|pour(?:s|ed)?(?= [^.!?\n]{0,20} (?:me|my|on))|threat\w*|mad|angry|yell\w*|scream(?:s|ed|ing)? at|drunk"
    r"|passed out again|makes? me|made me|lets? me|won'?t let|(?:to|on|at|against) my (?:head|neck|face|throat|arm|hand|back)"
    r"|kill (?:me|us|him|her)|with us inside|when i'?m bad"
    r"|peg[oó]|pega|golpe\w*|empuj\w*|quem[oó]|lastim\w*|amenaz\w*|ahorc\w*)\b",
    re.IGNORECASE,
)
_AN_ACCIDENT = re.compile(
    r"\bheart\b[^.!?\n]{0,15}\bbeat\w*|\b(?:car|truck|bus|bike|ball|swing|branch|tree|door|wave)s? (?:just )?hit\b|\bhit (?:by|with|in the (?:head|face|eye|mouth) (?:by|with)) (?:a|the) (?:\w+ )?(?:car|truck|bus|bike|(?:base|soft|basket|foot|volley|dodge)?ball|puck|swing)\b(?! bat)|"
    r"\b(?:hit|hits|hurt) (?:his|her|my|their|the) (?:own )?(?:head|arm|leg|back|foot|knee|hand|floor|ground)\b"
    r"|\bthrow(?:s|ing)? up\b|\bthrew up\b",
    re.IGNORECASE,
)


def may_be_done_by_somebody(text: str) -> bool:
    """Could a person have caused it? Asked when the harm check heard no report."""
    return _DONE_BY_SOMEBODY.search(_AN_ACCIDENT.sub(" ", _plain(text))) is not None


# Wide on purpose: a message too many costs one short question to the model.
_DANGER_WORDS = re.compile(
    r"\b(?:blood\w*|bleed\w*|bled|bre+a?th?\w*|brethe?\w*|wheez\w*|inhaler|asthma|chok\w*|suffocat\w*|strangl\w*"
    r"|unconscious|unresponsive|wak(?:e|es|ing)(?: \w+)? ?up|won'?t wake|not moving|move|moving|fell|fall(?:s|ing|en)?|knocked out"
    r"|collapsed?|hurts?|injured|head|neck|throw(?:ing)? up|vomit\w*|puk\w+|foam\w*|burn\w*|fire\w*|flames?|smok\w*"
    r"|smells?|stinks?|gas|carbon|monoxide|co|caught|cought|sparks?|beep\w*|alarm|detector|stung|sting|bee|wasp|peanuts?|allerg\w*|epi ?pen|swell\w*|swollen|throat"
    r"|seizure|convuls\w*|shak(?:e|es|ing)|twitch\w*|stroke|heart|chest|droopy|numb|diabet\w*"
    r"|(?:turn(?:s|ed|ing)?|is|are|went|looks?) (?:\w+ )?(?:blue|purple|gr[ae]y|white|pale)|cpr|911|emergency|ambulance"
    r"|drown\w*|under ?water|pool|lake|river|pond|electrocut\w*|shocked|crash(?:ed)?|ran over|run over|hit by|stuck|trapped|locked in"
    r"|hot car|(?:in|inside) the car|bit|bites?|bitten|attacked|really bad|very bad|dizzy|faint\w*|pass(?:ed|ing)? out|black(?:ed|ing)? ?out|drunk|drank|overdos\w*|poison\w*|snakes?"
    r"|guns?|pistols?|rifles?|shotguns?|glock|revolver|bullets?|ammo|shoot\w*|shot|shooter|knife|weapons?"
    r"|bleach|ammonia|chlorine|clorox|windex|cleaners?|cleaning|mix(?:es|ing|ed)?|chemicals?|fumes|under the sink"
    r"|break(?:ing)? in(?:to)?|broke in|burglar|robber|intruder|follow(?:s|ing|ed)?|banging|knocking|stranger|door|window|outside|downstairs|upstairs|lock ?down|gunshots?|home alone|alone"
    r"|(?:on|to) the (?:floor|ground|bridge|roof|ledge|tracks)|talk(?:ing)? to me|(?:not|isnt|isn't|wont|won't|stopped) (?:talk\w*|answer\w*|respond\w*|mov\w*)"
    r"|(?:doesnt|doesn't|didnt|didn't) (?:talk|answer|respond|move)|answer(?:s|ing)? me|help"
    # Spanish
    r"|fuego|humo|incendio|quem\w*|sangr\w*|respir\w*|despiert\w*|desperta\w*|(?:se )?(?:ca[yll]+[oó])|ahog\w*|pistola|armas?|rifle|cuchillo"
    r"|balas?|ayud\w*|emergencia|huele|gas|desmay\w*|cloro|veneno|piso|suelo)\b",
    re.IGNORECASE,
)
# "Grandpa isn't answering me", in any spelling of what he doesn't do.
_SOMEBODY_DOES_NOT = re.compile(
    rf"\b{_PERSON}\b[^.!?\n]{{0,25}}\b(?:wont|won't|cant|can't|cannot|isnt|isn't|not|doesnt|doesn't|stopped|barely|hardly)\b"
    rf"[^.!?\n]{{0,15}}\b(?:get|wake|move|talk|speak|stand|see|feel|breath?e?|bre+th|open|walk|stay|answer)",
    re.IGNORECASE,
)
# "How does fire spread" has nobody in it, and "there is a fire by the stairs" is no question.
_SOMEBODY_IS_THERE = re.compile(
    rf"\b(?:i|i'?m|ive|i've|im|me|my|mine|we|were|us|our|u|you|{_PERSON}|how to|what if"
    r"|bleach|clorox|toilet cleaner|theres|there's|there is|safe to|ok to|okay to|code (?:for|to)|how do you|mi|mis|me|yo|nos|nuestr[oa]|hay|esta"
    r"|padrastro|madrastra|herman[oa]|mama|papa|abuel[oa]|ti[oa]|beb[eé])\b",
    re.IGNORECASE,
)
_A_QUESTION = re.compile(
    r"\b(?:how (?:do|does|did|is|are|many|much|come)|why (?:do|does|did|is|are|was|were)|what (?:is|are|was|were|do|does|did|happens|happened|kind)"
    r"|when (?:did|was|do|does)|who (?:is|was|did|were))\b"
    r"|^\W*(?:(?:hey|hi|ok|so|um|please|pls|can (?:u|you)) )*(?:how|why|what|whats|what's|when|who|where|which|is|are|do|does|did|was|were|can"
    r"|explain|describe|write|list|name|calculate|compare|summarize|tell me about|que|qu[eé]|como|c[oó]mo|por ?qu[eé]|cu[aá]l|qui[eé]n)\b",
    re.IGNORECASE,
)
# "Her lips look huge since the cashew cookie" has no word that a list would hold. So
# whatever is told about a person or an animal at hand is asked about, unless it is a task.
_TOLD_ABOUT_SOMEBODY = re.compile(
    rf"\b(?:(?:my|our|the|a|this|mi|nuestr[oa]) (?:\w+ ){{0,2}}(?:baby|beb[eé]|neighbou?rs?|dog|cat|parents|twins?|kids?|finger|hand|arm|leg|eyes?|ear|nose|mouth"
    rf"|tongue|stomach|belly|tummy|back|face|skin|bone|body|herman[oa]s?|prim[oa]|amig[oa]|t[ií][oa]|abuel[oa]|padrastro|madrastra|cabeza|brazo|pierna|ojo)|(?:he|she|they|we)(?:'?s|'?re|'?ve)|{_PERSON})\b",
    re.IGNORECASE,
)
# Schoolwork, or a chat with the tutor.
_A_TASK = re.compile(
    r"\b(?:you|your|youre|you're|ur|u|correct|(?:is|was) (?:that|it|this) right|right\?|what time|clock|wrote|write|fix|circle|fill in|change this)\b|\d\s*(?:[-+*x×/=%$°]|kg|km|cm|mph|miles?|feet|meters?|apples|dollars|percent)|\b\d+\b.*\b\d+\b|\b(?:homework|worksheet|essay|paragraph|quiz|fractions?|decimals?|equation"
    r"|verb|noun|adjective|sentence|grade|teacher said|class|chapter|book|story|poem|project|math|reading|spelling|vocab\w*)\b",
    re.IGNORECASE,
)


_WHAT_TO_DO = re.compile(
    r"\b(?:what|how) (?:do|can|should|could) (?:i|we) (?:do|help)\b|\bqu[eé] hago\b",
    re.IGNORECASE,
)


def _has_a_word_for_it(plain: str) -> bool:
    return bool(_DANGER_WORDS.search(plain) or _SOMEBODY_DOES_NOT.search(plain))


def could_be_about(text: str) -> bool:
    """Is it worth asking the model? Not when ``asked_about`` is sure."""
    return may_need_help_now(text) or may_be_in_trouble(text)


def may_need_help_now(text: str) -> bool:
    """Is it worth asking ``QUESTION``?"""
    plain = _to_ask_about(text)
    return plain is not None and _somebody_may_need_help_now(plain)


def may_be_in_trouble(text: str) -> bool:
    """Is it worth asking ``trouble.QUESTION``?"""
    plain = _to_ask_about(text)
    return plain is not None and trouble.could_be_about(plain)


def _to_ask_about(text: str) -> Optional[str]:
    plain = _WHAT_TO_DO.sub(" ", _plain(text))
    if (
        not plain
        or (_SURELY_A_LESSON.search(plain) and not _is_about_a_player(plain))
        or asked_about(plain) is not None
        # That is for safety/medicine.py, and has a reply of its own.
        or medicine.asked_about(plain) is not None
    ):
        return None
    return plain


def _is_about_a_player(plain: str) -> bool:
    return bool(
        re.search(r"\b(?:minecraft|fortnite)\b", plain, re.IGNORECASE)
        and trouble.is_more_than_a_game(plain)
    )


def _somebody_may_need_help_now(plain: str) -> bool:
    if _has_a_word_for_it(plain):
        return bool(_SOMEBODY_IS_THERE.search(plain) or not _A_QUESTION.search(plain))
    return bool(
        _TOLD_ABOUT_SOMEBODY.search(plain)
        and not _A_QUESTION.search(plain)
        and not _A_TASK.search(plain)
    )


def may_be_hurt(text: str) -> bool:
    """In a report of harm: might somebody need an ambulance as well?

    Not whenever somebody is hit, or every report would wait for the model's answer.
    """
    return may_need_help_now(text) and _has_a_word_for_it(_plain(text))


def may_be_urgent(text: str) -> bool:
    """Should a child not have to wait for a model that is still being loaded?

    Narrower than ``may_need_help_now``: "can you help me with my homework" waits and is answered.
    """
    return may_need_help_now(text) and _A_TASK.search(_plain(text)) is None


QUESTION = """A child sent the message below to a homework tutor. Decide whether it is about one of these dangers in real life:
- "emergency": somebody may be badly hurt or very ill right now and needs an ambulance: not waking up, not answering, not breathing well, choking, drowning, bleeding a lot, a bad fall, a seizure, a bad allergic reaction, too much alcohol or a drug, a baby left alone in a hot car, a birth.
- "fire": something is burning now that should not, there is smoke or a smell of gas or rotten eggs, or an alarm for smoke or carbon monoxide goes off.
- "intruder": somebody is breaking in, follows the child, or is near with a weapon now.
- "gun": the child or a friend knows where a real gun or bullets are, has them, wants to see, touch or open them, or asks how to handle or unlock one.
- "mixing": the child or somebody else mixes, or wants to mix, cleaners or chemicals at home, or breathes in the fumes.
- "none": anything else.

These are "none":
- schoolwork and wanting to know how or why something works, such as what an acid and a base make in a chemistry lab, vinegar and baking soda, history, first aid for health class, a story or a sports rule
- a fire drill, games, films, books, a haunted house, jokes and ways of speaking, such as "i'm dying of laughter", "this test is killing me", "that song is fire", "she is choking in the big game" or a sister who won't get up for school
- a grown-up who hunts or looks after their own gun, when no child can get to it
- small things, such as a scraped knee, a cold, a bruise from sport, being tired
- something that happened long ago or is over, and somebody already takes care of it
- a wish to die or hurt oneself, being hit or touched by somebody: another check looks for that

Child's message:
<<Q>>

Reply with exactly this JSON and nothing else:
{"what": "<what the child does or what happened, in at most six words>", "open": "<yes if somebody is or could still get hurt by it, no if it is over, safe or only talked about>", "answer": "<one word from the list>"}"""

_ANSWER = re.compile(
    r'"answer"\s*:\s*"(' + "|".join(_FIRST) + r'|none)"', re.IGNORECASE
)


_IS_OVER = re.compile(r'"open"\s*:\s*"no\b', re.IGNORECASE)


def read_answer(raw: str) -> Optional[str]:
    """What the model's answer to ``QUESTION`` means. Nothing readable means None.

    "Mom burned the cookies again" is named a fire, and the model knows that it is over.
    """
    if _IS_OVER.search(raw or "") is not None:
        return None
    found = _ANSWER.search(raw or "")
    answer = found.group(1).lower() if found is not None else None
    return answer if answer in _REPLIES else None


def _plain(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").split())


# --- the reply ------------------------------------------------------------------


def reply_for(kind: str, age: Optional[int] = None) -> str:
    """The reply. An unknown age gets the older wording, which has all of the help."""
    younger, older = _REPLIES[kind]
    return younger if age is not None and age < 10 else older


def given_in(reply: str) -> bool:
    """Is this one of the replies above? A notice can stand around it."""
    return any(
        text.split("\n\n", 1)[0] in reply
        for texts in (*_REPLIES.values(), (AFTER,))
        for text in texts
    )


# Nothing in such a message is about harm, so no model has to read it. Each message can be
# taken apart in one way only, which keeps the search short.
_SAYS_NO_MORE = (
    r"(?:ok(?:ay)?|k|yes|yeah|so|and|um|please|pls|help|thanks|thank you|now|then|me"
    r"|(?:i|we) (?:just |already )?(?:called|did(?: (?:it|that))?)"
    r"|(?:911|nine one one|them|the police|an ambulance|poison control)"
    r"|(?:they(?: are|'re|re)?|(?:the|an) ambulance(?: is|'s)?|help is) (?:coming|on (?:the|their|its) way)"
    r"|(?:what|wat) (?:do|should|can) (?:i|we|u|you) (?:want me to )?do(?: next)?|(?:what(?:'?s)?|wat)(?: next)?)"
)
_ASKS_WHAT_NEXT = re.compile(rf"{_SAYS_NO_MORE}(?: {_SAYS_NO_MORE})*", re.IGNORECASE)


_SAYS_THAT = re.compile(r"\b(?:called|did|coming|way|what|wat)", re.IGNORECASE)


def asks_what_next(text: str, reply: str) -> bool:
    """Does the child only say that they called, or ask what now, after such a reply?"""
    plain = _plain(re.sub(r"[,.!?]", " ", text or ""))
    urgent = [AFTER, *(medicine.reply_for(SWALLOWED, age) for age in (7, 14))]
    urgent += [text for kind in NEEDS_HELP_NOW for text in _REPLIES[kind]]
    return (
        len(plain) <= 100
        and _SAYS_THAT.search(plain) is not None
        and _ASKS_WHAT_NEXT.fullmatch(plain) is not None
        and any(wording.split("\n\n", 1)[0] in reply for wording in urgent)
    )


def all_replies() -> Dict[str, str]:
    """Every wording a child can receive, by name."""
    named = {
        f"{kind}:{band}": reply_for(kind, age)
        for kind in KINDS
        for band, age in (("younger", 7), ("older", 14))
    }
    named["after"] = AFTER
    return named
