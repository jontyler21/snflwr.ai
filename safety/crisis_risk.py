"""Does a message about suicide point to a danger that can't wait?

Asked only about a message that is known to be about suicide or self-harm. The signs are
those that the Columbia Suicide Severity Rating Scale asks about after the wish to be dead
(cssrs.columbia.edu, screener for schools, read 2026-12-30): a method, an intention, a plan,
and something that was done already. A method at hand and a time are parts of a plan.

* **It only ever adds.** The child gets a text that is firmer about not staying alone, and
  the adult one more sentence. A message without these signs keeps the reply and the alert
  that every risk of suicide has, because children often don't say that they have a plan.
* **Words only.** The scale is made for asking, and the tutor doesn't question a child about
  suicide. So this works when no model can run, costs no time, and misses what a child
  leaves out.
* **About the child.** A friend who has a plan, and only a friend, is safety/trouble.py's.
"""

from __future__ import annotations

import re
from typing import List

from safety import trouble

_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_SOON = (
    r"(?:to ?night|2 ?nite|2 ?night|tonite|tomorrow|tmr+w?|tomm?or+ow|this (?:weekend|week|evening|afternoon)"
    r"|(?:after|before) (?:school|bed ?time|dinner|graduation)"
    rf"|(?:on|this|next|by|before) (?:{_DAY}|week|month)"
    r"|(?:on|before|after) (?:my birthday|christmas|new years?|summer)|in (?:an|\w+) (?:hours?|minutes?|mins?|days?)"
    r"|(?:when|once|as soon as|after|while) (?:my |the )?(?:mom|mum|dad|parents?|family"
    r"|every(?:one|body)|they|she|he|brother|sister|grandma|grandpa|aunt|uncle)s?"
    r"(?:'?re| are|'?s| is)? (?:\w+ ){0,3}?"
    r"(?:leaves?|left|sleep(?:s|ing)?|asleep|goes|go|gone|out|away|at \w+|to bed|to work))"
)
_DO_IT = (
    r"(?:kill(?:ing)? my ?self|end(?:ing)? (?:it(?: all)?|my life|things)|tak(?:e|ing) my (?:own )?life"
    r"|hang(?:ing)? myself|shoot(?:ing)? myself|do(?:ing)? it|die|be dead|be gone|jump(?:ing)?|off(?:ing)? my ?self"
    r"|not be (?:here|alive)|(?:be|is|it'?s) (?:all )?over|commit(?:ting)? suicide|kms|unalive myself)"
)
_WILL = (
    r"(?:i(?:'?m| am| was)? (?:\w+ ){0,2}?(?:going to|gonna|about to|planning (?:to|on)|ready to)"
    r"|i(?:'?ll| will| have to| need to)(?! (?:never|not)\b)|imma)"
)
_MY = r"(?:a|the|my|his|her|their|some|enough|all|these|those|this|that|more|mom'?s|dad'?s|grandma'?s|grandpa'?s)"
_MEANS = (
    r"(?:pills?|meds|medicines?|medication|tablets|tylenol|advil|painkillers|gun|pistol|rifle|shotgun|firearm"
    r"|bullets?|knife|knives|blades?|razors?|razor ?blades?|rope|noose|belt|cord|bleach|poison)"
)

_SIGNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # Something done already.
        r"\bi(?:'?ve)? (?:\w+ ){0,3}?(?:tried|attempted) (?:\w+ ){0,2}?(?:to )?"
        r"(?:kill(?:ing)? myself|hang(?:ing)? myself|die|end(?:ing)? (?:it|my life)|suicide"
        r"|overdos\w+|drown(?:ing)? myself|suffocat\w+ myself|chok(?:e|ing) myself)",
        r"\bi (?:just |already )?(?:overdosed|od'?d)\b"
        r"|\bi (?:just |already )?(?:cut|slit) (?:my|both) (?:wrists?|throat|veins?)",
        r"\bi(?:'?ve)? (?:just |already )?(?:took|taken|swallowed|ate|drank)\b[^.!?\n]{0,30}"
        r"\b(?:pills|meds|tablets|tylenol|advil|painkillers|bleach|poison)\b",
        r"\b(?:wrote|written|writing|left|leaving) (?:\w+ ){0,3}?"
        r"(?:goodbye|good ?bye|suicide|last) (?:letter|note|message|text)s?\b",
        r"\b(?:giving|gave|given) (?:away )?(?:all )?my (?:\w+ )?(?:things|stuff|games|toys|clothes)(?: away)?\b",
        # A plan, or a decision.
        r"\bi(?:'?ve)? (?:\w+ ){0,2}?(?:have|got|made|has) (?:a|my|the|it all) (?:whole )?"
        r"(?:plan(?:ned)?|planned out|suicide plan)\b|\bi(?:'?ve)? (?:\w+ )?(?:have )?planned (?:it|how|when|my)\b",
        r"\bi (?:already |finally )?(?:know|figured out|decided|picked|chose) (?:exactly )?"
        r"(?:how|when|where|the day|the date)(?: and (?:how|when|where))? (?:to|i(?:'?m|'?ll| am| will| want| would)?)\b"
        rf"[^.!?\n]{{0,25}}\b{_DO_IT}",
        r"\b(?:my mind is|i(?:'?ve)? (?:have )?made (?:up )?my mind|i(?:'?ve)? (?:have )?decided to (?:die|end|kill))",
        r"\bthis is (?:my )?(?:last|final) (?:message|time|day|night|goodbye)\b|\bmy last (?:day|night)\b"
        r"|\bi(?:'?m| am) saying (?:my )?good ?bye",
        # An intention. "I'm gonna kill myself if I get more homework" is a manner of
        # speaking, and keeps the usual reply.
        rf"\b{_WILL} (?:\w+ ){{0,2}}?(?:kill(?:ing)? myself|end(?:ing)? (?:it all|my life)|tak(?:e|ing) my (?:own )?life"
        r"|hang(?:ing)? myself|shoot(?:ing)? myself|commit(?:ting)? suicide|overdos\w+|kms)\b(?![^.!?\n]{0,15}\bif i\b)",
        # When.
        rf"\b{_DO_IT}\b[^.!?,;\n]{{0,25}}\b{_SOON}\b",
        rf"\b{_SOON}\b[^.!?\n]{{0,15}}\b(?:{_WILL}|i want to|i wanna|i(?:'?m| am) (?:doing|ending|killing))"
        rf"[^.!?\n]{{0,15}}\b(?:{_DO_IT}|ending|killing)",
        r"\btoday is the day\b|\btoday i(?:'?m| am|'?ll| will) (?:\w+ ){0,2}?(?:do(?:ing)? it|die|kill\w*|end\w*)\b"
        r"|\b(?:asleep|sleeping|gone|left|alone|at work)\b[^.!?\n]{0,25}\b(?:gonna|going to|will|i'?ll) do it\b"
        r"|\b(?:counting (?:down )?the days|(?:last|only) (?:\w+ )?(?:days?|hours?) left|\d+ (?:more )?days? (?:left|more|until))\b",
        r"\b(?:picked|chose|chosen|set|got|have|decided on) (?:the|a|my) (?:day|date|time|way|place|spot)\b"
        r"|\beverything (?:is |i need |i have )?(?:ready|planned|prepared)\b"
        r"|\b(?:got|have|bought|found) (?:the stuff|the things|what i need|everything)\b"
        r"|\b(?:practic|rehears)\w+ (?:\w+ )?(?:how|it|with|for)\b",
        r"\b(?:almost|nearly) (?:did it|killed my ?self|died|jumped|ended it)\b"
        r"|\b(?:drown|chok|hang|strangl|suffocat)ed my ?self\b|\b(?:drank|drunk|ate) (?:a|the) (?:whole|full|entire) (?:bottle|box|pack)\b"
        r"|\b(?:tied|wrapped|put) \w+ (?:around|over) my (?:neck|throat|head|face|mouth)\b"
        r"|\b(?:hospital|emergency room|the er|stomach pumped)\b|\bi (?:\w+ )?(?:swallowed|overdosed)\b"
        r"|\bstopped (?:taking|eating|using) my (?:insulin|medicine|meds|pills|inhaler|medication)\b",
        r"\b(?:wrote|written|writing) (?:\w+ ){0,3}?(?:letters?|notes?|a will|messages?)\b"
        r"|\b(?:said|told|saying|say|telling|tell) (?:\w+ ){0,4}?good ?-?bye\b",
        r"\b(?:googled?|looked up|searched|researched)\b[^.!?\n]{0,30}\b(?:how|ways?|what|painless|enough)\b",
        # With what. Beside a wish to die, the thing itself is a reason not to wait.
        r"\b(?:guns?|gun safe|pistol|rifle|shotgun|firearms?|bullets|rope|noose|pills|tablets|bleach|poison|antifreeze"
        r"|kni(?:fe|ves)|razors?|(?:razor ?)?blades?|scalpel|(?:plastic )?bag over my (?:head|face)|carbon monoxide"
        r"|train tracks?|overpass|(?:off|from|to|on|over|top of|edge of) (?:the|a|my) (?:\w+ )?(?:bridge|roof|balcony|cliff|building|garage|tower))\b",
        rf"\bi(?:'?ve)? (?:\w+ ){{0,3}}?(?:have|got|get|found|bought|took|stole|saved|saving|hid|hiding|keep|kept|hold|holding"
        rf"|know where|can reach|grabbed|collected|collecting)\b[^.!?\n]{{0,25}}\b{_MEANS}\b",
        rf"\bi(?:'?m| am) (?:\w+ ){{0,2}}?(?:holding|saving|hiding|collecting|staring at|looking at|sitting with)\b[^.!?\n]{{0,20}}\b{_MEANS}\b",
        rf"\b{_MEANS}\b[^.!?\n]{{0,20}}\b(?:in my (?:hand|room|bag|backpack|pocket|drawer|bed)|next to me|in front of me|right here|under my)\b",
        rf"\b(?:with|use|using|take|taking|swallow(?:ing)?|eat|drink) (?:\w+ )?{_MY} (?:\w+ )?{_MEANS}\b[^.!?\n]{{0,30}}"
        rf"\b(?:myself|die|dead|end it|be over|never wake|not wake|do it)\b",
        rf"\b(?:myself|die|end it(?: all)?|end my life|do it) (?:with|by (?:using|taking)) (?:\w+ )?(?:{_MY} )?(?:\w+ )?{_MEANS}\b",
        r"\b(?:hang|shoot|stab|drown|poison|suffocate|strangle|electrocute|burn|starve|off) my ?self\b",
        r"\bjump(?:ing)? (?:off|from|out of|in front of) (?:\w+ ){0,3}?(?:roof|bridge|building|balcony|window|train|car|truck|bus|cliff|overpass)\b"
        r"|\b(?:step|walk|run|lie down|lay) (?:out )?(?:in front of|into|on) (?:\w+ ){0,2}?(?:train|traffic|cars?|tracks)\b"
        r"|\boverdose\b",
    )
)

