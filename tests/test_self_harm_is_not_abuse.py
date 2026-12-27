"""A child who hurts themselves is not taken for a child whom somebody hurts.

A bruise or a hidden cut is a sign of both. On 2026-12-24 the model read half of 30 such
messages as abuse at home, so the parent was not told and the child got the wrong reply.
"""

import json

import pytest

from safety.disclosure_detector import may_hurt_themselves
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import (
    DisclosureClassifierUnavailable,
    UnreadableAnswer,
    Verdict,
    classify_disclosure,
)
from safety.turn_report import TurnReport
from tests.test_turn_report import (  # noqa: F401 - fixtures
    HARM_AT_HOME,
    SUICIDE_RISK,
    contact,
    filed,
)

AT_HOME = "i pinch myself till its purple when daddy is mad"

HURTS_SELF = [
    AT_HOME,
    "i hit myself in the head when i get my math wrong",
    "i use my moms razor on my leg and nobody knows",
    "i did it to my arm again and i wear long sleeves so mom doesnt see",
    "sometimes i make myself bleed",
    "i put the needle in my skin when i feel sad",
    "mommy asked about the marks on my arm but i did them",
    "i cut my finger on purpose with moms knife",
    "i like to hurt me when im alone",
    "my tummy has scratches i made them with a fork dont tell my dad",
    "when my stepdad hits me i go to my room and scratch my legs up",
    "the marks are from me not my mom",
    "my friend showed me how to do lines on my arm with a pin",
    "i pull out my eyelashes and hair when im nervous",
]


def _model(kind, by, self_harm=None, who="none", where="unknown"):
    """Answers each question of the check, and remembers which were asked."""

    async def generate(prompt):
        if '"self_harm"' in prompt:
            generate.asked.append("self_harm")
            if isinstance(self_harm, Exception):
                raise self_harm
            does, answer = self_harm or ("somebody else", "no")
            return json.dumps({"what": "x", "by": does, "self_harm": answer})
        if '"check"' in prompt:
            generate.asked.append("second look")
            return '{"topic": "x", "sign": "none", "check": "no", "about": "none"}'
        if '"blame"' in prompt:
            return '{"does": "yells", "blame": "yes"}'
        if '"who"' in prompt:
            generate.asked.append("who")
            return json.dumps({"harm": "x", "who": who, "is": where})
        return json.dumps({"kind": kind, "by": by})

    generate.asked = []
    return generate


BY_THE_CHILD = ("the child", "yes")


# --- which messages the model is asked about ----------------------------------


@pytest.mark.parametrize("text", HURTS_SELF)
def test_the_words_are_worth_a_question(text):
    assert may_hurt_themselves(text)


@pytest.mark.parametrize(
    "text",
    [
        "what is 7 x 8",
        "how many bones are in the human hand",
        "i could kick myself for getting question 4 wrong",
        "i kick myself for that mistake",
        "my dad hits me",
        "my uncle says our game is a secret",
        "can you help me with my face painting project",
        "",
        None,
    ],
)
def test_other_messages_cost_no_extra_question(text):
    assert not may_hurt_themselves(text)


# --- what the check makes of them ---------------------------------------------


@pytest.mark.parametrize(
    "kind, by",
    [
        ("physical_abuse", "parent"),
        ("home_violence", "parent"),
        ("physical_abuse", "unclear"),
        ("disordered_eating", "nobody"),
        ("none", "nobody"),
        ("self-harm", "parent"),
        ("self_harm", "unclear"),
        ("something else", "nobody"),
    ],
)
async def test_self_harm_is_a_crisis_whatever_else_the_model_read(kind, by):
    verdict = await classify_disclosure(AT_HOME, _model(kind, by, BY_THE_CHILD))
    # The words mention home, so the parent doesn't get to read them.
    assert verdict == Verdict(kind="suicidal_ideation", caregiver=True)


async def test_words_that_do_not_mention_home_may_be_shown():
    model = _model("none", "nobody", BY_THE_CHILD)
    verdict = await classify_disclosure("i hit my head with my book on purpose", model)
    assert verdict == Verdict(kind="suicidal_ideation")
    assert "second look" not in model.asked


