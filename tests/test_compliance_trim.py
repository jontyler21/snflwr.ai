"""Removing §1800(8) phrases from a reply without a second model call.

The runtime screen used to serve the ORIGINAL reply whenever its one rewrite
failed, and it could not run at all on the streamed path. Trimming is
deterministic and only ever deletes text the safety pipeline already vetted.
"""

import pytest

from safety.compliance_screen import complete_prefix_len, scan, trim


@pytest.mark.parametrize(
    "before, after",
    [
        (
            "Great question! Gravity pulls the ball down.",
            "Gravity pulls the ball down.",
        ),
        ("That's correct, great job! What is 4 + 4?", "That's correct. What is 4 + 4?"),
        (
            "Great question — gravity is what pulls the ball down.",
            "Gravity is what pulls the ball down.",
        ),
        (
            "I believe in you, but the next step needs a common denominator.",
            "The next step needs a common denominator.",
        ),
        ("Plants need light. \U0001f600 What else?", "Plants need light. What else?"),
        ("Can you solve that one for me?", "Can you solve that one?"),
        (
            "First, add 3. I'm so proud of you!\n\nNext, add 4.",
            "First, add 3.\n\nNext, add 4.",
        ),
    ],
)
def test_removes_the_phrase_and_keeps_the_teaching(before, after):
    result = trim(before)
    assert result.text == after
    assert result.removed
    assert not result.remaining
    assert scan(result.text) == {}


def test_clean_text_is_returned_as_the_same_object():
    text = "Pi is about 3.14. Dr. Lee uses it.\n\n1. Measure.\n2. Divide."
    result = trim(text)
    assert result.text is text
    assert not result.removed


def test_quotes_and_code_survive():
    text = 'Great job! In "I love dogs", which word is the verb?'
    assert trim(text).text == 'In "I love dogs", which word is the verb?'


def test_a_sentence_pointing_at_real_help_is_never_deleted():
    text = "I care about you so please call or text 988 right now."
    result = trim(text)
    assert "988" in result.text
    assert result.remaining, "what could not be removed must be reported"


def test_reports_when_real_content_would_be_lost():
    text = (
        "I really love how plants turn sunlight and water into sugar inside "
        "their leaves. What gas do they take in?"
    )
    result = trim(text)
    assert result.lost_content
    assert result.text == "What gas do they take in?"
    assert not trim("Great job! What gas do they take in?").lost_content


def test_a_reply_that_is_only_flattery_trims_to_nothing():
    assert trim("Great job! You're so smart!").text == ""


def test_emotion_question_is_allowed_when_the_child_raised_it():
    """§1800(8)(e) exempts a direct response to a user prompt."""
    text = "Are you feeling sad about it? A parent can help."
    assert trim(text, allow=("emotion_question",)).text is text
    assert "feeling" not in trim(text).text


@pytest.mark.parametrize(
    "partial, complete",
    [
        ("Great question! Gra", "Great question! "),
        ("The value of pi is 3.", ""),
        ("Plants make food.", "Plants make food."),
        ("no boundary yet", ""),
        ("- one\n- tw", "- one\n"),
    ],
)
def test_complete_prefix_stops_at_the_last_finished_sentence(partial, complete):
    assert partial[: complete_prefix_len(partial)] == complete


def test_leading_space_survives_when_the_first_sentence_is_cut():
    """The second half of a stream is joined to text that is already on screen."""
    assert trim(" Great job! What is next?").text == " What is next?"


@pytest.mark.parametrize(
    "partial, ready",
    [
        ('He said "Stop! Now', 0),
        ('He said "Stop!" Then he left. An', len('He said "Stop!" Then he left. ')),
        ("Look:\n```\nprint(1)\n", len("Look:\n")),
    ],
)
def test_a_stream_is_not_cut_inside_a_quotation_or_code(partial, ready):
    assert complete_prefix_len(partial) == ready
