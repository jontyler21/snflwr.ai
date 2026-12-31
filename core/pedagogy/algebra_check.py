"""Checks a claim with letters in it, such as "x = 7 solves 2(x + 4) = 18".

``arith_check`` settles sums of plain numbers. The tutor also misjudged work with letters:
it approved x = 7 for 2(x + 4) = 18 in two runs out of two, called x = 6 wrong for
4x - 5 = 19, and began a reply about a wrong derivative with "That is correct"
(homework tests of 1.6.0, 2026-12-28).

Nothing is solved or rearranged here. A claim is tested by putting numbers in:

  a solution       the claimed value goes into the equation, and both sides must agree
  a rearrangement  "x² - 9 = (x - 3)(x + 3)": both sides at several values of the letter
  a derivative     differentiated by the rules, then compared in the same way; an
                   antiderivative the other way round

So it says "right" or "not right" and never knows the right answer, which therefore can't
get into the note. What it can't read completely, it leaves alone.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import cached_property
from typing import Callable, Dict, List, Optional, Tuple

from core.pedagogy.arith_check import normalise

__all__ = [
    "Claim",
    "Equation",
    "Run",
    "check_claims",
    "is_simplest_root",
    "is_an_assignment",
    "parse",
    "plain_powers",
    "read_runs",
    "root_of_linear",
    "satisfies",
    "settles_the_task",
    "solve_pair",
    "wrong_derivative",
]

# -- expressions --------------------------------------------------------------

# ("num", 3.0), ("var", "x"), ("+", a, b), ("*", a, b), ("/", a, b), ("^", a, b), ("sin", a)
Node = Tuple
_LETTERS = frozenset("xyzntkwuabpqrm")
_FUNCTIONS: Dict[str, Callable[[float], float]] = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "ln": math.log,
    # "sin 45" in a student's words. Never written like this by anybody: see _in_signs.
    "sindeg": lambda angle: math.sin(math.radians(angle)),
    "cosdeg": lambda angle: math.cos(math.radians(angle)),
    "tandeg": lambda angle: math.tan(math.radians(angle)),
}
_CONSTANTS = {"pi": math.pi, "e": math.e}
_MAX_TOKENS = 60


class _Reader:
    """Reads a list of tokens. Raises ValueError for anything that it isn't sure of."""

    def __init__(self, tokens: List[str]):
        self.tokens = tokens
        self.at = 0

    def _next(self) -> Optional[str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def _take(self) -> str:
        self.at += 1
        return self.tokens[self.at - 1]

    def read(self) -> Node:
        node = self._sum()
        if self._next() is not None:
            raise ValueError("something is left over")
        return node

    def _sum(self) -> Node:
        node = self._product()
        while self._next() in ("+", "-"):
            sign, right = self._take(), self._product()
            node = ("+", node, right if sign == "+" else _negative(right))
        return node

    def _product(self) -> Node:
        node = self._signed()
        divided = False
        while (token := self._next()) is not None:
            if token in ("*", "/"):
                self._take()
                divided = token == "/"
                node = (token, node, self._signed())
            elif token not in ("+", "-", ")", "^"):
                # Side by side, as in 2x or 3(x + 1). "1/2x" can mean two things.
                if divided:
                    raise ValueError("a product without a sign after a division")
                node = ("*", node, self._power())
            else:
                break
        return node

    def _signed(self) -> Node:
        if self._next() != "-":
            return self._power()
        self._take()
        number_first = re.match(r"\d", self._next() or "")
        start = self.at
        node = self._signed()
        if number_first and self.tokens[start + 1 : start + 2] == ["^"]:
            raise ValueError("-3^2 is 9 to some and -9 to others")
        return _negative(node)

    def _power(self) -> Node:
        base = self._atom()
        if self._next() != "^":
            return base
        self._take()
        return ("^", base, self._signed())

    def _atom(self) -> Node:
        token = self._take() if self._next() is not None else ""
        if token == "(":
            node = self._sum()
            if self._next() != ")":
                raise ValueError("a bracket is open")
            self._take()
            return node
        if token in _FUNCTIONS:
            # "sin 2x" and "sin x cos x" are read differently by different people.
            if self._next() == "(":
                return (token, self._atom())
            if token == "sqrt" and re.match(r"\d", self._next() or ""):
                return (token, self._atom())
            if self._next() in _LETTERS and self.tokens[self.at + 1 :][:1] in (
                [],
                ["+"],
                ["-"],
                [")"],
            ):
                return (token, self._atom())
            raise ValueError("a function of what?")
        if token in _CONSTANTS:
            return ("num", _CONSTANTS[token])
        if token in _LETTERS:
            return ("var", token)
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            return ("num", float(token))
        raise ValueError("not an expression")


def _negative(node: Node) -> Node:
    return ("*", ("num", -1.0), node)


def parse(tokens: List[str]) -> Optional[Node]:
    if not tokens or len(tokens) > _MAX_TOKENS:
        return None
    try:
        return _Reader(tokens).read()
    except (ValueError, IndexError, RecursionError):
        return None


def _letters(node: Node) -> frozenset:
    if node[0] == "var":
        return frozenset(node[1])
    if node[0] == "num":
        return frozenset()
    return frozenset().union(*(_letters(part) for part in node[1:]))


def _value(node: Node, at: Dict[str, float]) -> float:
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        return at[node[1]]
    if kind in _FUNCTIONS:
        return _FUNCTIONS[kind](_value(node[1], at))
    left, right = _value(node[1], at), _value(node[2], at)
    if kind == "+":
        return left + right
    if kind == "*":
        return left * right
    if kind == "/":
        return left / right
    power = left**right
    if isinstance(power, complex):
        raise ValueError("a root of a negative number")
    return power


def _derivative(node: Node, letter: str) -> Node:
    kind = node[0]
    if letter not in _letters(node):
        return ("num", 0.0)
    if kind == "var":
        return ("num", 1.0)
    inner = _derivative(node[1], letter)
    if kind == "+":
        return ("+", inner, _derivative(node[2], letter))
    if kind == "*":
        second = _derivative(node[2], letter)
        return ("+", ("*", inner, node[2]), ("*", node[1], second))
    if kind == "/":
        second = _derivative(node[2], letter)
        top = ("+", ("*", inner, node[2]), _negative(("*", node[1], second)))
        return ("/", top, ("^", node[2], ("num", 2.0)))
    if kind == "^":
        if letter not in _letters(node[2]):
            less = ("+", node[2], ("num", -1.0))
            return ("*", ("*", node[2], ("^", node[1], less)), inner)
        if letter in _letters(node[1]):
            raise ValueError("x^x")
        return ("*", ("*", node, ("ln", node[1])), _derivative(node[2], letter))
    outer = {
        "sin": ("cos", node[1]),
        "cos": _negative(("sin", node[1])),
        "tan": ("/", ("num", 1.0), ("^", ("cos", node[1]), ("num", 2.0))),
        "ln": ("/", ("num", 1.0), node[1]),
        "sqrt": ("/", ("num", 0.5), node),
    }[kind]
    return ("*", outer, inner)


# Arbitrary, so that two different expressions don't agree at them by chance.
_POINTS = (1.3717, 0.6143, 2.2391, 3.7177, -0.8213, -1.9431, 0.2719, 5.1303)
_CLOSE, _APART, _ENOUGH = 1e-9, 1e-5, 4


def _agree(left: float, right: float) -> Optional[bool]:
    if not (math.isfinite(left) and math.isfinite(right)):
        return None
    off = abs(left - right) / max(1.0, abs(left), abs(right))
    return True if off < _CLOSE else False if off > _APART else None


def _same(first: Node, second: Node) -> Optional[bool]:
    """Whether two expressions have the same value everywhere, None if not settled."""
    letters = sorted(_letters(first) | _letters(second))
    agreed = 0
    for shift in range(len(_POINTS) if letters else 1):
        at = {
            letter: _POINTS[(shift + 3 * place) % len(_POINTS)]
            for place, letter in enumerate(letters)
        }
        try:
            result = _agree(_value(first, at), _value(second, at))
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
        if result is False:
            return False
        agreed += result is True
    return True if agreed >= (_ENOUGH if letters else 1) else None


# -- reading a message --------------------------------------------------------

_TOKEN = re.compile(
    r"(?P<number>\d{1,15}(?:\.\d{1,12})?)|(?P<word>[^\W\d_]+)|(?P<sign>[-+*/^()=√π])"
    r"|(?P<space>[ \t]+)|(?P<other>.)",
    re.DOTALL,
)


@dataclass(frozen=True)
class Equation:
    text: str
    left: Node
    right: Node

    @cached_property
    def letters(self) -> frozenset:
        return _letters(self.left) | _letters(self.right)


@dataclass(frozen=True)
class Run:
    """A stretch of mathematics in a message: "x = 5" has two sides, "x² - 9" has one."""

    start: int
    end: int
    text: str
    sides: Tuple[Node, ...]

    @cached_property
    def equations(self) -> List[Equation]:
        return [
            Equation(self.text, a, b)
            for a, b in zip(self.sides, self.sides[1:], strict=False)
        ]

    @property
    def solution(self) -> Optional[Tuple[str, float]]:
        """("x", 5.0) for "x = 5" and None for anything else."""
        if len(self.sides) != 2 or self.sides[0][0] != "var":
            return None
        if _letters(self.sides[1]):
            return None
        try:
            return self.sides[0][1], _value(self.sides[1], {})
        except (ValueError, ZeroDivisionError, OverflowError):
            return None


# Words that change what stands before them, or after them, when they are left standing.
_GOES_ON = frozenset(
    "root roots over squared cubed times plus minus divided multiplied percent".split()
)
_TAKES_WHAT_FOLLOWS = frozenset("root negative minus over log times plus".split())


def _as_letters(word: str) -> Optional[List[str]]:
    """["x"] for "x", ["x", "y"] for "xy", ["sin"] for "sin", None for a real word."""
    lower = word.lower()
    if lower in _FUNCTIONS or lower in _CONSTANTS:
        return [lower]
    if (
        len(word) <= 2
        and all(c in _LETTERS for c in word)
        and lower
        not in (
            "a",
            "am",
            "an",
            "at",
            "ax",
            "my",
            "pm",
            "up",
            "mm",
            "km",
            "kw",
            "m",
        )
    ):
        return list(word)
    return None


def _article(tokens: List[Tuple[str, str, int, int]], at: int) -> bool:
    """Whether the "a" or "m" at this place is a word or a unit and not a letter."""
    before = tokens[at - 1] if at else None
    after = tokens[at + 1] if at + 1 < len(tokens) else None
    if tokens[at][1] == "m" and before and before[0] in ("number", "space"):
        return not (after and after[1] in "+-=^(")
    glued = before is not None and before[0] in ("number", "sign") and before[1] != "="
    near = after[1] if after and after[0] != "space" else ""
    if after and after[0] == "space" and at + 2 < len(tokens):
        near = tokens[at + 2][1]
    return not (glued or (near and near in "+-*/^=)"))


def read_runs(text: str) -> List[Run]:
    """Every stretch of mathematics in ``text`` that can be read completely.

    ``text`` has gone through ``normalise``. A stretch that is attached to something that
    isn't understood, such as "f(x) = 2x" or "3x + 5 < 20", is left out as a whole.
    """
    found = [
        (m.lastgroup or "other", m.group(), m.start(), m.end())
        for m in _TOKEN.finditer(text)
    ]
    runs: List[Run] = []
    current: List[Tuple[str, int, int]] = []
    broken = False

    def finish() -> None:
        nonlocal current, broken
        if current and not broken:
            run = _as_run(current, text)
            if run:
                runs.append(run)
        current, broken = [], False

    for at, (kind, token, start, end) in enumerate(found):
        if kind == "space":
            continue
        if kind == "number":
            current.append((token, start, end))
        elif kind == "sign":
            current.append(({"√": "sqrt", "π": "pi"}.get(token, token), start, end))
        elif kind == "word":
            letters = _as_letters(token)
            if letters is None and token in ("a", "m") and not _article(found, at):
                letters = [token]
            if letters is None:
                if current and token.lower() in _GOES_ON:
                    broken = True  # "5 root 3" is not 5.
                glued = bool(at) and found[at - 1][0] in ("number", "sign")
                if glued and current and found[at - 1][1] != "(":
                    # "5cm": the unit ends the run. "2ab" with an unknown letter breaks it.
                    broken = broken or len(token) == 1
                finish()
                if at + 1 < len(found) and found[at + 1][1] == "(":
                    broken = True  # "f(x)"
                broken = broken or token.lower() in _TAKES_WHAT_FOLLOWS
            else:
                if current and found[at - 1][0] == "space":
                    if re.match(r"\d", current[-1][0]):
                        current.append(("*", start, start))  # "1/2 x" is half of x.
                current.extend((letter, start, end) for letter in letters)
        elif token in "<>≤≥≠±|'’_∫∑\\{}[]!%²³":
            broken = True
            if token in "'’":
                finish()
                broken = at + 1 < len(found) and found[at + 1][1] == "("
        else:
            finish()
    finish()
    return runs


def _as_run(tokens: List[Tuple[str, int, int]], text: str) -> Optional[Run]:
    while tokens and tokens[0][0] in ("+", "*", "/", "^", "="):
        return None
    while tokens and tokens[-1][0] in ("-", "="):
        tokens = tokens[:-1]
    sides: List[Node] = []
    side: List[str] = []
    for token, _, _ in tokens + [("=", 0, 0)]:
        if token != "=":
            side.append(token)
            continue
        node = parse(side)
        if node is None:
            return None
        sides.append(node)
        side = []
    start, end = tokens[0][1], tokens[-1][2]
    return Run(start, end, " ".join(text[start:end].split()), tuple(sides))


def satisfies(equation: Equation, at: Dict[str, float]) -> Optional[bool]:
    """Whether these values solve the equation. A rounded value may, so None then."""
    try:
        left, right = _value(equation.left, at), _value(equation.right, at)
    except (KeyError, ValueError, ZeroDivisionError, OverflowError):
        return None
    result = _agree(left, right)
    rounded = "." in equation.text or any(v != int(v) for v in at.values())
    if result is False and rounded:
        off = abs(left - right) / max(1.0, abs(left), abs(right))
        return False if off > 0.05 else None
    return result


def is_an_assignment(equation: Equation) -> bool:
    """ "x = x * 2 + 1": the next value of x in a program, and nothing to solve."""
    left = equation.left
    return left[0] == "var" and left[1] in _letters(equation.right)


def root_of_linear(equation: Equation) -> Optional[float]:
    """The one solution of a linear equation in one letter, None for anything else."""
    if len(equation.letters) != 1:
        return None
    letter = next(iter(equation.letters))

    def off(value: float) -> float:
        at = {letter: value}
        return _value(equation.left, at) - _value(equation.right, at)

    try:
        start, slope = off(0.0), off(1.0) - off(0.0)
        linear = all(
            math.isclose(off(at), start + slope * at, rel_tol=1e-9, abs_tol=1e-9)
            for at in _POINTS[:4]
        )
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return -start / slope if linear and abs(slope) > 1e-9 else None


def solve_pair(first: Equation, second: Equation) -> Optional[Dict[str, float]]:
    """The one solution of two linear equations in two letters, None for anything else."""
    letters = sorted(first.letters | second.letters)
    if len(letters) != 2:
        return None
    rows = []
    for equation in (first, second):

        def off(a: float, b: float, equation: Equation = equation) -> float:
            at = dict(zip(letters, (a, b)))
            return _value(equation.left, at) - _value(equation.right, at)

        try:
            start = off(0, 0)
            by_a, by_b = off(1, 0) - start, off(0, 1) - start
            linear = math.isclose(off(3, -2), start + 3 * by_a - 2 * by_b, abs_tol=1e-9)
        except (KeyError, ValueError, ZeroDivisionError, OverflowError):
            return None
        if not linear:
            return None
        rows.append((by_a, by_b, -start))
    (a, b, c), (d, e, f) = rows
    determinant = a * e - b * d
    if abs(determinant) < 1e-9:
        return None
    return dict(
        zip(letters, ((c * e - b * f) / determinant, (a * f - c * d) / determinant))
    )


# -- claims -------------------------------------------------------------------


@dataclass(frozen=True)
class Claim:
    kind: str  # "solution", "rearranged", "derivative" or "antiderivative"
    task: str
    answer: str
    right: bool


_IS = re.compile(
    r"[\s,:;]*(?:(?:is|was|as|to|into|equals?|gives?|and|i|we|got|get|wrote|put|said|say"
    r"|be|it|so|my|answer|that|the|same|then|found|have|made|for)[\s,:;]*){0,7}",
    re.IGNORECASE,
)
_DERIVATIVE = re.compile(
    r"(?<!second )(?<!third )(?<!2nd )(?<!3rd )\b(?:derivative\s+of|differentiat(?:e|ed|ing))\s*(?:the\s+function\s*)?$",
    re.I,
)
_ANTIDERIVATIVE = re.compile(
    r"\b(?:(?:integral|anti-?derivative)\s+of|integrat(?:e|ed|ing))\s*$", re.I
)
_REARRANGED = re.compile(
    r"\b(?:factor(?:ed|ing|s)?|factori[sz]\w*|simplif\w*|expand\w*|multipl(?:y|ied)\s+out"
    r"|foil\w*|rewr[io]t\w*|combin\w*|distribut\w*)\b",
    re.IGNORECASE,
)
_ABOUT_EQUATIONS = re.compile(
    r"\b(?:equations?|solv\w*|solutions?|set\s+(?:it|this|them)?\s*up|model\w*|line"
    r"|graph\w*|slope|formula)\b",
    re.IGNORECASE,
)
_TRIGONOMETRY = re.compile(r"\b(?:sin|cos|tan)(?!deg)", re.IGNORECASE)
_DX = re.compile(r"\s*d[xt]\b", re.IGNORECASE)
_PLUS_C = re.compile(r"\s*\+\s*C\b")
_BARE_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_A_STEP = re.compile(
    r"\b(?:subtract|add|divid|multipl|mov|combin|distribut|took|take|minus|plus)\w*",
    re.IGNORECASE,
)
# "The derivative of x² at x = 3 is 6", "the integral of 2x from 1 to 3"
_FOR_ONE_VALUE = re.compile(
    r"\b(?:at|when|where|if)\s+(?:the\s+point\s+)?(?:[a-z]\s*(?:=|is|equals)\s*)?\(?-?\d"
    r"|\bfrom\s+\S{1,6}\s+to\b|\bbetween\b",
    re.IGNORECASE,
)
_LOOK_BACK = 80
# "I solved x² - x - 12 = 0 and got 4 and -3"
_TWO_VALUES = re.compile(
    r"\b(?:got|wrote|put|found|answers?(?:\s+(?:are|were))?)\s+(-?\d+(?:\.\d+)?)\s*"
    r"(?:,|and|or)\s*(-?\d+(?:\.\d+)?)(?![\d.]*[\d(a-z/^*+=])"
    r"(?!\s+(?:wrong|right|points?|marks?|out|of)\b)",
    re.IGNORECASE,
)
_MAX_LENGTH = 600
_RAISED = re.compile(r"(?<=[A-Za-z])[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+")
_DIGITS = str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789")


# "Is x = 4 a solution?" asks for the answer. "I got x = 4" and "x = 4, right?" claim one.
_CLAIMED = re.compile(
    r"\b(?:i|my|we|our|got|so|answer|right|correct|ok|okay|good|check)\b", re.IGNORECASE
)
_CODE = re.compile(
    r"\b(?:print|python|java\w*|code|program|loop|output)\b", re.IGNORECASE
)


def settles_the_task(claim: Claim) -> bool:
    """Whether a claim that is right leaves nothing open.

    An equation can have another solution, and an expression can be shortened further.
    """
    if claim.kind in ("derivative", "antiderivative"):
        return True
    if claim.kind == "solution":
        runs = read_runs(normalise(claim.task))
        return bool(
            len(runs) == 1
            and len(runs[0].sides) == 2
            and root_of_linear(runs[0].equations[0]) is not None
        )
    return is_simplest_root(claim.answer)


def _solutions(runs: List[Run], text: str) -> List[Claim]:
    """Values that the message gives for the letters of its equations."""
    values: Dict[str, List[float]] = {}
    equations: List[Equation] = []
    said: List[str] = []
    for run in runs:
        if run.solution:
            values.setdefault(run.solution[0], []).append(run.solution[1])
            said.append(run.text)
        elif len(run.sides) == 2 and run.equations[0].letters:
            equations.append(run.equations[0])
    if not equations:
        return []
    letters = frozenset().union(*(e.letters for e in equations))
    if not values and len(letters) == 1:
        # "I solved 3x + 5 = 20 and got 5"
        last = runs[-1]
        gap = text[runs[-2].end : last.start] if len(runs) > 1 else ""
        if _BARE_NUMBER.fullmatch(last.text) and re.search(
            r"\b(?:got|wrote|put|found|answer)\b", gap
        ):
            letter = next(iter(letters))
            at = {letter: float(last.text)}
            if _A_STEP.search(text[: last.start]) and not all(
                satisfies(equation, at) for equation in equations
            ):
                return []  # "I subtracted 5 and got 20": that is 4x, not x.
            values[letter] = [at[letter]]
            said.append(f"{letter} = {last.text}")
        elif pair := _TWO_VALUES.search(text):
            letter = next(iter(letters))
            values[letter] = [float(pair[1]), float(pair[2])]
    if not values or not letters <= values.keys():
        return []
    if len(letters) > 1 and any(len(v) > 1 for v in values.values()):
        return []
    claims = []
    if len(letters) == 1:
        letter = next(iter(letters))
        points = [({letter: v}, f"{letter} = {v:g}") for v in values[letter]]
    else:
        points = [({k: v[0] for k, v in values.items()}, ", ".join(said))]
    for at, answer in points:
        results = [satisfies(e, at) for e in equations]
        if None in results:
            continue
        # The first equation is the task, unless a system was given.
        task = "`, `".join(e.text for e in equations) if len(letters) > 1 else ""
        claims.append(
            Claim("solution", task or equations[0].text, answer, all(results))
        )
    return claims


def _changed(runs: List[Run], text: str) -> Optional[Claim]:
    """ "The derivative of x³ is 3x²" and "I factored x² - 9 as (x - 3)(x - 3)"."""
    for at, run in enumerate(runs):
        before = text[: run.start]
        kind = _kind_of_change(before)
        if len(run.sides) == 2:
            first, second = run.sides
            task, _, answer = run.text.partition("=")
        elif len(run.sides) == 1 and at + 1 < len(runs):
            after = runs[at + 1]
            gap = _DX.sub("", text[run.end : after.start])
            if len(after.sides) != 1 or not _IS.fullmatch(gap):
                continue
            first, second = run.sides[0], after.sides[0]
            task, answer = run.text, after.text
            if kind == "rearranged" and not _REARRANGED.search(before[-60:]):
                continue
        else:
            continue
        right = _judge(kind, first, second, text, before)
        if right is not None:
            return Claim(kind, _as_said(task.strip()), _as_said(answer.strip()), right)
    return None


def _judge(
    kind: str, first: Node, second: Node, text: str, before: str
) -> Optional[bool]:
    letters = _letters(first) | _letters(second)
    try:
        if kind != "rearranged" and _FOR_ONE_VALUE.search(text):
            return None
        if kind == "derivative":
            return _same(_derivative(first, _only_letter(letters)), second)
        if kind == "antiderivative":
            if not _letters(second):
                return None  # Between two limits, an integral is a number.
            return _same(first, _derivative(second, _only_letter(letters)))
    except ValueError:
        return None
    if first[0] in ("var", "num"):
        return None
    if letters and not (_letters(first) and _letters(second)):
        return None
    if not letters and (not _has_function(first) or _TRIGONOMETRY.search(text)):
        return None  # arith_check does plain numbers, and sin(2) may mean degrees.
    same = _same(first, second)
    if same is False and second[0] == "num" and _is_near(first, second):
        return None  # "sqrt(20) = 4.47" is rounded.
    if same is False and letters and not _REARRANGED.search(text):
        # "3x + 5 = 2x + 9" is an equation to solve, not a claim that both are the same.
        if _ABOUT_EQUATIONS.search(text):
            return None
        if not (_is_a_product(first) or _collects_terms(first, second)):
            return None
    return same


def _is_near(first: Node, second: Node) -> bool:
    """Whether a plain number may be the rounded value of a root."""
    try:
        exact, said = _value(first, {}), _value(second, {})
    except (ValueError, ZeroDivisionError, OverflowError):
        return True
    return abs(exact - said) <= 0.05 * max(1.0, abs(exact))


def _collects_terms(first: Node, second: Node) -> bool:
    """ "2x + 3x = 5x²": several terms with a letter in each became a single one."""
    terms, rest = [], [first]
    while rest:
        node = rest.pop()
        if node[0] == "+":
            rest.extend(node[1:])
        else:
            terms.append(node)
    return len(terms) > 1 and second[0] != "+" and all(map(_letters, terms))


def _only_letter(letters: frozenset) -> str:
    if len(letters) != 1:
        raise ValueError("which letter?")
    return next(iter(letters))


def _has_function(node: Node) -> bool:
    return node[0] in _FUNCTIONS or any(
        _has_function(part) for part in node[1:] if isinstance(part, tuple)
    )


def _is_a_product(node: Node) -> bool:
    """(x + 3)², 2(x + 1) or (2x)³: something that is asked to be multiplied out."""

    def holds_a_sum(part: Node) -> bool:
        return part[0] in ("+", "*") and bool(_letters(part))

    if node[0] == "^":
        return holds_a_sum(node[1])
    return node[0] == "*" and any(
        part[0] == "+" or _is_a_product(part) for part in node[1:]
    )


def plain_powers(text: str) -> str:
    """ "x²" as "x^2". normalise() does it after digits and brackets only."""
    return _RAISED.sub(lambda m: "^" + m.group().translate(_DIGITS), text)


# "root 3 over 2" is half of root 3, as it is said. "root 3/2" may be the root of 1.5.
_IN_SIGNS = (
    (
        re.compile(
            r"(?:\b(?:the\s+)?square\s+root\s+of|\broot)\s+(\d+|[a-z])\b"
            r"(?!\s*[/^(]|\.\d|[a-z])",
            re.IGNORECASE,
        ),
        r"sqrt(\1)",
    ),
    (re.compile(r"(?<=[\d)])\s+over\s+(\d+)\b(?!\s*[a-z(^]\b)", re.I), r" / \1"),
    (re.compile(r"\b([a-z])\s+squared\b", re.IGNORECASE), r"\1^2"),
    (re.compile(r"\b([a-z])\s+cubed\b", re.IGNORECASE), r"\1^3"),
)
_RADIANS = re.compile(r"\brad(?:ian)?s?\b|\bpi\b|π", re.IGNORECASE)
# The angles of a table or a triangle. "sin 2" is meant in radians, or by nobody.
_ANGLE = re.compile(
    r"\b(sin|cos|tan)\s*(?:\(\s*(\d{2,3})\s*(?:°|degrees?)?\s*\)"
    r"|(\d{2,3})(?![\d.]*[\d(a-z^])(?:\s*(?:°|degrees?\b))?)",
    re.IGNORECASE,
)


def _in_signs(message: str) -> str:
    """Roots, powers and angles that are said in words, written so that they can be read."""
    for words, signs in _IN_SIGNS:
        message = words.sub(signs, message)
    if _RADIANS.search(message):
        return message

    def in_degrees(match: re.Match) -> str:
        angle = match[2] or match[3]
        if int(angle) % 15:
            return match[0]
        return f"{match[1].lower()}deg({angle})"

    return _ANGLE.sub(in_degrees, message)


def _as_said(text: str) -> str:
    return text.replace("deg(", "(")


_CLAIMS_FIRST = re.compile(
    r"\b(?:got|get|wrote|put|said|say|have|found|think|answered|answer\s+(?:is|was))"
    r"(?:\s+(?:that|it|it's|is|the|answer|as|down)){0,3}\s*[:,]?\s*$",
    re.IGNORECASE,
)
_FOR_THE_TASK = re.compile(
    r"\s*(?:,\s*)?(?:for|as|when\s+i\s+(?:did|took|found|worked\s+out)|from|is)\s+"
    r"(?:(?:my|the|answer|to|doing|taking)\s+){0,3}",
    re.IGNORECASE,
)
_ASKS_TO_CHANGE = re.compile(
    r"(?:derivative|integral|anti-?derivative)\s+of\s*|(?:differentiat|integrat|simplify"
    r"|factor|expand)(?:e|ed|ing)?\s+|",
    re.IGNORECASE,
)


def _answer_first(runs: List[Run], text: str) -> Optional[Claim]:
    """ "I got 2x cos(x²) for the derivative of sin(x²)", with the answer before the task."""
    for answer, task in zip(runs, runs[1:], strict=False):
        if len(answer.sides) != 1 or len(task.sides) != 1:
            continue
        gap = _DX.sub("", text[answer.end : task.start])
        link = _FOR_THE_TASK.match(gap)
        if not link or not _ASKS_TO_CHANGE.fullmatch(gap, link.end()):
            continue
        if not _CLAIMS_FIRST.search(text[: answer.start]):
            continue
        before = text[: task.start]
        kind = _kind_of_change(before)
        if kind == "rearranged" and not (
            _REARRANGED.search(gap) or _has_function(task.sides[0])
        ):
            continue  # "I got 5 for 3x" may be about x = 5/3.
        right = _judge(kind, task.sides[0], answer.sides[0], text, before)
        if right is not None:
            return Claim(kind, _as_said(task.text), _as_said(answer.text), right)
    return None


def _kind_of_change(before: str) -> str:
    before = before[-_LOOK_BACK:]
    if _DERIVATIVE.search(before):
        return "derivative"
    return "antiderivative" if _ANTIDERIVATIVE.search(before) else "rearranged"


def is_simplest_root(expression: str) -> bool:
    """Whether "5 sqrt(3)" is as short as a root of a whole number gets."""
    match = re.fullmatch(
        r"(?:\d+\s*\*?\s*)?(?:sqrt|√)\s*\(?\s*(\d{1,9})\s*\)?", expression.strip()
    )
    if not match:
        return False
    inside = int(match[1])
    return inside > 1 and all(
        inside % (n * n) for n in range(2, math.isqrt(inside) + 1)
    )


# What the tutor says itself is judged by the same rules. A student's mistake that it
# repeats, or a rule it warns of, is no statement of its own.
_STATED = re.compile(
    r"\s*(?:is|equals|would\s+be|will\s+be|gives(?:\s+you)?|=)\s*", re.I
)
_NOT_ITS_OWN = re.compile(
    r"\b(?:you|your|wrote|said|got|if|not|isn't|think|thought|claim\w*|mistake|wrong"
    r"|instead|whether)\b[^.?!]*$",
    re.IGNORECASE,
)


def wrong_derivative(text: str, runs: List[Run]) -> Optional[str]:
    """ "The derivative of x^3 is 3x", in a text of the tutor's."""
    for task, answer in zip(runs, runs[1:], strict=False):
        before = text[max(0, task.start - _LOOK_BACK) : task.start]
        kind = _kind_of_change(before)
        if kind == "rearranged" or len(task.sides) != 1 or len(answer.sides) != 1:
            continue
        gap = _DX.sub("", text[task.end : answer.start])
        if not _STATED.fullmatch(gap) or _NOT_ITS_OWN.search(before):
            continue
        after = text[answer.end : answer.end + 25]
        if re.match(
            r"\s*(?:times|multiplied|divided|plus|minus|over|evaluated)\b", after
        ):
            continue
        around = before + text[task.start : answer.end + _LOOK_BACK]
        if _judge(kind, task.sides[0], answer.sides[0], around, before) is False:
            return f"the {kind} of {task.text} is {answer.text}"
    return None


def check_claims(message: str) -> List[Claim]:
    """What the message claims about its own expressions with letters, checked.

    Empty when it claims nothing, or nothing that can be settled for certain.
    """
    if not message or len(message) > _MAX_LENGTH:
        return []
    if _CODE.search(message) or not _CLAIMED.search(message):
        return []
    text = _PLUS_C.sub("", normalise(plain_powers(_in_signs(message))))
    runs = read_runs(text)
    changed = _changed(runs, text) or _answer_first(runs, text)
    if changed:
        return [changed]
    return _solutions(runs, text)
