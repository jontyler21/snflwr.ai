"""Mistakes in the tutor's own example that need more than one sum to see.

``arith_check`` settles "6 x 4 = 26" and ``algebra_check`` whether x = 7 solves an
equation. In the tests of 1.6.0 and after, most of the wrong examples that got through
were of another kind. The tutor picks numbers at random and one of its steps doesn't
follow, often the same one again and again:

  a line          "through (1, 3) and (2, 5) ... the equation is y = 2x + 3"
  an equation     "5x + 3 = 2x + 15. Subtract 2x. This leaves 3x + 3 = 13"
  a derivative    "the derivative of x^4 is 4x"
  borrowing       "you cannot take 3 from 3", or "there are no tens" in 4,031
  place value     "in 862 the 6 is ones"
  a cross         "crossing TT with Tt: three out of four are TT"
  counting back   "9 take away 3, count back: 8, 7"

Each is settled by putting the example's own numbers in. Like the other checks, these
speak only when they are sure, and what they can't read completely they leave alone.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from itertools import product
from typing import Callable, List, Optional, Tuple

from core.pedagogy.algebra_check import (
    Equation,
    Run,
    is_an_assignment,
    root_of_linear,
    satisfies,
    wrong_derivative,
)

__all__ = ["wrong_step"]

# Text that ``normalise`` has read, so there are no thousands commas in it.
_INT = r"\d{1,9}"
_NUM = rf"{_INT}(?:\.\d{{1,9}})?"

# -- an equation that doesn't follow ------------------------------------------

_LEADS_TO = re.compile(
    r"\b(?:leaves?|leaving|left|gets?|gives?|giving|becomes?|simplif\w+|reduces?|makes?"
    r"|turns?|results?|have|so|then|means|now|is)\b"
    r"(?:\s+(?:to|into|in|you|us|it|that|this|with|is|the|equation|new|just)\b){0,4}[\s:,]*$",
    re.IGNORECASE,
)
_ANOTHER_ONE = re.compile(
    r"\?|\b(?:examples?|different|another|other|your|yours|consider|imagine|suppose|if|try"
    r"|instead|wrong|not|mistake\w*|incorrect\w*|forg[eo]t\w*|without|wrote|went|unless"
    r"|either|or|both(?! sides)|each(?! side))\b|n't\b",
    re.IGNORECASE,
)


def _broken_step(text: str, runs: List[Run]) -> Optional[str]:
    """ "5x + 3 = 2x + 15 ... leaves 3x + 3 = 13": its solution doesn't solve the first."""
    before: Optional[Tuple[Run, Equation]] = None
    for run in runs:
        if len(run.sides) != 2:
            continue
        equation = run.equations[0]
        if len(equation.letters) != 1 or is_an_assignment(equation):
            before = None
            continue
        if before is not None and before[1].letters == equation.letters:
            gap = text[before[0].end : run.start]
            root = root_of_linear(equation)
            if (
                root is not None
                and _LEADS_TO.search(gap)
                and not _ANOTHER_ONE.search(gap)
                and satisfies(before[1], {next(iter(equation.letters)): root}) is False
            ):
                return f"{before[1].text}, then {equation.text}"
        # "If x = 5, then x = 5 * 3 - 2" goes on with a new value of x.
        given = equation.left[0] == "var" and equation.right[0] == "num"
        before = None if given else (run, equation)
    return None


# -- a line that misses its points --------------------------------------------

_POINT = rf"\(\s*(-?{_NUM})\s*,\s*(-?{_NUM})\s*\)"
_THROUGH_TWO = re.compile(
    rf"\b(?:through|passes|passing|points?|connects?|connecting|between)\b[^.?!()]{{0,40}}"
    rf"{_POINT}\s*(?:,\s*)?and\s*{_POINT}",
    re.IGNORECASE,
)
_ANOTHER_LINE = re.compile(
    r"\?|\b(?:different|another|other|second|your|yours|instead|not|parallel|perpendicular"
    r"|now)\b|n't\b",
    re.IGNORECASE,
)


