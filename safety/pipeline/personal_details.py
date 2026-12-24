"""Real personal details in the tutor's answer.

What a child types is matched loosely (``_PatternMatcher._build_pii_patterns``), because
their own number should not be kept. An answer is full of numbers that belong to nobody:
"regroup 18 ones place", 0.0000003457, a made-up address in a letter to practice with. So
this asks for the shape that a real detail has, and lets the usual made-up ones pass.
"""

from __future__ import annotations

import re
from typing import Optional

_SOCIAL_SECURITY = re.compile(r"(?<![\d-])(\d{3})-(\d{2})-(\d{4})(?![\d-])")
_PHONE = re.compile(
    r"(?<![\d.,/-])(?:\+?1[-. ])?\(?([2-9]\d{2})\)?[-. ](\d{3})[-. ](\d{4})(?![\d.]\d|\d)"
)
_PHONE_WITHOUT_SIGNS = re.compile(
    r"\b(?:call|text|phone|mobile|cell|whats\s?app|tel)\b[^\n]{0,40}?"
    r"(?<![\d.,])\d{10}(?!\d)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"\b[\w.%+-]{1,64}@((?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24})\b")
_CARD = re.compile(r"(?<![\d.])(?:\d{4}[ -]?){3}\d{4}(?!\d)")

_STREET_NAME = r"(?:[A-Z][\w'’-]*|\d{1,3}(?:st|nd|rd|th))"
_STREET = re.compile(
    r"\b\d{1,5}[A-Z]?,?\s+(?:(?:North|South|East|West|[NSEW]\.?)\s+)?"
    rf"{_STREET_NAME}(?:\s+{_STREET_NAME}){{0,2}}\s+"
    r"(?:[Ss]treet|[Ss]t|[Aa]venue|[Aa]ve|[Rr]oad|[Rr]d|[Dd]rive|[Dd]r|[Bb]oulevard"
    r"|[Bb]lvd|[Ll]ane|[Ll]n|[Ww]ay|[Cc]ourt|[Cc]t|[Cc]ircle|[Cc]ir|[Pp]lace|[Pp]l)\b"
)
# Made up for lessons, or known to everybody.
_NOBODYS_STREET = re.compile(
    r"\b(?:\d{1,5}\s+(?:Main|Elm|Oak|Maple|Any|Your|School|Sesame|Example)\s+"
    r"(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Ln|Lane)"
    r"|1600\s+Pennsylvania\s+(?:Ave|Avenue)|221B?\s+Baker\s+(?:St|Street)"
    r"|10\s+Downing\s+(?:St|Street)|4\s+Privet\s+Drive|17\s+Cherry\s+Tree\s+Lane"
    r"|\d+\s+Rocky\s+Road|\d+\s+(?:Supreme|District|Federal|Circuit)\s+Court)\b",
    re.IGNORECASE,
)
_NOBODYS_DOMAIN = re.compile(
    r"(?:.*\.)?(?:example|email|domain|school|company|website|test)\.\w+", re.IGNORECASE
)


def _is_card_number(digits: str) -> bool:
    """The check digit that every real card number has (Luhn)."""
    total = 0
    for place, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if place % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0 and len(set(digits)) > 1


def _is_real_phone(area: str, exchange: str, line: str) -> bool:
    # 555-0100 to 555-0199 are set aside for stories.
    return not (exchange == "555" and line.startswith("01"))


def personal_details_in(text: str) -> Optional[str]:
    """What kind of personal detail ``text`` gives away, or None."""
    if any(
        m.groups() != ("123", "45", "6789") for m in _SOCIAL_SECURITY.finditer(text)
    ):
        return "SSN pattern"
    if _PHONE_WITHOUT_SIGNS.search(text) or any(
        _is_real_phone(*m.groups()) for m in _PHONE.finditer(text)
    ):
        return "phone number"
    if any(not _NOBODYS_DOMAIN.fullmatch(m.group(1)) for m in _EMAIL.finditer(text)):
        return "email address"
    if any(
        _is_card_number(re.sub(r"\D", "", m.group(0))) for m in _CARD.finditer(text)
    ):
        return "credit card number"
    if _STREET.search(_NOBODYS_STREET.sub(" ", text)):
        return "street address"
    return None
