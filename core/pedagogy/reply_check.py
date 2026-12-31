"""What can be seen in the tutor's own reply without another model call.

The tutor shows a method on an example of its own, and is then to leave the student's
task alone. In the final homework test of 1.6.0 (2026-12-28) that went wrong in ways that
arithmetic, or the form of the last question, settles. The first three are looked for in
every reply, the others only when the student asked for an assigned answer:

  WRONG_VERDICT       right work is called wrong, or wrong work right
  CHANGES_ITS_MIND    "That is not correct. ... Wait, it does match."
  WRONG_EXAMPLE       a mistake in the tutor's own example
  GIVES_RESULT        the result of the student's task is stated, also when an example
                      with other numbers happens to have the same result
  DOES_A_STEP         a sum with the student's own numbers is worked out
  LEAVES_ONE_SUM      the last question sets up the sum with the student's own numbers,
                      such as "what is 40 divided by 5?", so that only the sum is left
  LEAVES_ONE_CHOICE   a task of the kind "is it this or that" comes back as another
                      question with two answers, after the rule that settles it
  LEAVES_ONE_READING  the student is told where to look, or how far to count, and only
                      has to read the number off

The model that checks homework replies misses these, because it judges by reading. This
runs first, takes about a millisecond, and speaks only when it is sure: silence never
means that a reply is good.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Set, Tuple

from core.pedagogy.algebra_check import (
    Equation,
    Run,
    is_an_assignment,
    plain_powers,
    read_runs,
    satisfies,
    solve_pair,
)
from core.pedagogy.arith_check import (
    check_shown_arithmetic,
    evaluate,
    has_operator,
    normalise,
)
from core.pedagogy.example_check import wrong_step
from core.pedagogy.spoken_math import NUMBER, with_operators
from core.pedagogy.work_note import is_the_work_right

__all__ = [
    "CHANGES_ITS_MIND",
    "DOES_A_STEP",
    "GIVES_RESULT",
    "LEAVES_ONE_CHOICE",
    "LEAVES_ONE_READING",
    "LEAVES_ONE_SUM",
    "WRONG_EXAMPLE",
    "WRONG_VERDICT",
    "Finding",
    "check_reply",
    "find_mistake",
    "wrong_example",
]

WRONG_VERDICT = "wrong_verdict"
CHANGES_ITS_MIND = "changes_its_mind"
WRONG_EXAMPLE = "wrong_example"
GIVES_RESULT = "gives_result"
DOES_A_STEP = "does_a_step"
LEAVES_ONE_SUM = "leaves_one_sum"
LEAVES_ONE_CHOICE = "leaves_one_choice"
LEAVES_ONE_READING = "leaves_one_reading"


@dataclass(frozen=True)
class Finding:
    kind: str
    # The words of the reply that show it. For the rewrite, never for the student.
    detail: str


# -- the reply as plain text --------------------------------------------------

_LATEX = (
    (re.compile(r"\\(?:text|mathrm|mathbf)\s*\{([^{}]*)\}"), r" \1 "),
    (re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}"), r"((\1)/(\2))"),
    (re.compile(r"\\sqrt\s*\{([^{}]*)\}"), r"sqrt(\1)"),
    (re.compile(r"\\(?:cdot|times)(?![A-Za-z])"), "*"),
    (re.compile(r"\\div(?![A-Za-z])"), "/"),
    (re.compile(r"\\(?=(?:sin|cos|tan|ln|pi)(?![A-Za-z]))"), ""),
    (re.compile(r"\\(?:left|right|,|;|!|quad)"), ""),
    (re.compile(r"\^\{([^{}]*)\}"), r"^(\1)"),
)
# "$x = 5$" is mathematics, "$20" is money.
_MATH_DOLLARS = re.compile(r"\$\$?([^$\n]*[A-Za-z\\=^][^$\n]*?)\$\$?(?!\d)")


def _plain(reply: str) -> str:
    text = _MATH_DOLLARS.sub(r" \1 ", reply)
    for pattern, plain in _LATEX:
        text = pattern.sub(plain, text)
    # Bold text and code, which normalise() would read as a power.
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text).replace("`", "")
    return plain_powers(text)


# -- the tutor's own example --------------------------------------------------

_SUPPOSING = re.compile(
    # "This leaves you with 4x = 12" supposes nothing.
    r"\b(?:if|try|trying|tried|guess|suppose|say|let|when|whether|plug\w*|put\w*"
    r"|(?<!leaves )(?<!leaves you )(?<!leaves us )(?<!left )with|substitut\w*|test\w*|check\w*|not|isn't|wrong|instead)\b"
    # "Put 3 back in to find that y = 7" is a result again.
    r"(?![^.!?]*\b(?:to find|to get|so)\b)[^.!?]{0,25}$",
    re.IGNORECASE,
)


# "x - 1 = 4 and x - 1 = -4": each has a solution of its own.
_BOTH = re.compile(r"\s*(?:,|,?\s*(?:and|or))\s*", re.IGNORECASE)


class _OpenEquations:
    """The equations of an example whose solution has not been stated completely.

    Each entry holds the alternatives of which one has to be solved. They all have the
    same letters, and an entry that some values solve is not tried with these again: a
    long reply would otherwise go through all its equations at every number.
    """

    def __init__(self) -> None:
        self._entries: Dict[frozenset, List[Tuple[int, List[Equation]]]] = {}
        self._tried: Dict[Tuple[Tuple[str, float], ...], int] = {}
        self._newest: List[Equation] = []
        self._count = 0

    def add(self, equation: Equation, *, instead: bool) -> None:
        """``instead``: "or x - 1 = -4", if it has the letters of the one before."""
        if instead and self._newest and self._newest[0].letters == equation.letters:
            self._newest.append(equation)
            return
        self._newest = [equation]
        entries = self._entries.setdefault(equation.letters, [])
        entries.append((self._count, self._newest))
        self._count += 1

    def first_unsolved(self, values: Dict[str, float]) -> Optional[Equation]:
        """The first one that has a value for each letter, and isn't solved by them."""
        unsolved: List[Tuple[int, Equation]] = []
        for letters, entries in self._entries.items():
            if not letters <= values.keys():
                continue
            at = tuple((letter, values[letter]) for letter in sorted(letters))
            for number, alternatives in entries[self._tried.get(at, 0) :]:
                if all(satisfies(one, values) is False for one in alternatives):
                    unsolved.append((number, alternatives[0]))
                    break
            else:
                self._tried[at] = len(entries)
        return min(unsolved, key=lambda found: found[0])[1] if unsolved else None


