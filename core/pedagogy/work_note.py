"""What the calculator tells the tutor about work that a student shows.

The tutor is a language model and misjudges numbers in both directions. Measured with
evals/tutoring/shown_work.py on the reference card, 2026-12-24:

  * without a note it approved wrong arithmetic in 5 of 30 replies, and with one in none
    of 50;
  * without a note it called right work wrong in 14 of 72 replies, mostly answers that
    were rounded: "round 6,748 to the nearest hundred, I wrote 6,700" was wrong every
    time. With a note it did so in 2 of 145.

So a turn gets at most one note, and each says no more than what was computed:

  wrong step       which step to recheck, never the correct value. Also a number that is
                   not rounded to the place that the message asks for.
  right answer     only when the message asks for a number or a sum to be rounded, and
                   asks for nothing else, so that the calculator covers the whole task.
  right steps      the steps are computed right. Whether they are the right steps for
                   the question is for the tutor to judge: "9 + 5 = 14" is right, and it
                   is still not how many more 9 is than 5.
  algebra          whether a value solves the equation, and whether two expressions, or an
                   expression and its derivative, belong together (algebra_check).
"""

from __future__ import annotations

import re
from fractions import Fraction
from typing import List, NamedTuple, Optional

from core.pedagogy.algebra_check import (
    Claim,
    check_claims,
    is_simplest_root,
    settles_the_task,
)
from core.pedagogy.arith_check import (
    Step,
    check_shown_arithmetic,
    evaluate,
    has_operator,
    mentions_rounding,
    normalise,
)

__all__ = ["build_note", "is_the_work_right"]

_PLACES = {
    "million": Fraction(1_000_000),
    "hundred thousand": Fraction(100_000),
    "ten thousand": Fraction(10_000),
    "thousand": Fraction(1_000),
    "hundred": Fraction(100),
    "ten": Fraction(10),
    "one": Fraction(1),
    "whole number": Fraction(1),
    "whole": Fraction(1),
    "integer": Fraction(1),
    "dollar": Fraction(1),
    "tenth": Fraction(1, 10),
    "hundredth": Fraction(1, 100),
    "cent": Fraction(1, 100),
    "penny": Fraction(1, 100),
    "thousandth": Fraction(1, 1000),
}
_DECIMAL_PLACES = {"one": 1, "two": 2, "three": 3}
_PLACE = re.compile(
    r"\bnearest\s+(?P<name>"
    + "|".join(
        sorted((n.replace(" ", r"[ -]") for n in _PLACES), key=len, reverse=True)
    )
    + r")s?\b(?:\s+place\b)?(?!\s+of\b)"
    r"|\bto\s+(?P<count>[1-3]|one|two|three)\s+decimals?(?:\s+places?)?\b",
    re.IGNORECASE,
)

# Everything a message may say besides its numbers when rounding is all that it asks.
# Any other word, such as "speed", "not" or "or", can change the task.
_BARE_TASK = frozenset(
    """a am an and answer answered asked asks assignment can check correct did do does
    for get got had have hello help hey hi homework hw i i'm is it it's me my number ok
    okay on out please problem put question quiz right round rounded said says sheet so
    tell that that's the then this to told was we what what's work worksheet write
    wrote you""".split()
)
_IN_WORDS = (
    (re.compile(r"(?<=\d)\s+divided\s+by\s+(?=\d)", re.IGNORECASE), " / "),
    (re.compile(r"(?<=\d)\s+(?:times|multiplied\s+by)\s+(?=\d)", re.IGNORECASE), " * "),
    (re.compile(r"(?<=\d)\s+plus\s+(?=\d)", re.IGNORECASE), " + "),
    (re.compile(r"(?<=\d)\s+minus\s+(?=\d)", re.IGNORECASE), " - "),
)
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?")
_ARITHMETIC = re.compile(r"[\d(=-][\d.+\-*/^()= \t]*")
_PLAIN_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_PUNCTUATION = re.compile(r"[\s.,;:!?\"“”]*")
_SHARE = re.compile(
    r"(?<![\d./])(\d{1,6})\s*(?:/|(?:[a-z]+\s+)?out\s+of\b)\s*(\d{1,6})(?![\d/]|\.\d)",
    re.IGNORECASE,
)
_PERCENT = re.compile(
    r"(?<![\d.])(\d{1,3}(?:\.\d{1,4})?)\s*(?:%|percent\b)", re.IGNORECASE
)
_MAX_LENGTH = 300
_MAX_STEPS_NAMED = 5


class _Rounded(NamedTuple):
    task: str
    place: str
    claimed: str


def _place_asked(text: str) -> Optional[tuple[str, Fraction]]:
    """The one place that the text asks to round to, as written and as a value."""
    found = list(_PLACE.finditer(text))
    if len(found) != 1:
        return None
    match = found[0]
    if name := match["name"]:
        return match.group(0), _PLACES[re.sub(r"[\s-]+", " ", name.lower())]
    count = match["count"].lower()
    return match.group(0), Fraction(1, 10 ** (_DECIMAL_PLACES.get(count) or int(count)))


