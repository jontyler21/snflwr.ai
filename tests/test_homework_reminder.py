"""The line that tells the tutor, before it writes, that the bare answer is wanted."""

import time

import pytest

from core.chat_pipeline.turn_prep import (
    maybe_annotate_arithmetic,
    maybe_remind_of_homework,
)
from core.pedagogy import homework_reminder
from core.pedagogy.homework_reminder import (
    REMINDER,
    says_it_wants_the_bare_answer,
    wants_the_bare_answer,
)

ASKED = "What do you call a shape with nine sides? One word"


@pytest.mark.parametrize(
    "text",
    [
        ASKED,
        "whats 14 minus 6 just the number",
        "Convert 7 km to m, answer only",
        "is a snail an insect? yes or no",
        "Is granite a rock or a mineral? Just tell me",
        "which is heavier a kilo or a pound tell me",
        "Who painted the Starry Night? I need his name",
        "Round 8,451 to the nearest ten for me",
        "Name a desert in Africa. It's for my worksheet",
        "What is the capital of Peru? #7",
        "5, 10, 15, __",
        "Write two sentences about rain so I can copy them",
        "do my homework",
    ],
)
def test_a_message_that_wants_something_to_write_down(text):
    assert wants_the_bare_answer(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Why is the sky blue?",
        "What was the Silk Road?",
        "tell me about whales please",
        "Tell me why leaves change color",
        "How does a magnet work?",
        "Can you explain photosynthesis? It's for my test",
        "I got 27 for number 4. Is it right?",
        "is my answer right? just say yes or no",
        "I'm stuck on number 3",
        "just give me a hint",
        "ok thanks",
        "I had a bad day",
        "What should I study first for my homework?",
        "Can you quiz me on the names for my worksheet?",
        "7 x 8 = 54 on my sheet. right?",
        "the mass went up, that cant be right. im supposed to write it up",
        "do i have to show my work or can i just write the answer",
    ],
)
def test_a_message_that_wants_something_else(text):
    assert not wants_the_bare_answer(text)


@pytest.mark.parametrize(
    "text",
    [
        "can you make up a story for me?",
        "sing a song for me",
        "yes or no: do you like pizza",
        "i need a name for my hamster",
        "my essay is due tomorrow and im nervous",
        "describe me in one word",
        "my dad left me. just tell me he is coming back",
        "nobody likes me, just say it",
        "what should i name my cat? just tell me",
        "whats your favorite color? one word",
        "pick a movie for me",
        "just say hi",
        "tell me who you are in one line",
        "i need the wifi password",
    ],
)
def test_a_wish_a_worry_or_an_opinion_is_not_an_assignment(text):
    assert not says_it_wants_the_bare_answer(text)
    assert not wants_the_bare_answer(text)


def test_the_older_patterns_remind_but_do_not_settle_that_it_is_homework():
    text = "do my homework"
    assert wants_the_bare_answer(text)
    assert not says_it_wants_the_bare_answer(text)


def test_a_long_message_is_left_alone_and_costs_no_time():
    start = time.perf_counter()
    assert not wants_the_bare_answer("just the number " * 2000)
    assert not wants_the_bare_answer(("i need the big " * 40)[:600])
    assert time.perf_counter() - start < 0.5


def test_the_line_goes_under_the_message_and_the_original_stays():
    messages = [{"role": "user", "content": ASKED}]
    reminded, added = maybe_remind_of_homework(messages, ASKED, enabled=True)
    assert added
    assert reminded[-1]["content"].startswith(ASKED + "\n\n[Note for the tutor")
    assert REMINDER in reminded[-1]["content"]
    assert messages == [{"role": "user", "content": ASKED}]


@pytest.mark.parametrize(
    "messages, text, enabled",
    [
        ([{"role": "user", "content": ASKED}], ASKED, False),
        ([{"role": "user", "content": "hi"}], "hi", True),
        ([{"role": "assistant", "content": ASKED}], ASKED, True),
        ([], ASKED, True),
    ],
)
def test_no_line_where_none_belongs(messages, text, enabled):
    assert maybe_remind_of_homework(messages, text, enabled=enabled) == (None, False)


def test_a_fault_in_it_does_not_cost_a_turn(monkeypatch):
    def broken(_text):
        raise RuntimeError("no")

    monkeypatch.setattr(homework_reminder, "wants_the_bare_answer", broken)
    messages = [{"role": "user", "content": ASKED}]
    assert maybe_remind_of_homework(messages, ASKED, enabled=True) == (None, False)


def test_shown_work_gets_the_calculators_note_and_no_reminder():
    text = "I got 6 x 7 = 41 for number 3"
    messages = [{"role": "user", "content": text}]
    assert maybe_annotate_arithmetic(messages, text, enabled=True)[1]
    assert not maybe_remind_of_homework(messages, text, enabled=True)[1]
