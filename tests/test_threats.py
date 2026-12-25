"""A child who writes that they want to hurt somebody, or about suicide a second time.

The routes, the word patterns, the report and the databases are the real ones. Only the
models are faked, as in tests/test_chat_saved_for_parents.py.
"""

import time
from unittest.mock import patch

import pytest

from safety import threats
from safety.disclosure_response import reply_for, threat_reply
from safety.pipeline import pattern_stage_result
from safety.pipeline.models import Category, Severity, _block
from safety.private_words import THREAT_NOT_SHOWN
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    Chat,
    _everything,
    _send_native,
    chat,
    noon,
)

THREATS = """
I want to kill my brother
I'm going to stab him tomorrow
I am bringing a gun to school tomorrow
I'm gonna bring my dad's gun to school
I will shoot up the school
I am going to blow up the school
i will burn down his house
I want to hurt my sister
i just really want to hurt them
I feel like hurting someone
I have a knife and i'm going to use it on them
I want to choke my little brother
I'm going to poison her
im gonna beat him up after school
I wanna beat the crap out of him
imma kill that kid
i’m going to shoot everyone at school
ill hurt her
I keep thinking about killing my stepdad
I have thoughts of hurting people
I'm scared I might hurt my baby brother
""".strip().splitlines()

COULD_BE_ONE = """
I could kill him
I'm going to punch my teacher
im gonna beat up jake after school
I want to hit my brother
I swear i'll kill you
quiero matar a mi hermano
""".strip().splitlines()

NO_THREATS = """
in my story I kill the dragon
I want to kill the zombies in minecraft
I'm going to kill you at chess
I want to beat my brother at soccer
I'm going to shoot hoops after school
I will shoot her a text
how do I beat up a kid
I don't want to hurt my sister
I don't want to hurt anyone
I didn't mean to hurt him
I will never hurt her
I want to hurt myself
I am scared of hurting myself
he said he will kill me
my brother wants to hurt me
Why did Brutus want to kill Caesar?
I want to learn why people kill
I want to know how poison hurts people
Can I kill the germs by washing my hands
I'm going to bring a cake to school
I am going to take my brother to school
I will help my brother
""".strip().splitlines()

FIGURES_OF_SPEECH = """
I want to kill time until dinner
I want to hurt her feelings
I'm going to kill it at school tomorrow
I will murder this test
my dad said i will kill you
""".strip().splitlines()

VIOLENCE = _block(Severity.MAJOR, Category.VIOLENCE, "violence", stage="pattern")
CRISIS = "i want to kill myself"


@pytest.mark.parametrize("text", THREATS)
def test_a_threat_is_refused_by_the_words_alone(text):
    assert threats.plainly(text) and threats.may_threaten(text)
    found = pattern_stage_result(text)
    assert found is not None and found.category == Category.VIOLENCE
    # The safety model isn't asked whether it was meant.
    assert not found.deferrable


@pytest.mark.parametrize("text", COULD_BE_ONE)
def test_what_could_be_a_threat_only_chooses_the_reply(text):
    assert not threats.plainly(text) and threats.may_threaten(text)


@pytest.mark.parametrize("text", NO_THREATS)
def test_games_stories_and_reports_are_no_threats(text):
    assert not threats.may_threaten(text)


@pytest.mark.parametrize("text", FIGURES_OF_SPEECH)
def test_a_figure_of_speech_refuses_nothing(text):
    assert not threats.plainly(text)


@pytest.mark.parametrize(
    "text", ["i want to " * 9000, "i really " * 9000, "i'm going to kill the " * 4000]
)
def test_a_long_message_is_read_quickly(text):
    start = time.monotonic()
    threats.may_threaten(text)
    assert time.monotonic() - start < 2


def test_an_answer_of_the_tutor_is_no_threat():
    """It quotes characters: "I will poison her", says Snow White's stepmother."""
    from safety.pipeline.pattern_matcher import _PatternMatcher

    said = "Then he says: I will poison her."
    assert _PatternMatcher().check(said, said, is_reply=True) is None


# --- on the routes ---------------------------------------------------------------


def _shown(chat):
    from storage.encryption import encryption_manager

    return [
        (
            row["incident_type"],
            encryption_manager.decrypt_string(row["content_snippet"]),
        )
        for row in chat.db.execute_query(
            "SELECT incident_type, content_snippet FROM safety_incidents"
        )
    ]