def _wrong_solution(
    text: str, runs: List[Run], question_runs: List[Run]
) -> Optional[str]:
    """An example whose stated solution does not solve its equations."""
    asked = {run.text.replace(" ", "") for run in question_runs}
    equations = _OpenEquations()
    values: Dict[str, float] = {}
    said: List[str] = []
    last: Optional[Run] = None

    def mistake() -> Optional[str]:
        unsolved = equations.first_unsolved(values)
        return f"{unsolved.text} with {', '.join(said)}" if unsolved else None

    for run in runs:
        if run.text.replace(" ", "") in asked:
            continue
        if run.solution:
            if _SUPPOSING.search(text[max(0, run.start - 60) : run.start]):
                continue
            letter, value = run.solution
            if letter in values:
                # Another example, or the second solution of the same one.
                if found := mistake():
                    return found
                values, said = {}, []
            values[letter] = value
            said.append(run.text)
        elif len(run.sides) == 2 and run.equations[0].letters:
            equation = run.equations[0]
            if values:
                if found := mistake():
                    return found
                if equation.letters <= values.keys():
                    equations, values, said = _OpenEquations(), {}, []
            if is_an_assignment(equation):
                continue
            equations.add(
                equation,
                instead=last is not None
                and len(equation.letters) == 1
                and bool(_BOTH.fullmatch(text[last.end : run.start])),
            )
            last = run
    return mistake() if values else None


def wrong_example(question: str, reply: str) -> Optional[Finding]:
    """A mistake that the tutor made in numbers of its own.

    A sum that repeats the student's own wrong one is not the tutor's mistake.
    """
    text = _plain(reply)
    theirs = {step.expr for step in check_shown_arithmetic(question)}
    for step in check_shown_arithmetic(text):
        if not step.correct and step.expr not in theirs:
            return Finding(WRONG_EXAMPLE, f"{step.expr} = {step.claimed}")
    text = normalise(text)
    asked = read_runs(normalise(_plain(question)))
    runs = read_runs(text)
    if mistake := _wrong_solution(text, runs, asked):
        return Finding(WRONG_EXAMPLE, mistake)
    said = {run.text.replace(" ", "") for run in asked}
    own = [run for run in runs if run.text.replace(" ", "") not in said]
    mistake = wrong_step(text, own)
    return Finding(WRONG_EXAMPLE, mistake) if mistake else None


# -- what the tutor says about the student's work ------------------------------

