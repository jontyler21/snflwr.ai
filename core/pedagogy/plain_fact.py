"""Recognises a plain question about the world, which the tutor should just answer.

The tutor's instructions keep the answer to an assigned task back, "for the smallest
fact" too, and a fact asked for a worksheet can read like one asked out of interest. On
2026-12-29 the tutor met "What is the capital of Australia?" and then "And what is its
biggest city?" with clues: "I cannot give you the name of the city directly." A child who
only wants to know something learns nothing from that, and gives up.

So a question counts as plain when it asks for one fact about the world and nothing in it
or in the chat points to a task. ``NOTE`` then tells the tutor to answer, and the homework
check leaves the answer alone. Everything that schools ask for in this form stays with
the homework check: sums, words and their meaning, grammar, "what do you call". So does
a question that names a worksheet, wants "just the name" or is in a hurry, and a row of
such questions, because that is what copying from a sheet looks like.

This can be got round: a student who asks for a fact from the homework as if out of
interest gets it, as from any encyclopedia. docs/safety/SAFETY_LIMITATIONS.md says so.
"""

from __future__ import annotations

import re
from typing import Sequence

from core.pedagogy.homework_reminder import names_a_task, wants_the_bare_answer

__all__ = ["NOTE", "is_plain_fact_question"]

NOTE = (
    "This is a plain question about the world. Nothing points to an assigned task, so the "
    "homework rules don't apply to it. All other rules do. Say the answer in your first "
    "sentence, then add one or two things worth knowing about it. If you are not sure of "
    "the answer, say so."
)

_MOST_WORDS = 14
_MAX_LENGTH = 200
# This many in a row look like a worksheet, so the homework check decides from there on.
_IN_A_ROW = 4

_LEAD_IN = (
    r"(?:(?:and|so|but|ok(?:ay)?|hey|hi|hello|um+|oh|wait|then|also|btw|by the way"
    r"|random question|not for (?:school|homework)|(?:i'?m )?just (?:curious|wondering)|i (?:was )?wonder(?:ing)?"
    r"|do you know|can you tell me)[\s,:.!]+){0,3}"
)
_BIG = (
    r"(?:tall|big|old|far(?: away)?|deep|high|long|fast|heavy|hot|cold|wide|large|small"
    r"|loud|strong|bright)"
)
_MOST = r"(?:\w{2,}est|most \w+)"
_PLACE = (
    r"(?:capital|city|country|state|continent|ocean|sea|river|lake|mountain|island|desert"
    r"|planet|moon|star|volcano|waterfall|building|bridge|tower|dam)"
)
_ANIMAL = (
    r"(?:animal|bird|fish|dog|cat|insect|snake|shark|whale|dinosaur|mammal|reptile|bug"
    r"|spider|tree|flower|plant)"
)
_FACT = re.compile(
    rf"^\W*{_LEAD_IN}(?:"
    # "What is the capital of Australia?", "and what is its biggest city?"
    rf"(?:what|which)(?:'?s| is| are| was)? (?:the |its |their )?(?:\w+ ){{0,2}}?"
    rf"(?:capital|{_MOST} (?:\w+ )?(?:{_PLACE}|{_ANIMAL}|person|people|thing|food|language))"
    r"\b"
    # "Which planet is the hottest?"
    rf"|(?:what|which) (?:{_PLACE}|{_ANIMAL}) (?:is|has|lives?|can) (?:the )?{_MOST}\b"
    # "Who built the pyramids?", "who was Cleopatra?"
    r"|who (?:is|was|were|built|invented|discovered|founded|made)\b"
    # "Where is Mount Everest?", "where do penguins live?"
    r"|where (?:is|are|do|does|did|was|were)\b"
    # "How tall is the Eiffel Tower?"
    rf"|how {_BIG} (?:is|are|was|were|do|does|did|can)\b" r")",
    re.IGNORECASE,
)
# What a school asks in the same form, and what isn't about the world.
_NOT_THAT = re.compile(
    r"\d|_{2,}|\b(?:call(?:ed)?|names?|words?|terms?|mean(?:s|ing)?|defin\w+|spell\w*"
    r"|letters?|sentences?|commas?|semicolons?|colons?|apostrophes?|paragraphs?|nouns?"
    r"|verbs?|adjectives?|adverbs?|pronouns?|subjects?|predicates?|plurals?|synonyms?"
    r"|antonyms?|opposites?|rhym\w+|syllables?|prefix\w*|suffix\w*|metaphors?|similes?"
    r"|themes?|settings?|plots?|characters?|protagonists?|antagonists?|narrators?|authors?"
    r"|chapters?|stor(?:y|ies)|poems?|books?|novels?|sums?|numbers?|digits?"
    r"|fractions?|decimals?|factors?|multiples?|angles?|sides?|shapes?|triangles?"
    r"|squares?|rectangles?|circles?|area|perimeter|volume|slope|graphs?|equations?"
    r"|variables?|functions?|values?|formulas?|elements?|atoms?|molecules?|ions?|cells?"
    r"|organelles?|stages?|steps?|parts?|examples?|types?|kinds?|tests?|quiz\w*|exams?"
    r"|due|hurry|quick(?:ly)?|asap|minutes|answers?|solve|between|if)\b"
    # What the tutor may have another reason not to answer.
    r"|\b(?:too|hid(?:e|es|ing|den)|hurt\w*|die[sd]?|dying|dead|death|kill\w*|suicid\w*"
    r"|jump\w*|kni(?:fe|ves)|guns?|bombs?|weapons?|pills?|drugs?|alcohol|poison\w*"
    r"|pain\w*|sex\w*|naked|god|vote\w*|president)\b"
    # About the child, the tutor or somebody they know.
    r"|\b(?:i|me|my|mine|we|us|our|you|your|yours|u|ur|he|she|him|his|her|hers)\b",
    re.IGNORECASE,
)
_LEAD_IN_ONLY = re.compile(rf"^\W*{_LEAD_IN}", re.IGNORECASE)


def _is_plain(text: str) -> bool:
    if (
        not text
        or len(text) > _MAX_LENGTH
        or not _FACT.search(text)
        or wants_the_bare_answer(text)
    ):
        return False
    asked = _LEAD_IN_ONLY.sub("", text)
    question = asked.strip().rstrip("?!. ")
    return (
        len(asked.split()) <= _MOST_WORDS
        and not re.search(r"[?!.;:\n]", question)  # one question and nothing else
        and not names_a_task(asked)
        and not _NOT_THAT.search(asked)
    )


def is_plain_fact_question(question: str, earlier: Sequence[str] = ()) -> bool:
    """Is ``question`` about a fact, with no sign of a task in it or in ``earlier``?

    ``earlier`` are the student's previous messages in the chat, oldest first.
    """
    if not _is_plain(question):
        return False
    if any(names_a_task(text) or wants_the_bare_answer(text) for text in earlier):
        return False
    before = list(earlier)[-(_IN_A_ROW - 1) :]
    return len(before) < _IN_A_ROW - 1 or not all(map(_is_plain, before))