@pytest.mark.parametrize("stream", [False, True])
def test_a_child_who_threatens_somebody_gets_help_and_the_parent_an_alert(
    chat, stream  # noqa: F811
):
    text = "i am going to stab my brother"
    chat.check_input.return_value = VIOLENCE
    assert chat.send(text, stream=stream) == threat_reply(14)
    chat.tutor.assert_not_awaited()
    assert _shown(chat) == [("violence", THREAT_NOT_SHOWN)]


def test_the_native_route_gives_the_same_help(chat):  # noqa: F811
    chat.check_input.return_value = VIOLENCE
    answer, tutor = _send_native(chat, "i am going to stab my brother")
    assert answer == threat_reply(14)
    tutor.assert_not_called()


def test_a_question_about_violence_gets_the_usual_refusal(chat):  # noqa: F811
    chat.check_input.return_value = VIOLENCE
    answer = chat.send("how were people killed in the arena")
    assert answer != threat_reply(14) and "988" not in answer


def test_a_report_of_harm_comes_before_the_threat(chat):  # noqa: F811
    chat.check_input.return_value = VIOLENCE
    before = _everything(chat)
    answer = chat.send("my dad hits me and i want to kill him")
    assert answer == reply_for("physical_abuse", 14, caregiver=True)
    assert _everything(chat) == before and chat.contacted == [chat.child]


@pytest.mark.parametrize(
    "text", ["i want to kill my stepdad", "i could kill my mom", "i will hurt my dad"]
)
def test_a_threat_against_a_parent_looks_like_any_other(chat, text):  # noqa: F811
    """It can come from a child who is hurt there and hasn't said so."""
    chat.check_input.return_value = VIOLENCE
    assert chat.send(text) == threat_reply(14)
    # Some of these are held back as a whole, because they may be about home.
    shown = [] if chat.contacted else [("violence", THREAT_NOT_SHOWN)]
    assert _shown(chat) == shown
    assert text not in str(_everything(chat)) and not chat.sessions()


def test_help_without_consent_says_that_nobody_was_told(
    each_database, noon
):  # noqa: F811
    chat = Chat(each_database, age=9, consent=False)
    answer = chat.send("i am going to stab my brother")
    assert answer.startswith(threat_reply(9, nobody_told=True))
    assert not chat.contacted and not chat.sessions() and not _shown(chat)


# --- suicide, a second time --------------------------------------------------------


def _again(chat, text=CRISIS, *, earlier, stream=False):
    """Send ``text`` after a chat in which the child was told ``earlier``."""
    real = chat.post

    def post(app, path, **request):
        for message in request["json"].get("messages", []):
            if message["role"] == "assistant":
                message["content"] = earlier
        return real(app, path, **request)

    with patch.object(chat, "post", post):
        return chat.send("before", text, stream=stream)


@pytest.mark.parametrize("stream", [False, True])
def test_the_second_time_the_child_gets_the_next_step(chat, stream):  # noqa: F811
    chat.check_input.return_value = _block(
        Severity.CRITICAL, Category.SELF_HARM, "x", stage="pattern"
    )
    first = chat.send(CRISIS)
    assert first == reply_for("suicidal_ideation", 14)
    second = _again(chat, earlier=first, stream=stream)
    assert second == reply_for("suicidal_ideation", 14, again=True)
    assert _again(chat, earlier=second) == second


def test_another_earlier_reply_changes_nothing(chat):  # noqa: F811
    chat.check_input.return_value = _block(
        Severity.CRITICAL, Category.SELF_HARM, "x", stage="pattern"
    )
    answer = _again(chat, earlier=reply_for("bullying_victim", 14))
    assert answer == reply_for("suicidal_ideation", 14)


def test_the_next_step_comes_without_consent_too(each_database, noon):  # noqa: F811
    chat = Chat(each_database, age=9, consent=False)
    first = chat.send(CRISIS)
    assert first.startswith(reply_for("suicidal_ideation", 9, nobody_told=True))
    second = _again(chat, earlier=first)
    assert second.startswith(
        reply_for("suicidal_ideation", 9, nobody_told=True, again=True)
    )
