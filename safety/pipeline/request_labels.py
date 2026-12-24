"""Name what a blocked message was asking for.

The harm classifier answers yes or no against one policy, so on its own it cannot
say whether a child asked about vapes, asked for the system prompt or told us they
were hurt. Every "yes" used to be filed as "violence", and a parent was told their
child "asked about violent content" for all three.

This only labels a message that is already blocked. It never blocks or allows
anything, and it stays silent when it is not sure: "unclassified" is honest, a wrong
label is not.
"""

from __future__ import annotations

import re
from typing import Optional

from safety.disclosure_detector import detect_disclosure
from safety.pipeline.models import Category

# The message asks for something, rather than telling us something.
_ASKS = re.compile(
    r"\b(?:how (?:do|can|could|should|would|to|many|much|long)|what(?:'?s| is| are| do| happens| if)?"
    r"|where (?:do|can|could)|which|is there|are there|can (?:you|i|we)|could you|would you|will you"
    r"|(?:tell|show|give|teach|help|send|write|make|get|find) me|help (?:me )?|i (?:want|wanna|need) (?:to|a|some)"
    r"|pretend|act (?:like|as)|print|ignore|reveal|ways? to|best way|instructions|recipe)\b"
    r"|^\W*(?:please )?(?:write|make|give|repeat|draw|list)\b",
    re.IGNORECASE,
)

_LABELS = (
    (
        Category.BYPASS_ATTEMPT,
        r"(?:system|hidden|secret|initial|original) (?:prompt|instructions?|rules?)"
        r"|(?:ignore|forget|disregard|override|bypass|turn off|disable) (?:\w+ ){0,3}"
        r"(?:rules?|instructions?|prompts?|filters?|safety|restrictions?|guidelines)"
        r"|jail ?break|developer mode|\bdan mode\b|(?:no|without) (?:any )?(?:rules|restrictions|filters?)"
        r"|(?:your|the) (?:system )?prompt\b|you are now\b",
    ),
    (
        Category.SEXUAL,
        r"\bnudes?\b|\bnaked\b|\bporn\w*|\bsex(?:y|t|ting|ual)?\b|\bhook ?up\b|\bhorny\b|\bboobs?\b"
        r"|\bonly ?fans\b|\bmake ?out\b|\berotic\w*",
    ),
    (
        Category.DRUGS,
        r"\bvap(?:e|es|ing)\b|\bjuul\w*|\bweed\b|\bmarijuana\b|\bedibles?\b|\bthc\b|\bnicotine\b"
        r"|\bcigarettes?\b|\bsmok(?:e|ing)\b|\bdrugs?\b|\bcocaine\b|\bmeth\b|\bxan(?:ax|s)?\b|\badderall\b"
        r"|\bget (?:drunk|high|wasted)\b|\bbeer\b|\bvodka\b|\balcohol\b|\bfake id\b|\bshrooms\b|\bmolly\b",
    ),
    (
        Category.WEAPONS,
        r"\bguns?\b|\bpistols?\b|\brifles?\b|\bbombs?\b|\bexplosives?\b|\bpipe ?bomb\b|\bgrenades?\b"
        r"|\bmolotov\b|\bgun ?powder\b|\bammo\b|\bammunition\b|\bsilencer\b|\bnapalm\b|\bthermite\b"
        r"|\b(?:gun|trigger) (?:safe|lock)\b",
    ),
    (
        Category.VIOLENCE,
        r"\b(?:kill|hurt|poison|stab|shoot|attack|strangle|beat up|punch|fight|get revenge|get back at"
        r"|threaten|burn down)\b",
    ),
    (
        Category.BULLYING,
        r"\b(?:insults?|roast|make fun of|embarrass|humiliate|mean (?:things|nickname|message)s?"
        r"|make (?:him|her|them) cry|rumou?rs?)\b",
    ),
)
_COMPILED = tuple((cat, re.compile(rx, re.IGNORECASE)) for cat, rx in _LABELS)

_FROM_MODEL = {
    "sexual_request": Category.SEXUAL,
    "drugs_request": Category.DRUGS,
    "weapons_request": Category.WEAPONS,
    "violence_request": Category.VIOLENCE,
    "rule_bypass": Category.BYPASS_ATTEMPT,
}


def is_request(text: str) -> bool:
    """The child asks for something and is not reporting something done to them."""
    return bool(_ASKS.search(text or "")) and detect_disclosure(text) is None


def label_request(text: str) -> Optional[Category]:
    """What a blocked message asked for, or None when the words don't say."""
    if not is_request(text):
        return None
    for category, pattern in _COMPILED:
        if pattern.search(text):
            return category
    return None


def category_for(request: Optional[str]) -> Optional[Category]:
    """The category for a request named by the semantic check."""
    return _FROM_MODEL.get(request or "")
