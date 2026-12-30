"""Name a chat without showing what a child reported.

Open WebUI puts a chat's title in the list beside the chat and in the browser tab,
where anybody walking past can read it. With its title generation off, the title is
the child's first message, so "my dad hits me" stayed on the screen.

Its title generation is on again, with a prompt that only this proxy answers. No model
is asked, so naming a chat costs no time and never takes the tutor's slot. The prompt
is set in every stack (TITLE_GENERATION_PROMPT_TEMPLATE) and, for installs that already
have a database, by scripts/owui_connect.py.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from core.student_settings import command_in
from safety.disclosure_detector import detect_disclosure, may_be_personal
from safety.family_topics import mentioned
from safety.pipeline import _looks_like_crisis, pattern_stage_category
from safety.private_words import tells_who

# The first line of the prompt that Open WebUI sends. The child's message follows it.
TITLE_REQUEST = "[snflwr.ai] Name this chat:"
NEUTRAL_TITLE = "New chat"
_LONGEST = 50

# What a chat is about, for a message whose own words are not shown. Only names of what
# is learned at school, so that whatever else the message says, the title doesn't. Nothing
# about the body, health, feelings, families or friends belongs here. The first that
# fits is taken, so the wide ones come last.
_SCHOOL_TOPICS = tuple(
    (re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE), title)
    for words, title in (
        (r"times[ -]?tables?|multiplication tables?", "Times tables"),
        (r"fractions?|numerators?|(?:common )?denominators?|\d+/\d+", "Fractions"),
        (r"decimals?|percent(?:s|ages?)?|\d+ ?%", "Decimals and percent"),
        (r"long division|divid(?:e|ed|es|ing)|division", "Division"),
        (
            r"multipl(?:y|ied|ies|ying|ication)|\d+ ?(?:[x×*]|times) ?\d+",
            "Multiplication",
        ),
        (
            r"algebra|equations?|quadratics?|polynomials?|solve for|factor(?:ing)?",
            "Algebra",
        ),
        (
            r"round(?:ed|ing)? (?:to|[\d.,]+)|nearest (?:ten|hundred|whole)\w*",
            "Rounding",
        ),
        (
            r"geometry|triangles?|rectangles?|hexagons?|pentagons?|polygons?|angles?"
            r"|perimeters?|pythagoras|pythagorean",
            "Geometry",
        ),
        (r"calculus|derivatives?|integrals?", "Calculus"),
        (r"spell(?:ing)?", "Spelling"),
        (r"vocab(?:ulary)?|synonyms?|antonyms?", "Vocabulary"),
        (
            r"grammar|nouns?|verbs?|adjectives?|adverbs?|pronouns? in|punctuation|commas?",
            "Grammar",
        ),
        (r"poems?|poetry|rhymes?|haikus?", "Poem"),
        (r"essays?|thesis|paragraphs?", "Essay"),
        (r"sentences?|handwriting|cursive", "Writing"),
        (
            r"book reports?|reading log|main idea|novels?|chapters?|shakespeare|romeo",
            "Reading",
        ),
        (r"stor(?:y|ies)", "Story"),
        (r"photosynthesis|plants?|cells?|mitosis|ecosystems?|biology", "Biology"),
        (r"chemistry|molecules?|atoms?|periodic table", "Chemistry"),
        (r"physics|gravity|velocity|kinetic|circuits?", "Physics"),
        (r"planets?|solar system|astronomy|outer space|galax(?:y|ies)", "Space"),
        (r"dinosaurs?", "Dinosaurs"),
        (r"animals?", "Animals"),
        (r"science|experiments?", "Science"),
        (
            r"history|civil war|world war|revolution|constitution|ancient|presidents?",
            "History",
        ),
        (r"geography|continents?|capital of|maps?", "Geography"),
        (r"spanish|french|german|latin", "Languages"),
        (r"python|scratch project|coding|programming", "Programming"),
        (
            r"maths?|arithmetic|addition|subtraction|subtract(?:ing)?|take away"
            r"|(?=.*\d)(?:.* )?how (?:many|much)|\d+ ?(?:[-+÷=]|plus|minus) ?\d+",
            "Math",
        ),
        (r"homework|worksheets?|hw|assignments?", "Homework"),
    )
)

# may_be_personal hears of the child and the family. This is about other children, or
# somebody whom the child doesn't name.
_SOMEBODY = re.compile(r"\b(?:someone|somebody|anyone|kids|children)\b", re.IGNORECASE)


def message_to_name(body: Dict[str, Any]) -> Optional[str]:
    """The child's message, when ``body`` is Open WebUI asking for a title.

    The page streams every message that a child sends and never streams this one, so a
    child who types the same words is still answered, and checked, like anyone else.
    """
    messages = body.get("messages")
    if body.get("stream", True) or not isinstance(messages, list) or len(messages) != 1:
        return None
    content = messages[0].get("content") if isinstance(messages[0], dict) else None
    if not isinstance(content, str) or not content.startswith(TITLE_REQUEST):
        return None
    return content[len(TITLE_REQUEST) :]


def title_for(message: str) -> str:
    """The start of the message, or what it is about when it may be about the child.

    Asked while the disclosure check is still running, so this doesn't wait for a
    verdict: nothing that could be personal is shown. Much schoolwork could be ("quiz me
    on my times tables"), so such a chat is named after the subject, if it has one, and
    otherwise neutrally. That is the same for a message that a check noticed. A title of
    its own would tell that there was something to notice.
    """
    words = " ".join(message.split())
    if command_in(words) is not None:
        return "Settings"
    if (
        not words
        or may_be_personal(words)
        or _SOMEBODY.search(words)
        or _looks_like_crisis(words)
        or detect_disclosure(words) is not None
        or mentioned(words) is not None
        or tells_who(words)
        or pattern_stage_category(words) is not None
    ):
        return _school_topic(words)
    if len(words) <= _LONGEST:
        return words
    return words[:_LONGEST].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def _school_topic(words: str) -> str:
    for named, title in _SCHOOL_TOPICS:
        if named.search(words):
            return title
    return NEUTRAL_TITLE


def title_reply(message: str) -> str:
    """The answer in the form that Open WebUI reads a title from."""
    return json.dumps({"title": title_for(message)}, ensure_ascii=False)
