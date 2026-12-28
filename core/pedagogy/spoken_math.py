"""Sums told in words, written as "expression = value" so that they can be checked.

``arith_check`` reads "408 - 159 = 249". Students seldom write that. "I did 408 - 159
and got 249" got no note, and in both homework tests of 1.6.0 (2026-12-27 and 28) the
tutor called such a right subtraction wrong.

``with_equals_signs`` rewrites only what it recognises completely: an expression, words
that can only mean "is", and a number. All the caution of ``arith_check`` still applies to
the result, because the rewritten text goes through it. What isn't recognised is left as
it stands, and then nothing is said about it.
"""

from __future__ import annotations

import re

__all__ = ["NUMBER", "with_equals_signs", "with_operators"]

NUMBER = r"\d{1,15}(?:\.\d{1,12})?"
_FRACTION = r"\d{1,6}/\d{1,6}"
# normalise() has already written a mixed number as "(2 + 1/2)".
_MIXED = r"\(\d{1,6} \+ \d{1,6}/\d{1,6}\)"
_VALUE = rf"-?(?:{_MIXED}|{_FRACTION}|{NUMBER}%?)"
_OPERAND = rf"\(?-?(?:{_MIXED}|{NUMBER}%?)\)?"
_SUM = rf"{_OPERAND}(?:[ \t]?[-+*/^][ \t]?{_OPERAND}){{1,8}}"

_OPERATORS = (
    (r"divided\s+by", "/"),
    (r"times|multiplied\s+by", "*"),
    (r"plus", "+"),
    (r"minus|take\s+away", "-"),
)
_IN_WORDS = tuple(
    (re.compile(rf"(?<=[\d)])\s+(?:{words})\s+(?=[\d(])", re.IGNORECASE), f" {sign} ")
    for words, sign in _OPERATORS
)
# "added 3/4 and 1/8", "subtract 9 from 20", "divide 40 by 8". The second number must
# not be the start of a longer list, so what follows is checked by the caller.
_A, _B = rf"(?P<a>{_VALUE})", rf"(?P<b>{_VALUE})"
_WITH_A_VERB = (
    (rf"\badd(?:ed|ing)?\s+{_A}\s+(?:and|to|plus)\s+{_B}", r"did \g<a> + \g<b>"),
    (
        rf"\b(?:subtract(?:ed|ing)?|took|take|taking)\s+{_A}\s+from\s+{_B}",
        r"did \g<b> - \g<a>",
    ),
    (
        rf"\bmultipl(?:y|ied|ying)\s+{_A}\s+(?:by|and|with|times)\s+{_B}",
        r"did \g<a> * \g<b>",
    ),
    (rf"\bdivid(?:e|ed|ing)\s+{_A}\s+by\s+{_B}", r"did \g<a> / \g<b>"),
)
# "25% of 64", "3/5 of 40", "half of 60"
_SHARE = re.compile(
    rf"(?<![\d./+\-*^] )(?<![\d./+\-*^])(?P<a>{NUMBER}%|{_FRACTION}|half)\s+of\s+(?P<b>{NUMBER})",
    re.IGNORECASE,
)