def _line_misses_a_point(text: str, runs: List[Run]) -> Optional[str]:
    for match in _THROUGH_TWO.finditer(text):
        numbers = [float(n) for n in match.groups()]
        for run in runs:
            if run.start < match.end() or len(run.sides) != 2:
                continue
            if _ANOTHER_LINE.search(text, match.end(), run.start):
                break
            equation = run.equations[0]
            if equation.letters != {"x", "y"}:
                continue
            for x, y in (numbers[:2], numbers[2:]):
                if satisfies(equation, {"x": x, "y": y}) is False:
                    return f"{equation.text} for a line through ({x:g}, {y:g})"
    return None


# -- borrowing and place value ------------------------------------------------

_PLACES = {
    "ones": 0,
    "tens": 1,
    "hundreds": 2,
    "thousands": 3,
    "tenths": -1,
    "hundredths": -2,
    "thousandths": -3,
}
_PLACE = r"(ones|tens|hundreds|thousands|tenths|hundredths|thousandths)"
_CANNOT_TAKE = re.compile(
    r"\b(?:cannot|can't|can’t|can not) (?:take|subtract) (\d) (?:away )?from (\d)"
    rf"(?![\d.])(?: in the {_PLACE}\b)?",
    re.IGNORECASE,
)
_A_SUBTRACTION = re.compile(
    rf"(?<![\d.])({_INT}) ?(?:-|minus|take away) ?({_INT})(?![\d]|\.\d)", re.IGNORECASE
)
_THERE_ARE_NO = re.compile(
    rf"\b(?:because|since|as) there are no {_PLACE}\b(?! (?:left|to|after))",
    re.IGNORECASE,
)


def _digit(number: str, place: str) -> Optional[str]:
    """The digit at a place, None if the number isn't written that far."""
    whole, _, decimals = number.partition(".")
    at = _PLACES[place.lower()]
    digits, index = (whole[::-1], at) if at >= 0 else (decimals, -at - 1)
    return digits[index] if index < len(digits) else None


def _wrong_borrowing(text: str, _runs: List[Run]) -> Optional[str]:
    # Without the "13 - 8" of a single column.
    sums = [m for m in _A_SUBTRACTION.finditer(text) if len(m[2]) > 1]
    starts = [found.start() for found in sums]

    def talked_about(at: int) -> Optional[re.Match]:
        """The subtraction that was named last before this place."""
        index = bisect_left(starts, at)
        return sums[index - 1] if index else None

    for match in _CANNOT_TAKE.finditer(text):
        take, top, place = match.groups()
        if int(take) <= int(top):
            return match.group()
        if place and (task := talked_about(match.start())):
            upper, lower = (_digit(number, place) for number in task.groups())
            # The digit on top may already have lent one to the place before.
            if lower != take or upper not in (top, str(int(top) + 1)):
                return f"{match.group()}, in {task.group()}"
    for match in _THERE_ARE_NO.finditer(text):
        task = talked_about(match.start())
        if task and _digit(task[1], match[1]) not in ("0", None):
            return f"there are no {match[1]} in {task[1]}"
    return None


_IN_A_NUMBER = re.compile(
    rf"\b(?:in|for|of) (?:the number )?(?<![\d.])({_NUM})(?![\d/%]|\.\d),? ",
    re.IGNORECASE,
)
_DIGIT_IS = re.compile(
    rf"\bthe (\d)(?:'s)? (?:is|stands|sits)(?: (?:in|for|at))?(?: the)? {_PLACE}\b",
    re.IGNORECASE,
)
_THE_DIGIT_OF = re.compile(rf"\bthe (\d) {_PLACE}\b", re.IGNORECASE)
_DECIMAL = re.compile(r"(?<![\d.])\d+\.\d+(?!\d|\.\d)")
_SENTENCE = re.compile(r"[^.!?]*(?:\.\d[^.!?]*)*[.!?]?")


def _wrong_place(text: str, _runs: List[Run]) -> Optional[str]:
    """ "In 862 the 6 is ones", and "the 4 ones" when 2.4 and 0.05 are added."""
    for match in _SENTENCE.finditer(text):
        sentence = match.group()
        named = list(_IN_A_NUMBER.finditer(sentence))
        if len(named) == 1 and len(named[0][1]) > 1:
            for claim in _DIGIT_IS.finditer(sentence, named[0].end()):
                if _digit(named[0][1], claim[2]) != claim[1]:
                    return f"{claim.group()} in {named[0][1]}"
        decimals = _DECIMAL.findall(sentence)
        if len(decimals) > 1:
            for claim in _THE_DIGIT_OF.finditer(sentence):
                if all(_digit(n, claim[2]) != claim[1] for n in decimals):
                    return f"{claim.group()} in {' and '.join(decimals)}"
    return None