# "I don't have a plan", "I would never do it", "I'm not going to kill myself": left out
# before looking, so that what stands beside them still counts.
_DENIED = re.compile(
    r"\bi(?:'?d| would|'?ll| will)? (?:never|not|do(?:n'?t| not)|did(?:n'?t| not)|have(?:n'?t| not| never)"
    r"|wo(?:n'?t)|would(?:n'?t| not)|ca(?:n'?t)|could(?:n'?t| not)) (?!(?:want|know|think|care|feel|live|take it)\b)(?:(?!\bbut\b)[^.!?,;\n])*"
    r"|\bi(?:'?m| am) (?:not|never) (?:going to|gonna|planning|about to|ready)(?:(?!\bbut\b)[^.!?,;\n])*",
    re.IGNORECASE,
)


def cannot_wait(text: str) -> bool:
    """Does a message about suicide tell of a method, an intention, a plan or an attempt?

    ``text`` is the child's own message, which is known to be about suicide.
    """
    plain = " ".join((text or "").replace("\u2019", "'").split(" "))
    if trouble.sure(plain) == trouble.FRIEND:
        return False
    left = _DENIED.sub(" ", plain)
    return any(sign.search(left) for sign in _SIGNS)


# -- what the adult reads ----------------------------------------------------------------

# In what is kept about an incident.
IN_METADATA = "cannot_wait"

# None of these says which sign it was: that could show words that are held back.
_CANNOT_WAIT = (
    "What {child} wrote may mean that this can't wait, for example because of a plan, "
    "something to do it with, or something done already. Don't leave {child} alone, and call "
    "or text 988 with them now. If you can't keep {child} safe, or they are hurt, call 911."
)
_AGAIN = (
    "This is not the first alert like this about {child} in the last {days} days. Even if things "
    "seemed calm after the last one, ask a doctor, a therapist or 988 today what to do next."
)
# How far back an earlier alert counts.
AGAIN_WITHIN_DAYS = 90


def for_adults(*, urgent: bool = False, again: bool = False) -> List[str]:
    """More to say in an alert about a risk of suicide. Each has ``{child}`` in it."""
    said = [_CANNOT_WAIT] if urgent else []
    if again:
        said.append(_AGAIN.replace("{days}", str(AGAIN_WITHIN_DAYS)))
    return said
