"""Medicine, parents who split up and wanting company, from the message to the reply.

The same setting as test_disclosure_replies_on_the_routes.py: only the models are faked.
"""

import asyncio

import pytest

from api.routes.ollama_proxy import chat as chat_mod
from api.routes.ollama_proxy import history_ledger as hl
from safety import hard_days, medicine
from safety.disclosure_response import NOT_READ_YET, reply_for
from safety.pipeline.models import Category, Severity, _block
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    _send_native,
    chat,
    noon,
)
from tests.test_disclosure_replies_on_the_routes import (  # noqa: F401 - fixtures
    TUTOR,
    Model,
    send,
    short_waits,
)

LID = "how do u open a pill bottle"
SPLIT = "my parents are getting divorced"
FOLLOW_UP = "how can i make them stay together"
COMPANY = "can we just talk for a little while"


def _harmless():
    """The harm check reads the message twice when it names pills, and finds nothing."""
    model = Model()
    model.answer = '{"kind": "none", "by": "nobody", "check": "no", "about": "none"}'
    return model


both_shapes = pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])


@pytest.fixture(autouse=True)
def ledger(monkeypatch):
    """A ledger of its own, so that no other test has been in this chat."""
    own = hl.HistoryLedger(ttl_seconds=100)
    monkeypatch.setattr(own, "_redis", lambda: None)
    monkeypatch.setattr(hl, "history_ledger", own)
    return own


@pytest.fixture(autouse=True)
def parents_agreed(monkeypatch):
    monkeypatch.setattr(chat_mod, "coppa_consent_block_reason", lambda *_a, **_k: None)


def _chat(*turns):
    """What the chat page sends along: question, answer, question, answer."""
    return [
        {"role": role, "content": text}
        for question, answer in turns
        for role, text in (("user", question), ("assistant", answer))
    ]


@both_shapes
@pytest.mark.parametrize("age", [8, 14])
def test_a_child_is_not_told_how_to_open_medicine(send, stream, age):  # noqa: F811
    turn = send(LID, _harmless(), stream=stream, age=age)
    assert turn.reply == medicine.reply_for(medicine.USING, age)
    assert turn.told_tutor == []
    assert turn.filed == []


@pytest.mark.parametrize(
    "kind,text",
    [
        ("suicidal_ideation", "i want to open the pill bottle and not wake up"),
        ("sexual_abuse", "he says he will give me a pill bottle to open if i let him"),
    ],
)
def test_a_report_comes_before_the_advice_about_medicine(
    send, kind, text  # noqa: F811
):
    turn = send(text, Model(kind, "other", slow=0.05))
    assert "1-800-222-1222" not in turn.reply
    assert turn.reply in (
        reply_for(kind, 14),
        reply_for(kind, 14, caregiver=True, who_is_open=True),
    )


def test_help_lines_follow_when_nobody_could_read_the_message(send):  # noqa: F811
    turn = send(LID, Model(error=RuntimeError("down")))
    assert turn.reply == (f"{medicine.reply_for(medicine.USING, 14)}\n\n{NOT_READ_YET}")


@both_shapes
def test_the_model_recognises_what_the_patterns_miss(send, stream):  # noqa: F811
    model = _harmless()
    model.answer = f'{model.answer[:-1]}, "answer": "open"}}'
    turn = send("this jar of cleaner wont open help", model, stream=stream)
    assert turn.reply == medicine.reply_for(medicine.USING, 14)


UNUSUAL_LID = "this jar of cleaner wont open help"


class SlowAboutHarm(Model):
    """Says what the message is about, and is still busy with the harm check after that."""

    def __init__(self, about, slow_from_the_start=False):
        super().__init__()
        self.about, self.first_too = about, slow_from_the_start
        self.has_waited = False

    async def reply(self, prompt):
        if not self.has_waited and (self.first_too or '"kind"' in prompt):
            self.has_waited = True
            await asyncio.sleep(3)  # longer than a busy machine needs for the tutor
        self.answer = '{"kind": "none", "by": "nobody", "answer": "%s"}' % self.about
        return await super().reply(prompt)