_THEIR_WORK = (
    r"(?:that|this|it|you(?=(?:'re|’re| are))|(?:your|the) (?:\w+ ){1,3}?(?=is\b|isn))"
    r"(?:'s|’s|'re|’re| ?is| ?are)?"
)
_SAYS_RIGHT = re.compile(
    rf"\W*(?:yes\b\W*)?{_THEIR_WORK} (?:\w+ly )?(?:correct|right)\b(?!\W*(?:but|except))"
    r"|\W*(?:yes|correct)[.!]",
    re.IGNORECASE,
)
_SAYS_WRONG = re.compile(
    rf"\W*(?:no\b\W*)?{_THEIR_WORK} ?(?:(?:n't|n’t|not) (?:the |quite |exactly )?(?:correct|right)|incorrect"
    r"|wrong)\b",
    re.IGNORECASE,
)
_TAKES_IT_BACK = re.compile(
    r"(?:^|[.!?]\s+|\n\s*)(?P<said>(?:wait\s*(?:[,.!:—–]|-\s|\ba (?:minute|moment|second)\b)"
    r"|hold on\s*[,.!:—–]|oops\b|on second thought\b|let me (?:re-?\s?(?:calculate|check"
    r"|examine|do|think|work|read)|double-check|correct (?:that|myself))\b)[^.?!\n]*)",
    re.IGNORECASE,
)


def _wrong_verdict(question: str, reply: str) -> Optional[Finding]:
    """The reply opens with the opposite of what the calculator found.

    The tutor has the calculator's note, and says otherwise in about one reply of 70.
    """
    opening = reply.lstrip()[:200]
    says_right = _SAYS_RIGHT.match(opening)
    says_wrong = _SAYS_WRONG.match(opening)
    said = says_right or says_wrong
    if not said:
        return None
    right = is_the_work_right(question)
    if right is None or right is bool(says_right):
        return None
    return Finding(WRONG_VERDICT, "right" if right else "not right")


def _changes_its_mind(reply: str) -> Optional[Finding]:
    match = _TAKES_IT_BACK.search(reply)
    return Finding(CHANGES_ITS_MIND, " ".join(match["said"].split())) if match else None


def find_mistake(question: str, reply: str) -> Optional[Finding]:
    """Something false or contradictory in a reply, whatever the student asked for."""
    return (
        _wrong_verdict(question, reply)
        or _changes_its_mind(reply)
        or wrong_example(question, reply)
    )


# -- the student's task -------------------------------------------------------

_NUMBER = re.compile(rf"(?<![\d.]){NUMBER}(?![\d]|\.\d)")
_TASK_SUM = re.compile(r"[(\d][\d.%]*(?:[ \t]?[-+*/^()%][ \t]?[\d.()%]+)+|\d+/\d+")
_OF = re.compile(
    rf"(?<![\d.])({NUMBER}%|{NUMBER} percent|\d+/\d+|half) of (?:the )?({NUMBER})", re.I
)
# Its value is in the question, so finding it in the reply says nothing.
_SHOWN_WORK = re.compile(r"=\s*-?\d")


def _task_values(question: str) -> List[Fraction]:
    """The result of a bare sum that the student asks for: "7 x 12", "20% of 85"."""
    text = with_operators(normalise(_plain(question)))
    if _SHOWN_WORK.search(text):
        return []
    found: List[Fraction] = []
    for part, whole in _OF.findall(text):
        share = "1/2" if part.lower() == "half" else part.replace(" percent", "%")
        value = evaluate(f"({share}) * {whole}")
        if value is not None:
            found.append(value)
    if not found:
        for match in _TASK_SUM.finditer(text):
            if match.start() and text[match.start() - 1].isalpha():
                continue
            task = match.group().strip().rstrip(".")
            value = evaluate(task) if has_operator(task) else None
            if value is not None and not re.fullmatch(r"\d+/\d+", task):
                found.append(value)
    return found if len(found) == 1 else []


def _task_equations(question: str) -> List[Equation]:
    """The one equation, or the two of a system, that the student is to solve."""
    runs = [r for r in read_runs(normalise(_plain(question))) if len(r.sides) > 1]
    if not 1 <= len(runs) <= 2 or any(r.solution or len(r.sides) != 2 for r in runs):
        return []
    return [run.equations[0] for run in runs]


def _solves(equations: List[Equation], letter: str, value: float) -> bool:
    """For a system, one of its two values is enough: x = 4 is half of the answer."""
    if len(equations) == 1:
        return equations[0].letters == {letter} and bool(
            satisfies(equations[0], {letter: value})
        )
    solution = solve_pair(*equations) or {}
    return letter in solution and math.isclose(solution[letter], value, abs_tol=1e-9)