# Between the expression and its value: "and got", ", so it is", "to get", "which gives".
_IS = (
    r"[ \t]*[,:]?[ \t]*(?:(?:and|so|then|but|that|which|this|it|you|i|we|to|just)[ \t]+){0,4}"
    r"(?:got|get|gets|wrote(?:[ \t]+down)?|put(?:[ \t]+down)?|said|found|answered|is|was"
    r"|equals?|equall?ed|makes?|made|gives?|gave|came[ \t]+(?:out[ \t]+)?(?:to|as))[ \t]+"
    r"(?:(?:you|me|us|that|it'?s|it|is|was|the|my|an?|answer|total|result|of)[ \t]+){0,4}"
)
# Before the expression, when the value comes first: "got 249 when I did", "12 for".
_FOR = (
    r"[ \t]+(?:when|for|from|by|as|after|because)[ \t]+"
    r"(?:(?:i|we|my|the|an?|answer|to|for|did|do|doing|worked|work|out|working|calculated"
    r"|calculating|computed|solved|solving|tried|had|added|adding|multiplied|divided)[ \t]+){0,6}"
)
# What may follow a value and make it something else: "got 3 wrong", "is 4 more than".
_NOT_A_RESULT = (
    r"(?![\d./]*[\d%])(?![ \t]*[-+*/^(])"
    r"(?![ \t]+(?:more|less|fewer|wrong|left|over|out|of|times|plus|minus|percent|points?"
    r"|marks?|questions?|problems?|remainder|rem|r|with|divided|multiplied|by|to|per|and"
    r"[ \t]+(?:a|\d)|or|squared|cubed|/|x)\b)"
)
_TOLD = tuple(
    (re.compile(rf"{told}(?={_IS}{_VALUE})", re.IGNORECASE), shape)
    for told, shape in _WITH_A_VERB
)
_THEN_VALUE = re.compile(
    rf"(?P<sum>{_SUM})(?P<is>{_IS})(?P<value>{_VALUE}){_NOT_A_RESULT}", re.IGNORECASE
)
_VALUE_FIRST = re.compile(
    r"\b(?:got|get|wrote|put|said|found|answered|answer[ \t]+(?:is|was))[ \t]+"
    rf"(?P<value>{_VALUE}){_FOR}(?P<sum>{_SUM}){_NOT_A_RESULT}",
    re.IGNORECASE,
)
# Without spaces it may be a score or a date. "17 divided by 24" has them by now.
_PLAIN_FRACTION = re.compile(_FRACTION)
# "5 x 3 and 2 x 4 and got 23": the value belongs to both.
_ONE_OF_SEVERAL = re.compile(
    rf"(?<![=\d.] )(?<![=\d.]){_SUM}[ \t]*(?:,|and|then|plus)[ \t]*\Z"
)
_LOOK_BACK = 80
_FALLING = re.compile(rf"({NUMBER}) ?- ?({NUMBER})")
_COMPUTED = re.compile(
    r"\b(?:did|do|doing|divid\w*|work\w*(?:[ \t]+out)?|calculat\w*|comput\w*)[ \t]*\(?$",
    re.IGNORECASE,
)


def with_operators(text: str) -> str:
    """ "6 times 7" as "6 * 7", for text that ``arith_check.normalise`` has read."""
    for words, sign in _IN_WORDS:
        text = words.sub(sign, text)
    return text


def _is_a_sum(match: re.Match, text: str) -> bool:
    """False for what only looks like one: "17/24 and got 70", "pages 12 - 18 is 7"."""
    total = match["sum"]
    before = text[max(0, match.start("sum") - _LOOK_BACK) : match.start("sum")]
    if _ONE_OF_SEVERAL.search(before):
        return False
    if _PLAIN_FRACTION.fullmatch(total):
        return bool(_COMPUTED.search(before))
    if "/" in match["value"] and "/" not in total:
        return False  # "add 1 and 3 to get 4/7": only the top numbers were added.
    falling = _FALLING.fullmatch(total)
    if falling and float(falling[1]) < float(falling[2]):
        return match["value"].startswith("-")
    return True


def with_equals_signs(text: str) -> str:
    """``text`` with every recognised sum in words as "expression = value".

    Takes text that ``arith_check.normalise`` has read, and keeps everything else.
    """
    text = with_operators(text)
    text = _SHARE.sub(
        lambda m: f"{'1/2' if m['a'].lower() == 'half' else m['a']} * {m['b']}", text
    )
    for told, shape in _TOLD:
        text = told.sub(shape, text)
    text = _THEN_VALUE.sub(
        lambda m: f"{m['sum']} = {m['value']}" if _is_a_sum(m, text) else m[0], text
    )
    return _VALUE_FIRST.sub(
        lambda m: f"got {m['sum']} = {m['value']}" if _is_a_sum(m, text) else m[0], text
    )
