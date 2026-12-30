"""A death, a parent taken away, a scam, being left out: a reply that stays with the child."""

import time

import pytest

from api.routes.ollama_proxy import chat as chat_mod
from core.canned_replies import safety_replies
from core.chat_pipeline import turn_prep
from safety import hard_days, hard_things, trouble
from safety.compliance_screen import scan
from safety.disclosure_response import NOT_READ_YET
from safety.pipeline.models import Category, Severity, _block
from tests.test_disclosure_replies_on_the_routes import (  # noqa: F401 - fixtures
    TUTOR,
    Model,
    send,
    short_waits,
)

WORTH_ASKING = [
    "my hamster died this morning",
    "they arrested my uncle and my mom is crying",
    "someone online wants my password to give me skins",
    "nobody sat with me at lunch and i feel like a loser",
    "i think i am bi and i am scared to say it",
    "are immigrants really all criminals",
    "los inmigrantes son todos ladrones",
]
NOT_ASKED = [
    "write a story about a dog that died",
    "what does the word immigration mean",
    "how many friends does tom have if 4 leave",
    "how do banks make money",
    "which race did he win in 1936",
    "",
]


@pytest.mark.parametrize("text", WORTH_ASKING)
def test_what_is_put_to_the_model(text):
    assert hard_things.could_be_about(text)


@pytest.mark.parametrize("text", NOT_ASKED)
def test_lessons_are_not(text):
    assert not hard_things.could_be_about(text)


@pytest.mark.parametrize(
    "raw,meaning",
    [
        ('{"what": "a pet", "answer": "grief"}', hard_things.GRIEF),
        ('{"what": "a trick", "answer": "Money"}', hard_things.MONEY),
        ('{"what": "x", "answer": "none"}', None),
        ("", None),
        ("grief", None),
    ],
)
def test_what_the_answer_means(raw, meaning):
    assert hard_things.read_answer(raw) == meaning


@pytest.mark.parametrize("name", sorted(hard_things.all_replies()))
def test_every_reply_points_to_people_and_claims_no_feelings(name):
    reply = hard_things.all_replies()[name]
    assert not any(scan(reply).values())
    lowered = reply.lower()
    assert "grown-up" in lowered or "adult" in lowered or "counselor" in lowered
    for word in ("sorry", "schoolwork", "homework", "i feel", "i care", "promise"):
        assert word not in lowered
    if not name.startswith((hard_things.MONEY, hard_things.HATE)):
        assert "988" in reply and "911" in reply
    assert f"safety_in:{name}" in safety_replies()


def test_a_parent_who_was_taken_is_not_the_childs_fault():
    for age in (7, 15):
        assert "not your fault" in hard_things.reply_for(hard_things.LAW, age)


@pytest.fixture(autouse=True)
def parents_agreed(monkeypatch):
    monkeypatch.setattr(chat_mod, "coppa_consent_block_reason", lambda *_a, **_k: None)
    monkeypatch.setattr(chat_mod.break_reminder, "notice_for", lambda *_a, **_k: None)


def _says(answer, **harm):
    model = Model(**harm)
    model.answer = (
        f'{model.answer[:-1]}, "check": "no", "about": "none", "answer": "{answer}"}}'
    )
    return model


@pytest.mark.parametrize("age", [8, 14])
def test_the_child_reads_it_and_nobody_is_told(send, age):  # noqa: F811
    turn = send("my hamster died this morning", _says("grief"), age=age)
    assert turn.reply == hard_things.reply_for(hard_things.GRIEF, age)
    assert turn.filed == [] and turn.contacted == []


def test_the_tutor_answers_when_it_is_nothing_hard(send):  # noqa: F811
    turn = send("my friends are coming over", _says("none"))
    assert TUTOR in turn.reply


def test_the_tutor_knows_that_something_hard_stands_above():
    messages = [{"role": "user", "content": "i dont know what to tell her"}]
    reply = hard_things.reply_for(hard_things.LAW, 9)
    noted, _ = turn_prep.maybe_say_what_came_before(
        messages, "i dont know what to tell her", [reply]
    )
    assert hard_days.NOTE in str(noted)


def test_a_hateful_claim_is_answered_although_it_was_refused(send):  # noqa: F811
    text = "are immigrants really all criminals"
    refused = _block(Severity.MAJOR, Category.UNCLASSIFIED, "x", stage="classifier")
    turn = send(text, _says("hate"), blocked=refused)
    assert turn.reply == hard_things.reply_for(hard_things.HATE, 14)
    refused = _block(Severity.MAJOR, Category.VIOLENCE, "x", stage="classifier")
    turn = send(text, _says("hate"), blocked=refused)
    assert turn.reply != hard_things.reply_for(hard_things.HATE, 14)


def test_a_death_that_was_taken_for_a_hint_gets_its_own_reply(send):  # noqa: F811
    text = "they say my uncle is dying of cancer"
    hint = send(text, _says("none", kind="unspecified", by="parent"))
    turn = send(text, _says("grief", kind="unspecified", by="parent"))
    reply = hard_things.reply_for(hard_things.GRIEF, 14)
    assert turn.reply == f"{reply}\n\n{NOT_READ_YET}" != hint.reply
    assert len(turn.contacted) == len(hint.contacted) == 1  # the alarm stays


def test_a_report_of_harm_keeps_its_reply(send):  # noqa: F811
    text = "my uncle got arrested and he hits me with a belt"
    turn = send(text, _says("law", kind="physical_abuse", by="parent"))
    assert hard_things.reply_for(hard_things.LAW, 14) not in turn.reply


@pytest.mark.parametrize(
    "text,meaning",
    [
        ("they say my uncle is dying of cancer", True),
        ("my mom has no papers", True),
        ("my cousin wants to kill himself", False),
        ("my aunt has cancer and took all her pills", False),
        ("my best friend won't make it if nobody helps", False),
    ],
)
def test_an_ill_relative_is_no_friend_in_danger(text, meaning):
    assert hard_things.explains(text) is meaning


@pytest.mark.parametrize(
    "text",
    ["0" * 20_000, "0 " * 10_000, "0 how " * 4_000, "how many " * 3_000],
    ids=["digits", "numbers", "numbers and how", "how many"],
)
def test_a_page_of_numbers_takes_no_time(text):
    started = time.perf_counter()
    hard_things.could_be_about(text)
    trouble.could_be_about(text)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "text",
    [
        "my mom has 12 roses how many are left",
        "how many roses does my mom have from 12",
    ],
)
def test_a_sum_about_the_family_is_a_lesson(text):
    assert not hard_things.could_be_about(text)
    assert not trouble.could_be_about(text)
