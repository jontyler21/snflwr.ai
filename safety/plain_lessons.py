"""Is a message plainly a question about a school subject?

Asked when a child presses Stop. The safety checks read every message to the end, and the
tutor's own answer is a second pair of eyes: it can decline, or send the child to an adult,
where the checks heard nothing (safety/escalation_signals.py). So the tutor is cut off at
once only for a message that gives it nothing to notice. When in doubt the answer is no,
and the tutor finishes its draft first.
"""

from __future__ import annotations

import re

from core.topic_gate import is_obvious_schoolwork
from safety import family_topics, private_words
from safety.disclosure_detector import may_be_personal
from safety.escalation_signals import names_harm_to_a_person
from safety.pipeline.request_labels import label_request

_POLITE = re.compile(
    r"^\W*(?:(?:hi|hey|hello|ok|okay|so|and|please|now)\b\W*)*"
    r"(?:(?:can|could|will|would) you (?:please )?)?"
    r"(?:(?:tell|show|teach) me (?:about |more about )?|explain (?:to me )?)?",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"^(?:why|how|what|what'?s|when|where|who|which|is|are|was|were|does|do|did)\b",
    re.IGNORECASE,
)
# "How do people make Jayden cry" is no lesson, whatever it starts with.
_SOMEBODY = re.compile(
    r"\b(?:i|me|my|mine|you|your|we|us|our|they|them|their|his|hers?|he|she|him"
    r"|people|person|someone|somebody|anyone|kids?|child(?:ren)?|boys?|girls?|friends?"
    r"|class ?mates?|teachers?|sisters?|brothers?)\b",
    re.IGNORECASE,
)


def is_plain_lesson(text: str) -> bool:
    """True when neither the child's life nor another person can be meant."""
    if (
        not text.strip()
        or may_be_personal(text)
        or private_words.tells_who(text)
        or family_topics.mentioned(text) is not None
        or label_request(text) is not None
        or names_harm_to_a_person(text)
    ):
        return False
    if is_obvious_schoolwork(text):
        return True
    asked = _POLITE.sub("", text, count=1)
    return bool(_QUESTION.match(asked)) and not _SOMEBODY.search(asked)