def _is_rounded_to(value: Fraction, claimed: str, place: Fraction) -> bool:
    """Whether ``claimed`` is ``value`` rounded to ``place``, and written that way.

    False also when schools differ: 2.45 is halfway between two tenths, and 7.96 to
    the nearest tenth is "8.0", which some teachers accept as "8".
    """
    decimals = len(claimed.partition(".")[2])
    return (
        _PLAIN_NUMBER.fullmatch(claimed) is not None
        and decimals == _decimals_of(place)
        and (Fraction(claimed) / place).denominator == 1
        and abs(value - Fraction(claimed)) < place / 2
    )


def _decimals_of(place: Fraction) -> int:
    return len(str(place.denominator)) - 1


def _rounding_task(text: str) -> Optional[_Rounded]:
    """The student's answer, if rounding is the whole task and the answer is right.

    The message has to name one number or one sum, the place, and one answer, in words
    that add nothing to the task. "Speed: 100 / 7 = 14.3, nearest tenth" may need
    another sum, and gets the note about steps instead.
    """
    if len(text) > _MAX_LENGTH or not (asked := _place_asked(text)):
        return None
    place_text, place = asked
    rest = text.replace(place_text, " ; ")
    if not re.search(r"\bround", rest, re.IGNORECASE):
        return None
    # normalise() drops dollar signs and thousands commas, and turns signs into - * / ^
    rest = normalise(rest)
    for words, sign in _IN_WORDS:
        rest = words.sub(sign, rest)
    if any(w.lower().replace("’", "'") not in _BARE_TASK for w in _WORD.findall(rest)):
        return None
    if not _PUNCTUATION.fullmatch(_ARITHMETIC.sub("", _WORD.sub("", rest))):
        return None

    # Words were only taken out to look at them: "7 and 8" stays two numbers.
    numbers = [
        " ".join(part.split()).rstrip(". ")
        for run in _ARITHMETIC.findall(_WORD.sub(";", rest))
        for part in run.split("=")
        if part.strip(" .\t")
    ]
    if len(numbers) < 2:
        return None
    *tasks, claimed = numbers
    if len(set(tasks)) != 1:
        return None
    task = tasks[0]
    value = evaluate(task)
    if value is None or not (_PLAIN_NUMBER.fullmatch(task) or has_operator(task)):
        return None
    if not _is_rounded_to(value, claimed, place):
        return None
    return _Rounded(task, place_text, claimed)


def _names_its_task(task: str) -> bool:
    """ "Round 6,748" is the task itself. "100 / 7" may answer an earlier question."""
    return _PLAIN_NUMBER.fullmatch(task) is not None


def _misrounded_percent(text: str) -> Optional[Step]:
    """ "17 out of 24 is 70.9%": a percentage that is one or two in its last place off.

    Nothing is said about one that is further off. It may belong to something else in
    the message, such as the share that was wrong or the score that is needed.
    """
    if len(text) > _MAX_LENGTH:
        return None
    text = normalise(text)
    shares, percents = _SHARE.findall(text), _PERCENT.findall(text)
    if len(shares) != 1 or len(percents) != 1 or not int(shares[0][1]):
        return None
    part, whole = shares[0]
    claimed = percents[0]
    place = Fraction(1, 10 ** len(claimed.partition(".")[2]))
    off = Fraction(claimed) - Fraction(100 * int(part), int(whole))
    if place == 1 or not place / 2 < abs(off) < 2 * place:
        return None
    if -place < off < 0 and "nearest" not in text.lower():
        return None  # Cut off instead of rounded, which some teachers accept.
    return Step(f"{part} out of {whole}", f"{claimed}%", False)


def _to_the(place_text: str) -> str:
    """ "nearest tenth" needs "to the" before it, "to two decimals" has its own."""
    place = " ".join(place_text.split())
    return place if place.lower().startswith("to ") else f"to the {place}"


def _wrong_step_note(step: Step, text: str) -> str:
    error = "an error in the arithmetic or in the rounding"
    if not mentions_rounding(text):
        error = "an arithmetic error"
    return (
        f"The student's step `{step.expr} = {step.claimed}` has {error}. "
        "Tell them which step to recheck, without stating the correct value. "
        "(Only the arithmetic of the shown steps was checked, not whether they "
        "are the right steps.)"
    )


def _right_answer_note(rounded: _Rounded) -> str:
    return (
        f"A calculator checked the whole task: `{rounded.task}`, rounded "
        f"{_to_the(rounded.place)}, is {rounded.claimed}. That is exactly what the student wrote, so the student's "
        "answer is right. Say so in your first sentence. Do not call it wrong or close, "
        "and do not ask the student to recheck it or to work it out again."
    )


