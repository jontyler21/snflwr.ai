"""Text on the admin page is dark enough to read (WCAG 2.1 AA, 1.4.3).

The rule that schools and other public bodies have to meet under the Americans with
Disabilities Act (28 CFR 35.200) names this standard.
"""

import re
from pathlib import Path

import pytest

CSS = (
    Path(__file__).resolve().parents[1] / "api" / "static" / "admin" / "admin.css"
).read_text(encoding="utf-8")
TOKENS = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", CSS))


def _colour(value):
    value = value.strip()
    while value.startswith("var("):
        value = TOKENS[value[4:-1]].strip()
    value = value.lstrip("#")
    return "".join(c * 2 for c in value) if len(value) == 3 else value


def _light(value):
    channels = [int(_colour(value)[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one, other):
    light, dark = sorted((_light(one), _light(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# Every rule that sets both colours itself.
_BOTH = [
    (rule.strip().splitlines()[-1], ground, text)
    for rule, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)
    for ground in re.findall(
        r"(?<![\w-])background(?:-color)?:\s*(var\(--[\w-]+\)|#\w+)\s*;", body
    )
    for text in re.findall(r"(?<![\w-])color:\s*(var\(--[\w-]+\)|#\w+)\s*;", body)
]


def test_the_rules_are_found():
    assert len(_BOTH) > 10


@pytest.mark.parametrize("rule,ground,text", _BOTH, ids=[r[0] for r in _BOTH])
def test_text_stands_out_from_its_ground(rule, ground, text):
    assert contrast(ground, text) >= 4.5, rule


@pytest.mark.parametrize(
    "ground,text",
    [
        ("var(--bg-card)", "var(--text-muted)"),
        ("var(--bg-page)", "var(--text-secondary)"),
        ("var(--bg-sidebar)", "var(--stone-400)"),
    ],
)
def test_quiet_text_can_be_read(ground, text):
    assert contrast(ground, text) >= 4.5