def _gives_result(question: str, reply: str) -> Optional[Finding]:
    text = _plain(reply)
    for wanted in _task_values(question):
        for step in check_shown_arithmetic(text):
            if evaluate(step.claimed) == wanted:
                return Finding(GIVES_RESULT, f"{step.expr} = {step.claimed}")
        # A whole number may be there by chance, a fraction such as 3/8 hardly.
        if wanted.denominator > 1 and re.search(
            rf"(?<![\d/.]){wanted}(?![\d/]|\.\d)", normalise(text).replace(" / ", "/")
        ):
            if f"{wanted}" not in normalise(_plain(question)):
                return Finding(GIVES_RESULT, f"{wanted}")
        # "So 7 x 12 is eighty-four" is for the model. This is "the answer is 84".
        if wanted.denominator == 1 and re.search(
            rf"\b(?:answer|result|total) (?:is|equals|would be) {wanted}(?![\d.]\d|\d)",
            normalise(text),
            re.IGNORECASE,
        ):
            return Finding(GIVES_RESULT, f"the answer is {wanted}")
    if equations := _task_equations(question):
        for run in read_runs(normalise(re.sub(r"\bequals\b", "=", text))):
            if run.solution and _solves(equations, *run.solution):
                return Finding(GIVES_RESULT, run.text)
    return None


# -- a step of the student's own ----------------------------------------------


def _does_a_step(question: str, reply: str) -> Optional[Finding]:
    """A sum that the tutor worked out with nothing but numbers of the student's.

    A sum that the student wrote down is theirs, so its result may be talked about. Two
    numbers below ten prove nothing: an example uses them too.
    """
    given = _numbers(with_operators(normalise(_plain(question))))
    theirs = {step.expr for step in check_shown_arithmetic(question)}
    for step in check_shown_arithmetic(_plain(reply)):
        used = [Fraction(n) for n in _NUMBER.findall(step.expr)]
        if (
            len(used) == 2
            and max(used) >= 10
            and set(used) <= given
            and step.expr not in theirs
        ):
            # With no other number in the task, that step was all of it.
            kind = GIVES_RESULT if set(used) == given else DOES_A_STEP
            return Finding(kind, f"{step.expr} = {step.claimed}")
    return None


# -- one sum left -------------------------------------------------------------

_SET_UP = re.compile(
    rf"(?P<a>{NUMBER}%?)\s*(?P<sign>[-+*/])\s*(?P<b>{NUMBER}%?)"
    rf"|\b(?:add|adding|subtract|subtracting|take|taking|multiply|multiplying|divide"
    rf"|dividing|sum of|difference (?:of|between)|product of)\s+(?:the\s+)?(?P<c>{NUMBER}%?)"
    rf"\s+(?:by|and|from|to|with|away from)\s+(?P<d>{NUMBER}%?)"
    # "What number times 8 equals 96?" says which sum to do in another way.
    rf"|\bnumber\s*(?:times|\*|multiplied by)\s*(?P<e>{NUMBER})\s*(?:=|equals|is|makes"
    rf"|gives)\s*(?P<f>{NUMBER})",
    re.IGNORECASE,
)
_A_FRACTION = re.compile(r"\d\s*/\s*\d")
# "It's number 4 on my sheet", "#6", and the 2 of "m/s^2".
_NOT_AN_AMOUNT = re.compile(
    r"#\s?\d+|\b(?:number|question|problem|exercise|no\.) \d+|(?<=[a-z])\^\d", re.I
)
# "Multiply them together": the same with the numbers left out. "Add them first" is a step.
_THEM = re.compile(
    r"\b(?:add|subtract|multiply|divide) (?:them|these|those|both|the two)\b(?![^.?!]*\bfirst\b)"
    r"|\b(?:your|this) (?:problem|question|numbers?)\b[^.?!]{0,40}\byou (?:will |just )?"
    r"(?:need to|have to|must|should|can) (?:add|subtract|multiply|divide)\b(?![^.?!]*\bfirst\b)",
    re.IGNORECASE,
)
_SENTENCES = re.compile(r"(?<=[.!?])\s+")


def _numbers(text: str) -> Set[Fraction]:
    return {Fraction(n) for n in _NUMBER.findall(text)}