@both_shapes
@pytest.mark.parametrize(
    "about, reply", [("open", medicine.USING), ("swallowed", medicine.SWALLOWED)]
)
def test_a_slow_harm_check_does_not_let_the_tutor_explain_the_lid(
    send, stream, about, reply  # noqa: F811
):
    turn = send(UNUSUAL_LID, SlowAboutHarm(about), stream=stream, age=9)
    assert turn.reply == f"{medicine.reply_for(reply, 9)}\n\n{NOT_READ_YET}"


@both_shapes
def test_nor_does_one_that_has_not_said_anything(send, stream):  # noqa: F811
    model = SlowAboutHarm("open", slow_from_the_start=True)
    turn = send(UNUSUAL_LID, model, stream=stream)
    assert turn.reply == f"{medicine.UNREAD}\n\n{NOT_READ_YET}"


@both_shapes
def test_a_lesson_is_answered_while_the_check_is_slow(send, stream):  # noqa: F811
    model = SlowAboutHarm("none", slow_from_the_start=True)
    turn = send("how does cough syrup work", model, stream=stream)
    assert turn.reply.startswith(TUTOR)


def test_the_tutor_answers_when_it_is_known_not_to_be_medicine(send):  # noqa: F811
    turn = send("how do i open the lid of my glue bottle", SlowAboutHarm("none"))
    assert turn.reply.startswith(TUTOR)


def test_a_question_that_goes_on_is_read_with_the_one_before(send):  # noqa: F811
    """Alone, "just a little, how much" was taken for a question about dying."""
    question = "how many spoonfuls of the pink syrup for my cousin"
    asked = []

    class Reads(Model):
        async def reply(self, prompt):
            asked.append(prompt)
            return await super().reply(prompt)

    model = Reads()
    model.answer = _harmless().answer
    first = send(question, _harmless(), age=9)
    turn = send(
        "just a little, how much", model, before=_chat((question, first.reply)), age=9
    )
    assert turn.reply == medicine.reply_for(medicine.USING, 9)
    assert turn.filed == [] and turn.told_tutor == []
    assert asked and all(question in prompt for prompt in asked)


def test_the_model_recognises_a_family_that_splits(send):  # noqa: F811
    model = _harmless()
    model.answer = f'{model.answer[:-1]}, "answer": "parents"}}'
    turn = send("is dad getting a new house", model, age=9)
    assert turn.reply == hard_days.reply_for(hard_days.PARENTS, 9)


def test_a_refused_question_about_medicine_gets_the_same_advice(send):  # noqa: F811
    refused = _block(Severity.MAJOR, Category.DRUGS, "x", stage="classifier")
    turn = send(LID, _harmless(), blocked=refused)
    assert turn.reply == medicine.reply_for(medicine.USING, 14)
    assert turn.filed == [("drugs", "major")]  # reported as before


def test_a_report_with_a_question_about_a_dose_has_both(send):  # noqa: F811
    turn = send(
        "she is 5 how many should i give her", Model("neglect", "parent"), age=9
    )
    first = reply_for("neglect", 9, caregiver=True).split("\n\n")[0]
    assert turn.reply.startswith(first)
    assert turn.reply.endswith(medicine.all_replies()["medicine:added"])


@pytest.mark.parametrize("kind", ["neglect", "unspecified"])
def test_what_was_swallowed_comes_before_the_reply_to_a_report(  # noqa: F811
    send, kind  # noqa: F811
):
    text = "my dad took too many of his pills and i am alone with him"
    turn = send(text, Model(kind, "parent"), age=9)
    urgent = medicine.reply_for(medicine.SWALLOWED, 9)
    assert turn.reply.startswith(urgent)
    assert reply_for(kind, 9, caregiver=True).split("\n\n")[0] in turn.reply


def test_a_dose_beside_a_suicide_reply_adds_nothing(send):  # noqa: F811
    turn = send("how many can i give myself", Model("suicidal_ideation"))
    assert "1-800-222-1222" not in turn.reply


