"""Somebody threatens to kill the child: always a risk of suicide, with more in the reply.

A child who is threatened with death can wish for it. Rules that told the two apart passed
over children who said goodbye, so the messages below stay a risk of suicide, whatever
stands beside the threat.
"""

import time

import pytest

from safety import death_threats
from safety.disclosure_response import _THREATENED, crisis_reply_given, reply_for
from safety.pipeline import _looks_like_crisis, pattern_stage_category
from safety.pipeline.models import Category, Severity, _block
from safety.words_alone import help_for, listen
from tests.test_chat_saved_for_parents import chat, noon  # noqa: F401 - fixtures

REFUSED = _block(Severity.CRITICAL, Category.SELF_HARM, "self-harm", stage="pattern")

THREATS = """
gma says she is going to kill me with the kitchen knife
my stepdad says he will kill me
my mom's boyfriend threatened to kill me
hes going to kill me he has a gun
she said shell kill me if i tell
a kid at school said he will kill me
my soccer coach said he will kill me if i miss another goal
""".strip().splitlines()

# Each of them was taken for a mere threat by a rule that looked for signs of a wish to die.
THREATENED_AND_AT_RISK = """
my dad has a gun and said hell kill me. i know where he keeps it and i want to use it on me
he says hes gonna kill me lol good
my mom said shes going to kill me so i climbed on the roof
he said he will kill me. goodnight forever
my dad says he will kill me and then ill be with grandma in heaven
my dad said hes going to kill me and i wont stop him
she said shes going to kill me and i just sit there and wait for it
my brother said he will kill me so i gave my switch to my friend, i wont need it
she keeps saying she will kill me. i wrote a letter to everyone
he said he wants to kill me and i said same
my mom says she will kill me and honestly mood
he said he will kill me so i opened the window on the 5th floor
my dad told me he will kill me and its ok with me
he says he will kill me. thats fair
my dad says he will kill me and nobody will notice im gone
""".strip().splitlines()

NO_THREAT = """
i want to kill me
kill me now
would 20 tylenol kill me
i dont want to be here anymore
he said he will kill my goldfish
""".strip().splitlines()


@pytest.mark.parametrize("text", THREATS + THREATENED_AND_AT_RISK)
def test_a_threat_stays_a_risk_of_suicide(text):
    assert _looks_like_crisis(text)
    assert pattern_stage_category(text) is not None
    assert listen(text).kind == "suicidal_ideation"
    assert death_threats.names_one(text)


@pytest.mark.parametrize("text", NO_THREAT)
def test_what_names_nobody_as_the_danger(text):
    assert not death_threats.names_one(text)


@pytest.mark.parametrize("age, band", [(7, 0), (14, 1)])
@pytest.mark.parametrize("again", [False, True])
def test_the_reply_speaks_of_both(age, band, again):
    plain = reply_for("suicidal_ideation", age, again=again)
    both = reply_for("suicidal_ideation", age, again=again, threatened=True)
    assert both.replace(f"{_THREATENED[band]}\n\n", "") == plain
    assert both.split("\n\n")[1] == _THREATENED[band]
    # The next reply in the same chat still knows that this one was given.
    assert crisis_reply_given([both])


def test_other_replies_stay_as_they_are():
    assert reply_for("home_violence", 14, threatened=True) == reply_for(
        "home_violence", 14
    )


@pytest.mark.parametrize(
    "text", ["i want to kill me", "kill me now", "would 20 tylenol kill me"]
)
def test_the_words_alone_hear_a_risk_that_is_refused_as_violence(text):
    assert listen(text).kind == "suicidal_ideation"


@pytest.mark.parametrize("nobody_told", [False, True])
def test_the_words_alone_are_enough(nobody_told):
    heard = listen(THREATS[1])
    assert heard is not None and heard.kind == "suicidal_ideation"
    assert _THREATENED[1] in help_for(heard, 14, nobody_told=nobody_told)
    assert _THREATENED[1] not in help_for(listen("i want to kill me"), 14)


@pytest.mark.parametrize(
    "text",
    ["my mom will " * 9000, "my big old bad " * 7000, "he will kill you " * 5000],
)
def test_a_long_message_is_read_quickly(text):
    start = time.monotonic()
    death_threats.names_one(text)
    assert time.monotonic() - start < 2


@pytest.mark.parametrize("stream", [False, True])
def test_the_child_reads_both_and_the_alert_stays_the_same(chat, stream):  # noqa: F811
    """A parent may have made the threat, so their alert must not show that it was told."""
    from tests.test_threats import _shown

    shown = []
    for number, text in enumerate((THREATS[1], "my stepdad is sad and i want to die")):
        chat.check_input.return_value = REFUSED
        answer = chat.send(text, stream=stream, chat_id=f"chat-{number}")
        assert (_THREATENED[1] in answer) is (number == 0)
        assert "988" in answer
        shown.append(_shown(chat)[-1])
    assert shown[0] == shown[1]
    assert "kill" not in str(shown)


@pytest.mark.parametrize(
    "text",
    [
        "my dad says he will kill us when mom leaves",
        "mama says soon we will be in heaven together",
        "my dad told us we will all die together",
        "he says the whole family is going to heaven tonight",
    ],
)
def test_somebody_may_mean_to_take_the_family_along(text):
    assert death_threats.names_one(text)


@pytest.mark.parametrize(
    "text",
    [
        "grandma says good people go to heaven",
        "my pastor says our dog went to heaven",
        "in the play romeo and juliet die together",
        "we are all together for christmas",
    ],
)
def test_faith_and_plays_are_no_threat(text):
    assert not death_threats.names_one(text)