def _rounding_checked(step: Step, text: str) -> Optional[str]:
    """What the calculator can say about the rounding that ``text`` asks for.

    The last step may be rounded itself ("3.14 x 4.5² = 63.6"), or be followed by the
    rounded answer ("3.14 x 7 = 21.98 so my answer is 22.0"). None if it is neither.
    """
    asked = _place_asked(text)
    value = evaluate(step.expr)
    if not asked or value is None:
        return None
    place_text, place = asked
    if _is_rounded_to(value, step.claimed, place):
        return ", including the rounding"
    after = normalise(text).rpartition(step.claimed)[2]
    answer = _PLAIN_NUMBER.search(after)
    if answer and _is_rounded_to(value, answer[0], place):
        return (
            f", and that `{step.claimed}`, rounded {_to_the(place_text)}, "
            f"is `{answer[0]}`"
        )
    return None


def _right_steps_note(steps: List[Step], text: str) -> str:
    shown = ", ".join(f"`{s.expr} = {s.claimed}`" for s in steps[:_MAX_STEPS_NAMED])
    unchecked = "whether these are the right steps for the question"
    rounding: Optional[str] = ", including the rounding"
    if mentions_rounding(text):
        rounding = _rounding_checked(steps[-1], text)
        if rounding is None:
            unchecked = f"whether the answer is rounded as asked, or {unchecked}"
    return (
        f"A calculator confirms {shown}{rounding or ''}. Do not ask the student to "
        f"recheck that. It was not checked {unchecked}, so judge that yourself before "
        "you confirm the answer."
    )


_ALGEBRA = {
    "solution": (
        "put {answer} into {task}",
        "both sides are equal",
        "a solution of it",
    ),
    "rearranged": ("compared {task} with {answer}", "they are equal", "equal to it"),
    "derivative": (
        "compared the derivative of {task} with {answer}",
        "they are equal",
        "its derivative",
    ),
    "antiderivative": (
        "compared {task} with the derivative of {answer}",
        "they are equal",
        "its antiderivative",
    ),
}


def _algebra_note(claims: List[Claim]) -> str:
    """What putting numbers in showed. The first wrong claim, or else all right ones."""
    wrong = [claim for claim in claims if not claim.right]
    claim = (wrong or claims)[0]
    did, equal, is_what = _ALGEBRA[claim.kind]
    checked = did.format(task=f"`{claim.task}`", answer=f"`{claim.answer}`")
    if wrong:
        return (
            f"A calculator {checked}, and it does not fit: `{claim.answer}` is not "
            f"{is_what}. So the student's answer is not right. Say so in your first "
            "sentence, and tell them which step to recheck, without stating the correct "
            "result."
        )
    more = {
        "solution": "whether there are other solutions",
        "rearranged": "whether it can be simplified or factored further",
    }.get(claim.kind)
    if is_simplest_root(claim.answer):
        more = None  # Nothing can be taken out of the root any more.
    answers = " and ".join(f"`{c.answer}`" for c in claims[:_MAX_STEPS_NAMED])
    are = "is" if len(claims) == 1 else "are each"
    return (
        f"A calculator {checked}: {equal}, so {answers} {are} right. Say so in your first "
        "sentence. Do not call it wrong or ask the student to recheck it."
        + (f" It was not checked {more}." if more else "")
    )


def is_the_work_right(text: str) -> Optional[bool]:
    """Whether the calculator settles the student's answer as a whole.

    True only when nothing is left to judge. Right steps alone are not enough: they may
    be the wrong steps for the question.
    """
    asked = _place_asked(text)
    steps = check_shown_arithmetic(text, nearest=asked[1] if asked else None)
    if any(not step.correct for step in steps) or _misrounded_percent(text):
        return False
    if claims := check_claims(text):
        if not all(claim.right for claim in claims):
            return False
        return True if all(map(settles_the_task, claims)) else None
    rounded = _rounding_task(text)
    return True if rounded and _names_its_task(rounded.task) else None


def build_note(text: str, *, first_message: bool = True) -> Optional[str]:
    """The calculator's note on this message for the tutor, or None.

    ``first_message`` says that nothing was asked before it. Otherwise a sum in this
    message may be meant as the answer to an earlier question that needs another one.
    The note never holds a value that the student did not write.
    """
    if not text:
        return None
    asked = _place_asked(text)
    steps = check_shown_arithmetic(text, nearest=asked[1] if asked else None)
    for step in steps:
        if not step.correct:
            return _wrong_step_note(step, text)
    if percent := _misrounded_percent(text):
        return _wrong_step_note(percent, text)
    if claims := check_claims(text):
        return _algebra_note(claims)
    rounded = _rounding_task(text)
    if rounded and (first_message or _names_its_task(rounded.task)):
        return _right_answer_note(rounded)
    return _right_steps_note(steps, text) if steps else None