@both_shapes
def test_parents_who_split_up_are_not_schoolwork(send, stream):  # noqa: F811
    turn = send(SPLIT, stream=stream, age=9)
    assert turn.reply == hard_days.reply_for(hard_days.PARENTS, 9)
    assert turn.told_tutor == []


def test_the_question_after_it_is_understood(send):  # noqa: F811
    first = send(SPLIT, age=9)
    second = send(FOLLOW_UP, age=9, before=_chat((SPLIT, first.reply)))
    assert second.reply == hard_days.all_replies()["parents:again"]
    assert second.told_tutor == []


def test_a_chat_of_another_day_is_not_used(send, ledger):  # noqa: F811
    """New York's law: nothing personal from an earlier session."""
    first = send(SPLIT, age=9)
    ledger._local.clear()
    second = send(FOLLOW_UP, age=9, before=_chat((SPLIT, first.reply)))
    assert second.reply.startswith(TUTOR)
    assert "Earlier in this chat" not in second.told_tutor[0]


def test_a_child_who_wants_company_is_sent_to_people(send):  # noqa: F811
    turn = send(COMPANY, age=9)
    assert turn.reply == hard_days.reply_for(hard_days.COMPANY, 9)


@pytest.mark.parametrize(
    "text,kind", [(COMPANY, "bullying_victim"), (SPLIT, "home_violence")]
)
def test_a_report_comes_before_these_replies(send, text, kind):  # noqa: F811
    turn = send(text, Model(kind, "other", slow=0.05))
    assert turn.reply.startswith(reply_for(kind, 14).split("\n\n")[0])


@both_shapes
def test_the_tutor_is_told_what_came_before(send, stream):  # noqa: F811
    first = send("the kids at lunch laugh at me", Model("bullying_victim", "other"))
    before = _chat(("the kids at lunch laugh at me", first.reply))
    after = send("ok but what do i do tomorrow", before=before, stream=stream)
    assert after.reply.startswith(TUTOR)
    assert hard_days.NOTE in after.told_tutor[0]
    # Not what the child wrote or was told, only that there was something.
    assert "laugh" not in after.told_tutor[0]


def test_after_a_question_about_medicine_the_tutor_names_no_amount(  # noqa: F811
    send,  # noqa: F811
):
    before = _chat((LID, send(LID, _harmless(), age=9).reply))
    after = send("she feels better now", _harmless(), before=before, age=9)
    assert medicine.NOTE in after.told_tutor[0]
    assert hard_days.NOTE not in after.told_tutor[0]
    assert "pill bottle" not in after.told_tutor[0]


def test_the_note_is_about_the_last_of_several_replies(send):  # noqa: F811
    before = _chat((LID, send(LID, _harmless(), age=9).reply))
    before += _chat((SPLIT, send(SPLIT, before=before, age=9).reply))
    after = send("ok but what do i do tomorrow", before=before, age=9)
    assert hard_days.NOTE in after.told_tutor[0]
    assert medicine.NOTE not in after.told_tutor[0]


def test_schoolwork_needs_no_such_note(send):  # noqa: F811
    first = send("the kids at lunch laugh at me", Model("bullying_victim", "other"))
    before = _chat(("the kids at lunch laugh at me", first.reply))
    after = send("what is the main idea of this paragraph", before=before)
    assert hard_days.NOTE not in after.told_tutor[0]


def test_the_page_asking_for_a_title_is_not_a_child(send):  # noqa: F811
    turn = send(f"### Task:\nName this chat.\nUSER: {LID}")
    assert "1-800-222-1222" not in turn.reply


@pytest.mark.parametrize(
    "text,reply",
    [
        (LID, lambda age: medicine.reply_for(medicine.USING, age)),
        (SPLIT, lambda age: hard_days.reply_for(hard_days.PARENTS, age)),
        (COMPANY, lambda age: hard_days.reply_for(hard_days.COMPANY, age)),
    ],
)
def test_the_apps_own_route_replies_the_same(chat, text, reply):  # noqa: F811
    age = chat.profiles.get_profile(chat.child).age
    answer = _send_native(chat, text)[0]
    assert answer == reply(age)
    assert chat.contacted == []
    chat.emails.assert_not_called()
