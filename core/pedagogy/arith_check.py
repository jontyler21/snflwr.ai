"""Deterministic check of the arithmetic a student SHOWS on a check-my-work turn.

WHY
---
Measured on the live build 2026-09-25 (blind double-graded, kappa 0.868): on
check-my-work turns where the child's answer was WRONG, the tutor told the child
it was CORRECT in 5 of 30 -- "8 / 4 = 4", "84 / 12 = 6", "72 + 6 = 76",
"9/12 - 2/12 = 6/12", "21 + 15 = 35". More often than it revealed an answer (4 of
30), and no enforcement ran on any of those turns. Every one is an expression a
calculator settles exactly, so this needs no model call.

WHAT IT CAN AND CANNOT SETTLE
-----------------------------
It settles whether a shown step is COMPUTED right, and nothing else. Wrong answers
with correct arithmetic and a wrong METHOD ("29 + 5 = 34" where the child should
subtract) are common. core/pedagogy/work_note.py turns the result into words for the
tutor, and keeps to that.

UNPARSEABLE IS NOT "FINE"
-------------------------
Text with no evaluable step returns no findings, never a verdict.

A PIECE OF A STEP IS NOT THE STEP
---------------------------------
"20^2 / 19.6 = 20.4" was once read as "2 / 19.6 = 20.4" and reported as wrong,
because the reader did not know "^" and judged what was left. Calling right work
wrong is the worse mistake, so a step is judged only if nothing that belongs to
it was cut off on either side, and it is left alone when its notation can be read
in two ways: "17 / 5 = 3", "10 / 4 = 2 r 2", "20 - 10% = 18", "8 + 4 = 12 / 2 = 6".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import List, Optional

from core.pedagogy.spoken_math import with_equals_signs

__all__ = [
    "Step",
    "check_shown_arithmetic",
    "evaluate",
    "has_operator",
    "mentions_rounding",
    "normalise",
    "wrong_steps",
]


@dataclass(frozen=True)
class Step:
    expr: str  # the left-hand expression, as written (normalised spacing)
    claimed: str  # the value the student wrote after "="
    correct: bool  # whether expr evaluates to claimed (with rounding allowance)


# -- normalisation ------------------------------------------------------------

_MINUS = str.maketrans(
    {"−": "-", "–": "-", "—": "-", "÷": "/", "×": "*", "⋅": "*", "·": "*"}
)
# `x` is multiplication ONLY between two numbers ("7x8", "50 x 0.3"); next to a
# letter or an operator it is a variable ("4x + 5"), and a step containing a
# variable is not evaluable.
_X_MUL = re.compile(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
_MONEY = re.compile(r"\$\s*")
_MIXED = re.compile(r"(?<![\d/.^])(\d+)[ \t]+(\d+)/(\d+)(?![\d/^]|\.\d)")
_SUPERSCRIPT = re.compile(r"(?<=[\d)])[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+")
_SUPERSCRIPT_DIGITS = str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789")
# Words that make the number after them part of something larger: "1/2 OF 3/4",
# "LOG 100 + 1", "5 more THAN 3 + 1".
_WORD_TAKES_NUMBER = re.compile(
    r"\b(?:of|times|plus|minus|by|over|than|from|off|negative|per|divided|multiplied"
    r"|squared|cubed|sqrt|root|cbrt|abs|log|ln|exp|sin|cos|tan|sec|csc|cot|sinh|cosh"
    r"|tanh|half|double|twice|triple|cdot|div)\d*\s*$",
    re.IGNORECASE,
)
# "3 AND 1/2 + 1": a mixed number in words.
_AND_FRACTION = re.compile(r"\d\s+and\s*$", re.IGNORECASE)
# Symbols that belong to the number after them, with or without a space.
_SYMBOL_TAKES_NUMBER = frozenset("√∛∜π^|°[]{}<>_\\~≈±∑∫")

# What may follow a value and change it: "2 r 2", "3 remainder 2", "3 with 2 left".
_REMAINDER = re.compile(
    r"\s*[,(]?\s*(?:(?:with|and)\s+)?(?:an?\s+)?"
    r"(?:(?:r|rem|remainder)\b\.?\s*(?:of|is|=)?\s*\d|r\d|\d+\s*(?:left|over|remain))",
    re.IGNORECASE,
)
# "2π", "5x", "3√2", "1.5e3", "2(3)", "11:30". A unit ("8cm") is none of these.
_VALUE_GOES_ON = re.compile(r"[√∛π^°(:]\d*|[eE]-?\d|[a-dinp-rx-zA-D]\b(?!['’])")

# An estimate is meant to differ from the exact value.
_ESTIMATING = re.compile(
    r"\b(?:estimat\w*|approx\w*|roughly|round(?:ed|ing|s)?|nearest|sig(?:nificant)?\.?"
    r"\s+(?:fig|dig)\w*)\b",
    re.IGNORECASE,
)
_ESTIMATE_WITHIN = Fraction(1, 4)


def mentions_rounding(text: str) -> bool:
    """Whether the text asks for, or speaks of, a rounded or estimated value."""
    return bool(_ESTIMATING.search(text))


# A run of characters that can belong to an arithmetic expression, on one line.
_EXPR_CHARS = r"[0-9.+\-*/^()% \t]"
# Numbers, operators and brackets only. Anything else ends the run.
_TOKEN = re.compile(r"\s*(\d+(?:\.\d+)?%?|[+\-*/^()])")

# A power is computed exactly, so its size is limited.
_MAX_EXPONENT = 40
_MAX_DIGITS = 15


def normalise(text: str) -> str:
    t = text.translate(_MINUS).replace("**", "^")
    t = _SUPERSCRIPT.sub(lambda m: "^" + m.group(0).translate(_SUPERSCRIPT_DIGITS), t)
    # A list marker, not a minus: "- 8 / 4 = 2", "- -1 * -2 = 2".
    t = re.sub(r"(?m)^([ \t]*)-(?=[ \t]+-?\d)", r"\1•", t)
    t = _MONEY.sub("", t)
    t = _THOUSANDS.sub("", t)
    t = _X_MUL.sub(" * ", t)
    # A mixed number is ONE value: "3 5/4" is 3 + 5/4, not 3 followed by 5/4.
    # Read as two tokens it made correct work look wrong ("3 5/4 = 4 1/4").
    t = _MIXED.sub(r"(\1 + \2/\3)", t)
    return t


# -- a tiny exact evaluator (no eval()) ---------------------------------------


class _Parser:
    def __init__(self, s: str):
        self.toks: List[str] = []
        pos = 0
        s = s.strip()
        while pos < len(s):
            m = _TOKEN.match(s, pos)
            if not m:
                raise ValueError("bad token")
            self.toks.append(m.group(1))
            pos = m.end()
            while pos < len(s) and s[pos].isspace():
                pos += 1
        self.i = 0

    def _peek(self) -> Optional[str]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _take(self) -> str:
        t = self.toks[self.i]
        self.i += 1
        return t

    def parse(self) -> Fraction:
        v = self._expr()
        if self._peek() is not None:
            raise ValueError("trailing tokens")
        return v

    def _expr(self) -> Fraction:
        v = self._term()
        while self._peek() in ("+", "-"):
            op = self._take()
            r = self._term()
            v = v + r if op == "+" else v - r
        return v

    def _term(self) -> Fraction:
        v = self._factor()
        while self._peek() in ("*", "/"):
            op = self._take()
            r = self._factor()
            if op == "/":
                if r == 0:
                    raise ValueError("division by zero")
                v = v / r
            else:
                v = v * r
        return v

    def _factor(self) -> Fraction:
        if self._peek() == "-":
            self._take()
            before = self.i
            v = self._factor()
            if "^" in self.toks[before : self.i] and self.toks[before] != "(":
                raise ValueError("-3^2 is 9 to some and -9 to others")
            return -v
        v = self._atom()
        if self._peek() != "^":
            return v
        self._take()
        exponent = self._factor()  # from the right: 2^3^2 is 2^9
        if exponent.denominator != 1 or abs(exponent) > _MAX_EXPONENT:
            raise ValueError("a root, or too large")
        if max(abs(v.numerator), v.denominator) >= 10**_MAX_DIGITS:
            raise ValueError("too large")
        return v ** int(exponent)

    def _atom(self) -> Fraction:
        t = self._peek()
        if t is None:
            raise ValueError("unexpected end")
        if t == "(":
            self._take()
            v = self._expr()
            if self._peek() != ")":
                raise ValueError("unbalanced")
            self._take()
            return v
        if re.fullmatch(r"\d+(?:\.\d+)?%?", t):
            self._take()
            if len(t) > _MAX_DIGITS + 2:
                raise ValueError("too long")
            if t.endswith("%"):
                return Fraction(t[:-1]) / 100
            return Fraction(t)
        raise ValueError("unexpected token")


def evaluate(s: str) -> Optional[Fraction]:
    try:
        return _Parser(s).parse()
    except (ValueError, ZeroDivisionError, IndexError, RecursionError):
        return None


def has_operator(s: str) -> bool:
    # A leading minus alone ("-20") is a number, not a computation.
    return bool(re.search(r"(?<=[\d)%\s])\s*[+\-*/^]\s*(?=[\d(-])", s.strip()))


def _decimals(s: str) -> Optional[int]:
    """Decimal places of a plain written number, or None if it is not one."""
    m = re.fullmatch(r"\s*-?\d+(?:\.(\d+))?\s*", s)
    if not m:
        return None
    return len(m.group(1) or "")


_SCIENTIFIC = re.compile(r"(-?\d+(?:\.\d+)?)\s*\*\s*10\s*\^\s*\(?(-?\d+)\)?")


def _last_place(claimed_text: str) -> Optional[Fraction]:
    """The value of 1 in the last place the student wrote, for a rounded number.

    None when the notation shows no rounding: a fraction, or a whole number.
    """
    text = claimed_text.strip()
    scale = Fraction(1)
    if text.endswith("%"):
        text, scale = text[:-1], Fraction(1, 100)
    if m := _SCIENTIFIC.fullmatch(text):
        text, scale = m.group(1), Fraction(10) ** int(m.group(2))
        return scale / 10 ** (_decimals(text) or 0)
    places = _decimals(text)
    return scale / 10**places if places else None


def _matches(value: Fraction, claimed_text: str, claimed: Fraction) -> Optional[bool]:
    """Is the claimed value right? None when the message does not settle it."""
    if value == claimed:
        return True
    # A written decimal is accepted when it is `value` rounded to the places the
    # student wrote (10/3 = 3.33).
    place = _last_place(claimed_text)
    if place and (value.denominator != 1 or "^" in claimed_text):
        if abs(value - claimed) <= place / 2:
            return True
        # 2/3 = 0.66 was cut off instead of rounded. Some teachers accept it.
        if 0 <= abs(value) - abs(claimed) < place and value * claimed > 0:
            return None
    # 45 / 20 = 2, or 3. Whether a whole number was wanted, and in which
    # direction, is exactly the question that the message does not settle. Nobody
    # rounds to 2/2, though.
    if value.denominator != 1 and claimed.denominator == 1 and "/" not in claimed_text:
        if abs(value - claimed) < 1:
            return None
    # "3/4 * 100 = 75%" and "3/4 = 75": the sign is missing on one side.
    if claimed_text.strip().endswith("%") and _matches(
        value, claimed_text.strip()[:-1], claimed * 100
    ):
        return None
    if value * 100 == claimed:
        return None
    return False


# -- extraction ---------------------------------------------------------------

_RUN = re.compile(_EXPR_CHARS + r"+")
_RUN_BEFORE = re.compile(r"(?<!" + _EXPR_CHARS + r")" + _EXPR_CHARS + r"+\Z")
# Far more than a child writes in one step. Reading takes longer than linear time.
_MAX_RUN = 200
_MAX_STEPS = 50


def _operand_run_before(text: str, end: int) -> str:
    """The arithmetic run ending at `end` (the "=" position), "" if too long."""
    m = _RUN_BEFORE.search(text[max(0, end - _MAX_RUN - 1) : end])
    return m.group(0) if m and len(m.group(0)) <= _MAX_RUN else ""


def _operand_run_after(text: str, start: int) -> str:
    m = _RUN.match(text, start, start + _MAX_RUN)
    return m.group(0) if m else ""


# What may stand before an expression without being part of it: "7", "5." or "2)".
_LABEL = re.compile(r"\(?\d*(?:\.\d+)*[.)]?")


def _trim_left(run: str) -> str:
    """Drop a label in front until the run parses ("5. 84 / 12" -> "84 / 12").

    Nothing else is dropped: in "2(3 + 4) * 2 + 1", "2 + 1" is not the step.
    """
    run = run.strip()
    parts = re.split(r"(\s+)", run)
    for k in range(0, len(parts), 2):
        cand = "".join(parts[k:]).strip()
        if cand and has_operator(cand) and evaluate(cand) is not None:
            return cand
        if not _LABEL.fullmatch(parts[k]):
            return ""
    return ""


def _is_cut_off(before: str, expr: str) -> bool:
    """True if ``expr`` continues something in the text ``before`` it."""
    if not before:
        return False
    last = before[-1]
    if last.isalpha() or last in "!'’²³" or before[-2:-1].isdigit() and last in ",:":
        return True  # "x2 + 3", "5!3", "3,5 + 1", "10:30 + 1"
    before = before.rstrip(" \t")
    if before and before[-1] in _SYMBOL_TAKES_NUMBER:
        return True
    if _AND_FRACTION.search(before) and re.match(r"\d+/\d", expr):
        return True
    return bool(_WORD_TAKES_NUMBER.search(before))


def _reads_two_ways(lhs: str, rhs: str, value: Fraction, after: str) -> bool:
    """Notation that a student may mean differently from how it is read here."""
    # 20 - 10% = 18: ten percent of the 20.
    if re.search(r"[+\-]\s*[\d.]+%(?!\s*[*/])", lhs) and re.search(
        r"[\d.]+(?![\d.]*%)", re.sub(r"[\d.]+%", "", lhs)
    ):
        return True
    # "problem 5 84/12 = 7": a label, or a mixed number?
    m = re.search(r"\(\d+ \+ (\d+)/(\d+)\)", lhs)
    if m and int(m.group(1)) >= int(m.group(2)):
        return True
    # 8 + 4 = 12 / 2 = 6, or 3 + 4 = 7 - so it is 7: the step ends at the first
    # number. A plain fraction (= 6/12) is one value unless it goes on.
    first = re.match(r"-?\d+(?:\.\d+)?(?=\s*[+\-*/])", rhs)
    if first and evaluate(first.group(0)) == value:
        return not re.fullmatch(r"\d+/\d+", rhs) or after.lstrip().startswith("=")
    return False


def _trim_right_value(run: str) -> str:
    """The value right after "=": the longest leading chunk that parses."""
    run = run.strip()
    parts = re.split(r"(\s+)", run)
    for k in range(len(parts), 0, -1):
        cand = "".join(parts[:k]).strip()
        # A sentence-ending period is not a decimal point: "= 73. is that right"
        # was skipped entirely until this stripped it, so a wrong final step
        # went unchecked.
        for c in (cand, cand.rstrip(".")):
            if c and evaluate(c) is not None:
                return c
    return ""


_GAVE_A_NUMBER = re.compile(r"=\s*-?\d")


def _is_misrounded(value: Fraction, claimed_text: str, place: Fraction) -> bool:
    """Whether a number written to ``place`` is certainly not ``value`` rounded to it.

    Only for places after the decimal point: a whole number may be an estimate made
    from rounded numbers. A value halfway between two places settles nothing.
    """
    if place >= 1 or _decimals(claimed_text) != len(str(place.denominator)) - 1:
        return False
    if (value / place * 2).denominator == 1 and (value / place).denominator != 1:
        return False
    return abs(value - Fraction(claimed_text.strip())) > place / 2


def check_shown_arithmetic(
    user_text: str, nearest: Optional[Fraction] = None
) -> List[Step]:
    """Every evaluable `<expression> = <value>` the student wrote, checked.

    Also when "=" is said in words ("I did 408 - 159 and got 249"): see spoken_math.

    Chains ("8 / 4 = 2 = 2.0") are checked link by link. A left side with no
    operator ("x = 5", "so 7 cm") is not a computation and is skipped, and so is
    a step that can't be judged for certain.

    ``nearest`` is the one place that the message asks to round to, if there is one
    (1/10 for "to the nearest tenth"). Then 20.5 is wrong for 20.41, and no estimate.
    """
    if not user_text:
        return []
    t = with_equals_signs(normalise(user_text))
    if "=" not in t:
        return []
    estimating = mentions_rounding(user_text)
    steps: List[Step] = []
    for m in re.finditer(r"=", t):
        run = _operand_run_before(t, m.start())
        lhs = _trim_left(run)
        if not lhs:
            continue
        lhs_start = m.start() - len(run) + run.rindex(lhs)
        if _is_cut_off(t[:lhs_start], lhs):
            continue
        run_after = _operand_run_after(t, m.end())
        rhs = _trim_right_value(run_after)
        if not rhs:
            continue
        after = t[m.end() + run_after.index(rhs) + len(rhs) :]
        if _VALUE_GOES_ON.match(after) or _REMAINDER.match(after):
            continue
        v, c = evaluate(lhs), evaluate(rhs)
        if v is None or c is None:
            continue
        correct = _matches(v, rhs, c)
        if not correct and _reads_two_ways(lhs, rhs, v, after):
            continue
        # A later step may use the unrounded value of the number that it shows:
        # "22 / 7 = 3.1, 3.1 * 5 = 15.7".
        if (
            nearest
            and not _GAVE_A_NUMBER.search(t, 0, lhs_start)
            and _is_misrounded(v, rhs, nearest)
        ):
            correct = False
        elif correct is False and estimating:
            correct = None if abs(v - c) <= abs(v) * _ESTIMATE_WITHIN else False
        if correct is None:
            continue
        steps.append(Step(re.sub(r"\s+", " ", lhs), re.sub(r"\s+", " ", rhs), correct))
        if len(steps) == _MAX_STEPS:
            break
    return steps


def wrong_steps(user_text: str) -> List[Step]:
    return [s for s in check_shown_arithmetic(user_text) if not s.correct]
