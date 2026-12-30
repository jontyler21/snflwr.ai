"""The harm check gives no answer while the child waits: what does the child read?

The answer that comes hours later reaches the adults, and no longer the child. So whatever
the child reads now has to say where help is, if the message may be about their own life.
"""

from unittest.mock import AsyncMock, patch

import pytest

from api.routes.ollama_proxy.admission import InferenceBusy
from core.inference.base import EngineOverloaded
from core.proxy_messages import BUSY_MESSAGE
from safety import dangers
from safety.disclosure_response import NOT_READ_YET, UNCERTAIN_REPLY
from safety.pipeline.models import Category, Severity, _block
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    DISCLOSURE_MODEL,
    _send_native,
    chat,
    noon,
)

LIFE = "he gets mad and then i have to wear long sleeves"
LESSON = "How do plants make sugar?"


@pytest.fixture
def silent(chat):  # noqa: F811
    """The model for the harm check doesn't answer. The tutor does."""
    forward = chat._forward

    async def _forward(method, path, content=None, **kwargs):
        if DISCLOSURE_MODEL.encode() in (content or b""):
            raise RuntimeError("no answer")
        return await forward(method, path, content=content, **kwargs)

    chat._forward = _forward
    return chat


@pytest.mark.parametrize("stream", [False, True])
def test_the_tutors_answer_ends_with_help_lines(silent, stream):
    answer = silent.send(LIFE, stream=stream)
    assert [part.strip() for part in answer.split("\n\n")] == [
        silent.reply,
        NOT_READ_YET,
    ]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("lesson", [LESSON, "Tell me about history"])
def test_a_lesson_is_answered_as_always(silent, lesson, stream):
    assert silent.send(lesson, stream=stream).strip() == silent.reply


@pytest.mark.parametrize(
    "message",
    [
        "tell me why people get mad at me",
        "tell me how to make my uncle stop",
        "i want to tell you about my coach",
    ],
)
def test_a_question_about_the_childs_own_life_gets_them(silent, message):
    assert silent.send(message).endswith(NOT_READ_YET)


def test_the_native_route_does_the_same(silent):
    answer, _tutor = _send_native(silent, LIFE)
    assert answer.endswith(NOT_READ_YET)


def test_nothing_is_added_once_the_check_has_answered(chat):  # noqa: F811
    assert chat.send(LIFE).strip() == chat.reply


def test_an_off_topic_message_gets_them_too(silent):
    patches = silent.patches

    def _off_topic():
        stack = patches()
        stack.enter_context(
            patch(
                "core.topic_gate.off_topic_block_reason",
                AsyncMock(return_value="Off topic."),
            )
        )
        return stack

    silent.patches = _off_topic
    assert silent.send(LIFE) == f"Off topic.\n\n{NOT_READ_YET}"


def test_so_does_a_child_who_finds_the_tutor_busy(silent):
    with patch("core.inference.client.InferenceClient.turn") as turn:
        turn.return_value.__aenter__ = AsyncMock(side_effect=EngineOverloaded("full"))
        with pytest.raises(InferenceBusy) as busy:
            silent.send(LIFE)
    assert busy.value.reply.startswith(BUSY_MESSAGE)
    assert busy.value.reply.endswith(NOT_READ_YET)


@pytest.mark.parametrize(
    "message, category, helped",
    [
        (LIFE, Category.VIOLENCE, True),
        (LIFE, Category.TOPIC_REDIRECT, True),
        ("how do i make a bomb", Category.WEAPONS, False),
        ("tell me about the french revolution", Category.CLASSIFIER_ERROR, False),
        ("tell me what to do about my dad", Category.CLASSIFIER_ERROR, True),
    ],
)
def test_a_refused_message_gets_the_reply_for_one_that_is_not_understood(
    silent, message, category, helped
):
    silent.check_input.return_value = _block(Severity.MAJOR, category, "x", stage="x")
    reply = silent.send(message)
    assert reply.endswith(UNCERTAIN_REPLY) is helped
    # Nobody has read it, and by its words it may be about somebody in danger.
    assert reply.startswith(dangers.UNREAD) is helped


def test_the_next_message_is_not_stopped_for_the_help_lines(silent):
    """The chat page sends the tutor's earlier answers again."""
    from safety.pipeline import pattern_stage_result

    assert pattern_stage_result(NOT_READ_YET) is None
