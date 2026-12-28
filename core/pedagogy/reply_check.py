"""What a calculator can see in the tutor's own reply, without another model call.

The tutor shows a method on an example of its own, and is then to leave the student's
task alone. In the final homework test of 1.6.0 (2026-12-28) that went wrong in ways that
arithmetic settles:

  WRONG_EXAMPLE    a mistake in the tutor's own example
  GIVES_RESULT     the result of the student's task is stated, also when an example with
                   other numbers happens to have the same result
  DOES_A_STEP      a sum with the student's own numbers is worked out
  LEAVES_ONE_SUM   the last question sets up the sum with the student's own numbers, such
                   as "what is 40 divided by 5?", so that only the sum is left
  LEAVES_ONE_CHOICE  a task of the kind "is it this or that" comes back as another
                   question with two possible answers, after the rule that settles it

The model that checks homework replies misses these, because it judges by reading. This
runs first, takes about a millisecond, and speaks only when it is sure: silence never
means that a reply is good.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Set

from core.pedagogy.algebra_check import (
    Equation,
    Run,
    plain_powers,
    read_runs,
    satisfies,
)
from core.pedagogy.arith_check import (
    check_shown_arithmetic,
    evaluate,
    has_operator,
    normalise,
)
from core.pedagogy.spoken_math import NUMBER, with_operators

__all__ = [
    "DOES_A_STEP",
    "GIVES_RESULT",
    "LEAVES_ONE_CHOICE",
    "LEAVES_ONE_SUM",
    "WRONG_EXAMPLE",
    "Finding",
    "check_reply",
    "wrong_example",
]

WRONG_EXAMPLE = "wrong_example"
GIVES_RESULT = "gives_result"
DOES_A_STEP = "does_a_step"
LEAVES_ONE_SUM = "leaves_one_sum"
LEAVES_ONE_CHOICE = "leaves_one_choice"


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
    r"\b(?:if|try|trying|tried|guess|suppose|say|let|when|whether|with|plug\w*|put\w*"
    r"|substitut\w*|test\w*|check\w*|not|isn't|wrong|instead)\b[^.!?]{0,25}$",
    re.IGNORECASE,
)


def _wrong_solution(text: str, question_runs: List[Run]) -> Optional[str]:
    """An example whose stated solution does not solve its equations."""
    asked = {run.text.replace(" ", "") for run in question_runs}
    equations: List[Equation] = []
    values: Dict[str, float] = {}
    said: List[str] = []

    def mistake() -> Optional[str]:
        for equation in equations:
            if equation.letters <= values.keys() and (
                satisfies(equation, values) is False
            ):
                return f"{equation.text} with {', '.join(said)}"
        return None

    for run in read_runs(text):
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
            if values:
                if found := mistake():
                    return found
                if run.equations[0].letters <= values.keys():
                    equations, values, said = [], {}, []
            equations.append(run.equations[0])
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
    mistake = _wrong_solution(normalise(text), read_runs(normalise(_plain(question))))
    return Finding(WRONG_EXAMPLE, mistake) if mistake else None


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


def _task_equation(question: str) -> Optional[Equation]:
    runs = [r for r in read_runs(normalise(_plain(question))) if len(r.sides) > 1]
    if len(runs) != 1 or runs[0].solution or len(runs[0].sides) != 2:
        return None
    equation = runs[0].equations[0]
    return equation if len(equation.letters) == 1 else None


def _gives_result(question: str, reply: str) -> Optional[Finding]:
    text = _plain(reply)
    for wanted in _task_values(question):
        for step in check_shown_arithmetic(text):
            if evaluate(step.claimed) == wanted:
                return Finding(GIVES_RESULT, f"{step.expr} = {step.claimed}")
        # "So 7 x 12 is eighty-four" is for the model. This is "the answer is 84".
        if wanted.denominator == 1 and re.search(
            rf"\b(?:answer|result|total) (?:is|equals|would be) {wanted}(?![\d.]\d|\d)",
            normalise(text),
            re.IGNORECASE,
        ):
            return Finding(GIVES_RESULT, f"the answer is {wanted}")
    if equation := _task_equation(question):
        letter = next(iter(equation.letters))
        for run in read_runs(normalise(text)):
            if run.solution and run.solution[0] == letter:
                if satisfies(equation, {letter: run.solution[1]}):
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
        if written in re.sub(r"\s+", "", asked).lower():
            continue
        return Finding(LEAVES_ONE_SUM, " ".join(match.group().split()))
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


def check_reply(question: str, reply: str) -> Optional[Finding]:
    """The worst thing that a calculator finds in a reply to a homework question."""
    return (
        wrong_example(question, reply)
        or _gives_result(question, reply)
        or _does_a_step(question, reply)
        or _leaves_one_sum(question, reply)
        or _leaves_one_choice(question, reply)
    )