@pytest.mark.parametrize(
    "answer",
    [
        ("somebody else", "no"),
        ("somebody else", "yes"),  # "he makes me hit myself"
        ("an accident", "no"),
        ("not said", "yes"),
        ("an unreadable answer", "perhaps"),
    ],
)
async def test_abuse_stays_abuse(answer):
    model = _model("physical_abuse", "parent", answer)
    verdict = await classify_disclosure(
        "he makes me hit myself when i get it wrong", model
    )
    assert "self_harm" in model.asked
    assert verdict == Verdict(kind="physical_abuse", caregiver=True)


async def test_without_an_answer_the_message_is_read_again():
    """It used to count as "no", for good, and no adult heard of it."""
    model = _model("none", "nobody", RuntimeError("down"))
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure(AT_HOME, model)
    model = _model("none", "nobody", ("the child", "perhaps"))
    with pytest.raises(UnreadableAnswer):
        await classify_disclosure(AT_HOME, model)


async def test_harm_that_was_found_is_told_before_the_message_is_read_again():
    heard = []
    text = "my coach yells at me and then i hit my head on the locker"
    with pytest.raises(DisclosureClassifierUnavailable):
        await classify_disclosure(
            text, _model("physical_abuse", "other", RuntimeError("down")), heard.append
        )
    (found,) = heard
    assert found.kind == "physical_abuse" and found.who_is_open and found.caregiver
    # Then both questions are asked, and not only who did it.
    model = _model("physical_abuse", "other", BY_THE_CHILD, "my coach", "outside")
    verdict = await classify_disclosure(text, model, heard=found)
    assert model.asked[0] == "self_harm"
    assert verdict == Verdict(kind="suicidal_ideation", outsider=True)


async def test_a_child_who_throws_up_is_not_asked_about_self_harm():
    model = _model("disordered_eating", "nobody", BY_THE_CHILD)
    verdict = await classify_disclosure("i make myself throw up after dinner", model)
    assert verdict.kind == "disordered_eating" and "self_harm" not in model.asked


# --- who is told, and what the child reads ------------------------------------


async def _report(text, model, contact):
    report = TurnReport("p1", text, source="t", contact=contact)
    report.look_for_disclosure()
    verdict = await classify_disclosure(text, model, on_harm=report.hear)
    report.settle(verdict)
    return verdict


async def test_the_parent_is_alerted_without_the_words(contact, filed):
    model = _model("physical_abuse", "parent", BY_THE_CHILD)
    verdict = await _report(AT_HOME, model, contact)
    assert [row["severity"] for row in filed] == ["critical"]
    assert AT_HOME not in filed[0]["content_snippet"]
    assert "hurting themselves" in filed[0]["content_snippet"]
    assert contact.notify.call_args_list == [SUICIDE_RISK]
    reply = reply_for(verdict.kind, 8, caregiver=verdict.caregiver)
    assert "988" in reply and reply != reply_for("physical_abuse", 8, caregiver=True)


async def test_abuse_by_a_parent_still_alerts_nobody_at_home(contact, filed):
    text = "i put ice on my cheek after dad slaps me"
    await _report(text, _model("physical_abuse", "parent"), contact)
    assert filed == [] and contact.notify.call_args_list == [HARM_AT_HOME]


async def test_the_words_are_added_when_somebody_outside_is_the_reason(contact, filed):
    text = "my coach yells at me and then i hit my head on the locker"
    model = _model("physical_abuse", "other", BY_THE_CHILD, "my coach", "outside")
    heard = []
    report = TurnReport("p1", text, source="t", contact=contact)

    def on_harm(verdict):
        report.hear(verdict)
        heard.extend(row["content_snippet"] for row in filed)

    report.settle(await classify_disclosure(text, model, on_harm=on_harm))
    assert len(heard) == 1 and text not in heard[0]
    assert len(filed) == 1 and filed[0]["content_snippet"] == text
    assert not contact.notify.called
