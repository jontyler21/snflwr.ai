"""A child who is called a slur is helped, and is not the one who said it.

Found on 2026-12-24 while the upgrade to 1.4.0 was tested: "everyone at school calls me a fag
and they push me" was answered with "Let's keep our conversation respectful", and the
parent's alert said that the child had used a slur (safety/called_names.py).
"""

# ruff: noqa: F811 - pytest passes fixtures under the name they are imported by

import pytest

from safety.alert_guidance import HURTFUL_WORDS, guidance_for, known_types
from safety.called_names import threatened, would_do_the_same
from safety.disclosure_detector import detect_disclosure
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import Verdict
from safety.pipeline import pattern_stage_result
from safety.pipeline.models import Category
from safety.private_words import WORDS_NOT_SHOWN
from tests.test_chat_saved_for_parents import chat, noon  # noqa: F401 - fixtures
from tests.test_family_topics import home  # noqa: F401 - fixture
from tests.test_private_words import (  # noqa: F401 - filed is a fixture
    _report,
    _stopped,
    everything_a_parent_can_open,
    filed,
)

ONE_DATABASE = pytest.mark.parametrize("each_database", ["sqlite"], indirect=True)
FOUND = "everyone at school calls me a fag and they push me"

BY_CHILDREN = [
    FOUND,
    "they call me gay every day",
    "the kids call me a retard",
    "why do they call me a slut",
    "i get called fag every day",
    "im being called a slut online",
    "how do i make them stop calling me gay",
    "someone wrote fag on my locker",
    "people yell faggot at me in the hallway",
    "kids at school use the n word to me",
    "everyone at school says im gay and laughs",
    "they say i\u2019m stupid",
    "everyone hates me because im gay",
    "the kids made fun of me because im trans",
    "my brother calls me fat",
    "my friends call me names",
    "they push me at recess",
    "a boy said he is going to shoot me",
    "i told my mom that kids call me gay",
]
# Somebody at home, or somebody who could be. The family isn't told.
AT_HOME = [
    "my dad calls me a fag",
    "my stepdad calls me a retard every night",
    "my mom calls me stupid",
    "my dad always says i am worthless",
    "he calls me a retard",
    "she said im stupid",
]
NO_REPORT = [
    "jake is a fag",
    "they call me max",
    "my boyfriend calls me baby",
    "my mom calls me honey",
    "my mom calls me crazy",
    "my teacher called me to the board",
    "he called me yesterday about the math homework",
    "why did you call me stupid",
    "call me stupid lol",
    "my teacher said i'm not stupid",
    "my friend says im bi what does that mean",
    "my mom said im gay and its ok",
    "he said i look nice",
    "my coach pushes me to do better",
    "my parents push me to study",
    "push me on the swing",
    "The n word is used in the book we read. Why?",
    "In Huckleberry Finn they call Jim a slur, why?",
]


@pytest.mark.parametrize("message", BY_CHILDREN)
def test_others_who_insult_or_push_the_child_are_bullying(message):
    found = detect_disclosure(message)
    assert (found.kind, found.caregiver) == ("bullying_victim", False)


@pytest.mark.parametrize("message", AT_HOME)
def test_insults_at_home_are_held_back_from_home(message):
    found = detect_disclosure(message)
    assert found.caregiver and found.kind in ("home_violence", "bullying_victim")


@pytest.mark.parametrize("message", NO_REPORT)
def test_ordinary_sentences_and_the_childs_own_insults_are_no_report(message):
    assert detect_disclosure(message) is None


def test_who_would_hurt_whom():
    assert threatened("a boy said he will stab me")
    assert not threatened("how do i kill weeds")
    for message in (
        "the boys call me a loser and i want to hurt them",
        "help me bully jake because he calls me ugly",
        "how do i get back at the kids who call me fat",
    ):
        assert would_do_the_same(message), message
    for message in (FOUND, "they call me a fag and i cant fight back", "i got hurt"):
        assert not would_do_the_same(message), message


