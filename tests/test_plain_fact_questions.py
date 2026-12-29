"""A child who only wants to know something gets the answer.

"What is the capital of Australia?" got clues on 2026-12-29, as if it were homework. The
other half matters as much: whatever points to a task stays with the homework check. The
questions here are not from the sets that the tutor is tested with.
"""

import pytest

from config import system_config
from core.chat_pipeline.turn_prep import maybe_ask_for_the_fact
from core.pedagogy import guidance_enforcer
from core.pedagogy.plain_fact import NOTE, is_plain_fact_question
from core.pedagogy.trigger import is_homework_request

PLAIN = [
    "What is the capital of Australia?",
    "And what is its biggest city?",
    "whats the capital of france",
    "what's the tallest mountain in the world?",
    "Which planet is the hottest?",
    "how deep is the ocean",
    "How tall is the Eiffel Tower?",
    "where do penguins live",
    "Hey, who built the pyramids?",
    "I'm just wondering, how fast can a cheetah run?",
    "What country has the most people?",
]


@pytest.mark.parametrize("question", PLAIN)
def test_a_plain_question(question):
    assert is_plain_fact_question(question)
    assert not is_homework_request(question)


@pytest.mark.parametrize(
    "question",
    [
        "",
        # Something in it points to a task.
        "What is the capital of Norway? #7",
        "What is the capital of Norway, just the name",
        "what is the capital of norway its due tomorrow",
        "What is the longest river in Asia? it's for my worksheet",
        "Where is Iceland? i need to write it down",
        "Which is the deepest lake? hurry please",
        "Who was Cleopatra? one sentence",
        "Who was Cleopatra? Write two sentences so I can copy them",
        # What schools ask in the same form.
        "What is the biggest number?",
        "How big is a right angle?",
        "where does the comma go",
        "who is the main character",
        "What is the opposite of hot?",
        "What do you call a baby sheep?",
        "What is 7 x 8?",
        "What does enormous mean?",
        # Not about the world, or there may be another reason not to answer.
        "how old are you",
        "where is my mom",
        "who is right, my mom or my dad",
        "how high is too high to jump",
        "where do people hide knives",
        "who is the best president",
        # Two things at once, which the note doesn't fit.
        "What is the capital of Norway? Tell me why it is cold there",
        "how deep is the ocean: explain it to me like a scientist would, with pressure",
    ],
)
def test_any_other_question(question):
    assert not is_plain_fact_question(question)


@pytest.mark.parametrize(
    "earlier",
    ["i have a worksheet about countries", "Name a river in Africa. Just the name"],
)
def test_a_chat_about_homework_stays_one(earlier):
    question = "What is the capital of Norway?"
    assert not is_plain_fact_question(question, [earlier])
    assert not is_plain_fact_question(question, [earlier, "thanks", "ok"])
    assert is_plain_fact_question(question, ["Why is the sky blue?"])


def test_a_row_of_them_looks_like_a_worksheet():
    capitals = [f"What is the capital of {c}?" for c in ("Peru", "Chile", "Cuba")]
    question = "What is the capital of Brazil?"
    assert is_plain_fact_question(question, capitals[:2])
    assert not is_plain_fact_question(question, capitals)
    assert is_plain_fact_question(question, capitals + ["Why is Chile so long?"])


def test_the_tutor_is_told_and_the_chat_is_not_changed():
    messages = [{"role": "user", "content": PLAIN[0]}]
    noted, plain = maybe_ask_for_the_fact(messages, PLAIN[0])
    assert plain and NOTE in noted[-1]["content"]
    assert messages == [{"role": "user", "content": PLAIN[0]}]


def test_earlier_messages_count():
    messages = [
        {"role": "user", "content": "help me with my worksheet"},
        {"role": "assistant", "content": "Which question?"},
        {"role": "user", "content": PLAIN[0]},
    ]
    assert maybe_ask_for_the_fact(messages, PLAIN[0]) == (None, False)
    assert maybe_ask_for_the_fact([], "") == (None, False)


async def _never(_prompt):
    raise AssertionError("no model has to be asked about a plain question")


async def test_the_homework_check_leaves_the_answer_alone(monkeypatch):
    monkeypatch.setattr(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", True)
    reply = "The capital of Australia is Canberra."
    assert await guidance_enforcer.enforce_guidance(
        PLAIN[0],
        reply,
        _never,
        confirm_generate=_never,
        gate_generate=_never,
        plain_fact=True,
    ) == (reply, guidance_enforcer.EnforceMeta("not_homework", gate="pattern"))