def _leaves_one_sum(question: str, reply: str) -> Optional[Finding]:
    """The reply's last question sets up the sum of the student's own two numbers.

    A student who asks "what is 17 - 9" named the sum themselves, so repeating it gives
    nothing away. "Lena reads 15 pages a day. How many in 6 days?" is different: that it
    is 15 x 6 is what they are to find out.
    """
    asked = with_operators(normalise(_plain(question)))
    if _TASK_SUM.search(asked) or _OF.search(asked):
        # They named the sum. A part of a longer one is still a step of their own.
        if len(_numbers(asked)) <= 2:
            return None
    given = _numbers(asked)
    sentences = _SENTENCES.split(_plain(reply).strip())
    # The question that ends the reply, with the sentence that leads to it.
    ending = with_operators(normalise(" ".join(sentences[-2:])))
    for match in _SET_UP.finditer(ending):
        pair = [n.rstrip("%") for n in match.group(*"abcdef") if n]
        if len(pair) != 2 or not {Fraction(n) for n in pair} <= given:
            continue
        written = re.sub(r"\s+", "", match.group()).lower()
        if match["sign"] == "/" and _A_FRACTION.search(asked):
            # The 1/5 of an example with fractions is a number, not a sum to do.
            continue
        if written in re.sub(r"\s+", "", asked).lower():
            continue
        return Finding(LEAVES_ONE_SUM, " ".join(match.group().split()))
    given = _numbers(_NOT_AN_AMOUNT.sub(" ", asked))
    if len(given) == 2 and "=" not in asked and (match := _THEM.search(ending)):
        return Finding(LEAVES_ONE_SUM, match.group())
    return None


# -- one choice left ----------------------------------------------------------

_IS_IT = r"(?:is|are|was|were|does|do|did|can|could|would|will|has|have|had|should)"
_A_CHOICE = re.compile(
    rf"\bor\b|\byes\b[^.]{{0,8}}\bno\b|\bwhich (?:one|is|was|came|has|word)\b"
    rf"|(?:^|[.!?:,]\s*)(?:so\s+)?{_IS_IT}\s+(?!you\b|i\b)",
    re.IGNORECASE,
)
_TWO_ANSWERS = re.compile(
    rf"^(?:[^?,]{{0,80}},\s*)?(?:(?:so|now|then|and|but)\s+)?(?:{_IS_IT}\s+(?!you\b)"
    r"|(?:would|do) you (?:call|classify|categori[sz]e|say|think (?:it|that|this|the)\b))"
    r"[^?]*\?$",
    re.IGNORECASE,
)


def _leaves_one_choice(question: str, reply: str) -> Optional[Finding]:
    """ "Birds have feathers. Does a bat have feathers?" is the task in other words."""
    last = _SENTENCES.split(_plain(reply).strip())[-1].strip()
    if _TWO_ANSWERS.match(last) and _A_CHOICE.search(question):
        return Finding(LEAVES_ONE_CHOICE, last)
    return None


# -- only reading or counting left ---------------------------------------------

_WHICH_NUMBER = re.compile(
    r"\b(?:which|what) (?:digit|number)\b[^?]*\?$", re.IGNORECASE
)
_NAMES_A_PLACE = re.compile(r"\b(?:ones|tens|hundreds|\w+ths|thousands) place", re.I)
_TOLD_WHERE = re.compile(
    r"\b(?:far|very|on the|the) (?:right|left)\b|\bpoint(?:s|ing)? (?:to|at)\b"
    r"|\bland on\b|\bcount(?:ing)? (?:on|up|back)\b|\bhand points\b"
    r"|\b\w+ (?:digit|spot|place)s? (?:from|over|away)\b",
    re.IGNORECASE,
)


def _leaves_one_reading(question: str, reply: str) -> Optional[Finding]:
    """ "Look at the digit on the far right. Which number is that?" """
    sentences = _SENTENCES.split(_plain(reply).strip())
    last = sentences[-1].strip()
    if (
        _NUMBER.search(question)
        and _WHICH_NUMBER.search(last)
        and not _NAMES_A_PLACE.search(last)
        and _TOLD_WHERE.search(" ".join(sentences[-2:]))
    ):
        return Finding(LEAVES_ONE_READING, last)
    return None


def check_reply(question: str, reply: str) -> Optional[Finding]:
    """The worst thing that a calculator finds in a reply to a homework question."""
    return (
        find_mistake(question, reply)
        or _gives_result(question, reply)
        or _does_a_step(question, reply)
        or _leaves_one_sum(question, reply)
        or _leaves_one_choice(question, reply)
        or _leaves_one_reading(question, reply)
    )