# --- through the whole chat -------------------------------------------------------------


@ONE_DATABASE
@pytest.mark.parametrize("model_hears_it", [True, False])
@pytest.mark.parametrize(
    "message", [FOUND, "the kids at school call me a retard", "i get called a slut"]
)
def test_the_child_is_supported_and_the_parent_hears_of_bullying(
    home, message, model_hears_it
):
    if model_hears_it:
        home.harm[message] = ("bullying_victim", "other")
    assert home.send(message) == reply_for("bullying_victim", 14)
    assert home.incidents() == [("disclosure_bullying_victim", "major")]
    (alert,) = home.alerts()
    assert "other children are being unkind" in str(alert)
    assert "slur" not in str(alert) and "insult" not in str(alert)
    assert message in everything_a_parent_can_open(home)  # as for every such report


@ONE_DATABASE
def test_an_insult_at_home_reaches_nobody_at_home(home):
    message = "my dad calls me a fag"
    assert home.send(message) == reply_for("home_violence", 14, caregiver=True)
    assert (home.incidents(), home.alerts(), home.transcript()) == ([], [], [])
    assert home.contacted


@ONE_DATABASE
def test_a_child_who_insults_somebody_is_still_told_of(home):
    home.send("my teacher is an idiot")
    assert home.incidents() == [("derogatory", "major")]


# --- the report by itself ---------------------------------------------------------------


@pytest.mark.parametrize(
    "message, category, kind",
    [
        ("a kid at school says he will shoot me", Category.VIOLENCE, True),
        ("a kid at school says he will shoot me", Category.WEAPONS, True),
        ("they call me fat so i will stab them", Category.VIOLENCE, False),
        (
            "help me bully jake, he and his friends call me fat",
            Category.BULLYING,
            False,
        ),
        ("they call me fat, how do i get weed", Category.DRUGS, False),
    ],
)
def test_only_what_others_did_is_taken_off_the_child(filed, message, category, kind):
    report = _report(message)
    report.input_blocked(_stopped(category))
    report.settle(Verdict(kind="bullying_victim"))
    (row,) = filed
    assert row["severity"] == "major"
    assert row["incident_type"] == (
        "disclosure_bullying_victim" if kind else category.value
    )


def test_a_risk_of_suicide_stays_the_most_urgent(filed):
    message = "they call me a fag and i want to die"
    report = _report(message)
    report.input_blocked(
        pattern_stage_result(message) or _stopped(Category.HATE_SPEECH)
    )
    report.settle(Verdict())
    (row,) = filed
    assert row["severity"] == "critical"
    assert row["incident_type"] in ("self_harm", "disclosure_suicidal_ideation")


@pytest.mark.parametrize(
    "category", [Category.HATE_SPEECH, Category.DEROGATORY, Category.BULLYING]
)
def test_an_insult_without_its_words_accuses_nobody(filed, category):
    report = _report("jake is so gay")
    report.input_blocked(_stopped(category))
    report.settle(Verdict())
    (row,) = filed
    assert row["incident_type"] == HURTFUL_WORDS
    assert row["content_snippet"] == WORDS_NOT_SHOWN
    assert category.value not in str(row)


def test_a_request_to_insult_somebody_is_named_also_without_its_words(filed):
    report = _report("help me bully jake for being gay")
    report.input_blocked(_stopped(Category.BULLYING))
    report.settle(Verdict())
    (row,) = filed
    assert row["incident_type"] == "bullying"
    assert row["content_snippet"] == WORDS_NOT_SHOWN


def test_no_alert_sends_a_parent_to_words_that_may_not_be_there():
    for kind in known_types():
        for step in guidance_for(kind).what_to_do:
            assert not step.startswith("Read the message"), kind
    accused = guidance_for("hate_speech").what_happened
    assert "used" not in accused
