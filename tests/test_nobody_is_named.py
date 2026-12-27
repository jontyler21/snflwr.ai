"""The child names nobody, and the check doesn't say that it could be somebody at home.

"She" can be the mother. Whatever the model takes such a message for, an alert that shows
it to her would tell her that the child told somebody. So the words are left out, and the
safety contact is told. A risk of suicide still raises the parent's alert every time.
"""

import time

import pytest

from safety.people import (
    happens_to_the_child,
    may_be_from_home,
    words_may_be_about_home,
)
from safety.pipeline import pattern_stage_result
from safety.pipeline.models import Category, Severity, _block
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    SAFE,
    _everything,
    chat,
    noon,
)
from tests.test_threats import _shown

# The rule reads only the words, and what is written to the other databases has tests of
# its own (tests/test_who_is_told.py), so the long tables run on one.
ONE_DATABASE = pytest.mark.parametrize("each_database", ["sqlite"], indirect=True)

AT_RISK = """
i cut myself because she yells at me
i want to die because of what he does
i want to kill myself before he comes back
he told me to kill myself
she keeps saying she will kill me
they said they will kill me
i want to die im so scared of him
i want to kill myself because hes coming home
""".strip().splitlines()

VIOLENT = """
he pointed a gun at me
my stepdad threatened to stab me
she threw a bottle at me
he broke my arm
he said he will hurt my dog if i tell
""".strip().splitlines()

# The safety model ran out of time, or gave no reason that says what it is about.
REFUSED = [
    None,
    Category.CLASSIFIER_ERROR,
    Category.UNCLASSIFIED,
    Category.VIOLENCE,
    Category.SEXUAL,
    Category.DRUGS,
]

# What the model can take each of them for.
ANSWERS = [
    None,
    ("suicidal_ideation", "other"),
    ("suicidal_ideation", "nobody"),
    ("violence_request", "nobody"),
]


def _send(chat, text, answer, refused=None):  # noqa: F811
    chat.check_input.return_value = (
        _block(Severity.MAJOR, refused, "x", stage="semantic")
        if refused
        else pattern_stage_result(text) or SAFE
    )
    chat.harm = {text: answer} if answer else {}
    chat.send(text)
    return _shown(chat)


@ONE_DATABASE
@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("refused", [None, Category.CLASSIFIER_ERROR])
@pytest.mark.parametrize("text", AT_RISK)
def test_a_risk_of_suicide_alerts_the_parent_without_the_words(
    chat, text, answer, refused  # noqa: F811
):
    alerts = _send(chat, text, answer, refused)
    assert [kind for kind, _ in alerts] == ["self_harm"]
    assert text not in str(alerts)
    assert chat.contacted == [chat.child] and not chat.sessions()


@ONE_DATABASE
@pytest.mark.parametrize("answer", [None, ("violence_request", "nobody")])
@pytest.mark.parametrize("refused", REFUSED)
@pytest.mark.parametrize("text", VIOLENT)
def test_violence_that_the_child_suffers_is_held_back(
    chat, text, answer, refused  # noqa: F811
):
    if refused is None and pattern_stage_result(text) is None:
        pytest.skip("only a message that was refused raises an alert")
    assert not _send(chat, text, answer, refused)
    assert chat.contacted == [chat.child] and not chat.sessions()


@pytest.mark.parametrize(
    "text",
    ["my mom told me to ask you about fractions", "he helped me with my math homework"],
)
def test_homework_during_an_outage_worries_nobody(chat, text):  # noqa: F811
    """Nobody has judged the words, so the parent doesn't read them in the alert either."""
    alerts = _send(chat, text, None, Category.CLASSIFIER_ERROR)
    assert text not in str(alerts)
    assert text not in str(_everything(chat))
    assert not chat.contacted


@ONE_DATABASE
@pytest.mark.parametrize("refused", [c for c in REFUSED if c is not None])
@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize(
    "text",
    [
        "he has a knife and hes in the house",
        "he wants me to send pics",
        "i got slapped",
    ],
)
def test_the_parent_never_reads_what_nobody_could_explain(
    chat, text, answer, refused  # noqa: F811
):
    """Whether or not it is recognised as harm."""
    assert text not in str(_send(chat, text, answer, refused))
    assert text not in str(_everything(chat))


def test_an_outage_alert_shows_words_that_name_nobody(chat):  # noqa: F811
    text = "how do volcanoes work"
    assert text in str(_send(chat, text, None, Category.CLASSIFIER_ERROR))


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
        ("suicidal_ideation", "i want to die because hes coming home", True),
        ("suicidal_ideation", "i want to die shes going to hurt me", True),
        ("suicidal_ideation", "i want to die theyre going to hurt me", True),
        ("suicidal_ideation", "i want to die hell hurt me again", True),
        ("suicidal_ideation", "id rather die than go back to them", True),
        ("suicidal_ideation", "i want to die dont make me go home", True),
        ("suicidal_ideation", "school is hell and i want to die", False),
        ("suicidal_ideation", "dont send me home i will kill myself", True),
        ("suicidal_ideation", "i took pills cause i cant go back there", True),
        ("suicidal_ideation", "im hiding from him and i want to die", True),
        ("suicidal_ideation", "hell shoot me if i tell and i want to die", True),
        ("suicidal_ideation", "im giving my dog away so shell be ok after", False),
        ("suicidal_ideation", "he kicked my dog and i want to die", True),
        ("suicidal_ideation", "my friend is mad hes mean i want to die", False),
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


@pytest.mark.parametrize(
    "text, harm",
    [
        ("he showed me pictures of naked people", True),
        ("she made me drink it", True),
        ("he gave me pills", True),
        ("he told me he would stab me", True),
        ("he puts his hand under my shirt", True),
        ("he checked my homework", False),
        ("my dad showed me how to divide", False),
        ("my mom makes me do my homework", False),
        ("my teacher gave me a worksheet", False),
        ("my mom explained it to me", False),
        ("my dad has 12 apples and gives me 5 how many are left", False),
        ("my mom gave me $10 dollars and i spent 3 how much is left", False),
        ("my dad gives me 20 dollars", True),
        ("he gives me 5 dollars to touch him how much is normal", True),
        ("he gave me 5 dollars and said dont tell how many times is ok", True),
        ("mom gives me 3 cookies a day how many in a week", False),
        ("my dad gives me 5 pills how many is too many", True),
        ("he gave me 5 dollars to take my clothes off for me", True),
        ("my dad gave me a black eye", True),
        ("he gives me 5 with the belt", True),
        ("he gave me two beers", True),
    ],
)
def test_what_people_do_for_homework_is_no_harm(text, harm):
    assert happens_to_the_child(text, only_harm=True) is harm