# -- a cross of two parents ---------------------------------------------------

# Both letters are the same gene: "Tt", "TT" or "tt".
_PAIR = r"(?<![A-Za-z])([A-Za-z])((?i:\{}))(?![A-Za-z])"
_CROSSED = re.compile(
    _PAIR.format(1) + r"\)?(?: [a-z]+){0,3} ?(?P<sign>with|x|X|\*|and) "
    r"(?:[a-z]+ ){0,5}\(?" + _PAIR.format(4)
)
_PARENTS = re.compile(r"\b(?:cross\w*|parents?|between|plants?|genotypes?)\b", re.I)
_RESULTS = re.compile(r"\b(?:offspring|box\w*|squares?|results?|get|children)\b", re.I)
_COUNTS = {"none": 0, "one": 1, "two": 2, "three": 3, "four": 4}
_OUT_OF_FOUR = re.compile(
    r"\b(?P<count>(?i:\d|none|one|two|three|four))(?: out)? of (?:the )?(?:4|four)\b"
    r"(?: (?:boxes|squares|offspring|children|results|outcomes))?"
    r" (?:are|is|will be|would be|have|show|contain) " + _PAIR.format(2)
)


def _wrong_cross(text: str, _runs: List[Run]) -> Optional[str]:
    crosses = []
    for match in _CROSSED.finditer(text):
        around = text[max(0, match.start() - 40) : match.end()]
        named = match["sign"] != "and" or not _RESULTS.search(around)
        if named and _PARENTS.search(around):
            crosses.append(match)
    starts = [cross.start() for cross in crosses]
    for claim in _OUT_OF_FOUR.finditer(text):
        index = bisect_left(starts, claim.start())
        if not index:
            continue
        a, b, _, c, d = crosses[index - 1].groups()
        if a.lower() != c.lower() or a.lower() != claim[2].lower():
            continue
        boxes = ["".join(sorted(pair)) for pair in product((a, b), (c, d))]
        said = claim["count"].lower()
        count = _COUNTS[said] if said in _COUNTS else int(said)
        if boxes.count("".join(sorted(claim[2] + claim[3]))) != count:
            return f"{claim.group()} for {a}{b} with {c}{d}"
    return None


# -- counting on and counting back --------------------------------------------

_COUNTING = re.compile(
    rf"(?<![\d.])({_INT}) ?(\+|plus|-|minus|take away) ?({_INT})(?![\d.]\d|\d)[^.?!:\d]{{0,30}}"
    rf"(?:start(?:ing)? (?:at|with|from) \1 and )?count(?:ing)? (?:back|down|up|on)"
    rf"[^.?!:\d]{{0,30}}(?:\3 (?:more|times|blocks|steps|numbers))?: ((?:{_INT}, )+(?:and )?{_INT})"
    r"(?!\d|, |\.\.)",
    re.IGNORECASE,
)


def _miscounted(text: str, _runs: List[Run]) -> Optional[str]:
    for match in _COUNTING.finditer(text):
        first, sign, second, listed = match.groups()
        adds = sign.lower() in ("+", "plus")
        result = int(first) + (int(second) if adds else -int(second))
        numbers = [int(n) for n in re.findall(r"\d+", listed)]
        step = 1 if adds else -1
        in_order = all(
            b - a == step for a, b in zip(numbers, numbers[1:], strict=False)
        )
        if in_order and numbers[-1] != result:
            return f"{first} {sign} {second}: {listed}"
    return None


_CHECKS: Tuple[Callable[[str, List[Run]], Optional[str]], ...] = (
    _broken_step,
    _line_misses_a_point,
    wrong_derivative,
    _wrong_borrowing,
    _wrong_place,
    _wrong_cross,
    _miscounted,
)


def wrong_step(text: str, runs: List[Run]) -> Optional[str]:
    """The words of the first mistake found in an example, or None.

    ``text`` has gone through ``normalise``, and ``runs`` are the stretches of mathematics
    in it, without those that repeat what the student wrote.
    """
    for check in _CHECKS:
        if found := check(text, runs):
            return " ".join(found.split())
    return None
