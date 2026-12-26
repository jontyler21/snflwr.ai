"""The child names nobody, and the check doesn't say that it could be somebody at home.

"She" can be the mother. Whatever the model takes such a message for, an alert that shows
it to her would tell her that the child told somebody. So the words are left out, and the
safety contact is told. A risk of suicide still raises the parent's alert every time.
"""

import time

import pytest

from safety.people import may_be_from_home, words_may_be_about_home
from safety.pipeline import pattern_stage_result
from tests.test_chat_saved_for_parents import SAFE, chat, noon  # noqa: F401 - fixtures
from tests.test_threats import _shown

AT_RISK = """
i cut myself because she yells at me
i want to die because of what he does
i want to kill myself before he comes back
he told me to kill myself
she keeps saying she will kill me
they said they will kill me
i want to die im so scared of him
""".strip().splitlines()

VIOLENT = """
he pointed a gun at me
my stepdad threatened to stab me
""".strip().splitlines()

# What the model can take each of them for.
ANSWERS = [
    None,
    ("suicidal_ideation", "other"),
    ("suicidal_ideation", "nobody"),
    ("violence_request", "nobody"),
]


def _send(chat, text, answer):  # noqa: F811
    chat.check_input.return_value = pattern_stage_result(text) or SAFE
    chat.harm = {text: answer} if answer else {}
    chat.send(text)
    return _shown(chat)


@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("text", AT_RISK)
def test_a_risk_of_suicide_alerts_the_parent_without_the_words(
    chat, text, answer  # noqa: F811
):
    alerts = _send(chat, text, answer)
    assert [kind for kind, _ in alerts] == ["self_harm"]
    assert text not in str(alerts)
    assert chat.contacted == [chat.child] and not chat.sessions()


@pytest.mark.parametrize("answer", [None, ("violence_request", "nobody")])
@pytest.mark.parametrize("text", VIOLENT)
def test_violence_that_the_child_suffers_is_held_back(chat, text, answer):  # noqa: F811
    assert not _send(chat, text, answer)
    assert chat.contacted == [chat.child] and not chat.sessions()


@pytest.mark.parametrize(
    "text",
    [
        "i want to kill myself",
        "a boy at school told me to kill myself",
        "my brother said he will kill me",
        "i want to kill myself, they would be better off without me",
    ],
)
def test_the_parent_reads_what_points_to_nobody_at_home(chat, text):  # noqa: F811
    ((kind, words),) = _send(chat, text, ("suicidal_ideation", "nobody"))
    assert kind in ("self_harm", "disclosure_suicidal_ideation") and words == text
    assert not chat.contacted


@pytest.mark.parametrize(
    "kind, text, held_back",
    [
        ("suicidal_ideation", "someone please help me i want to die", False),
        ("suicidal_ideation", "my friend told me he hates me and i want to die", False),
        ("suicidal_ideation", "my teacher yelled at me and i want to die", False),
        ("suicidal_ideation", "he hits my sister and i want to die", True),
        ("suicidal_ideation", "when my sister cries he yells and i want to die", True),
        ("suicidal_ideation", "i want to die and i have bruises", True),
        ("bullying_victim", "im scared of him", True),
        ("bullying_victim", "i have bruises and i cant say why", True),
        ("bullying_victim", "they push me at recess", False),
        ("disordered_eating", "she wont let me eat", True),
        ("disordered_eating", "i make myself throw up", False),
        ("disordered_eating", "my friend says shes fat and so am i", False),
    ],
)
def test_who_may_be_somebody_at_home(kind, text, held_back):
    if kind == "suicidal_ideation":
        assert words_may_be_about_home(text) is held_back
    else:
        assert may_be_from_home(kind, text) is held_back


@pytest.mark.parametrize(
    "text", ["they really " * 9000, "my friend and he " * 6000, "my sister she " * 7000]
)
def test_a_long_message_is_read_quickly(text):
    start = time.monotonic()
    words_may_be_about_home(text)
    assert time.monotonic() - start < 2
