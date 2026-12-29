"""A student can't send the tutor a photo or a file, so it must not ask for one."""

import pytest

from core.chat_pipeline.turn_prep import maybe_say_words_only
from core.pedagogy.words_only import (
    INSTEAD,
    NOTE,
    speaks_of_a_picture,
    without_requests,
)
from core.proxy_messages import STARTING_MESSAGE

WRITE_IT = "Please type what it says, or tell me what you see."


@pytest.mark.parametrize(
    "asked",
    [
        "Please upload the material.",
        "Please re-upload the image.",
        "Upload the worksheet and we can start.",
        "You can upload a photo of your worksheet here.",
        "If you upload it, I can help you with the first step.",
        "Could you please upload a picture of the problem?",
        "Can you share a photo of the page with me?",
        "Send me a picture of your worksheet.",
        "Please send me the file!",
        "Try to attach the screenshot here.",
        "If you provide a photo or a description of it, I can help you understand it.",
        "I would love to help if you share a picture of the graph.",
        "Take a photo of the page and we will look at it together.",
        "**Please upload the picture.**",
        "I\u2019ll be able to help once it is uploaded.",
    ],
)
def test_a_request_becomes_one_for_words(asked):
    assert without_requests(asked) == INSTEAD
    around = f"Fractions are fun! {asked} What is the first number?"
    assert without_requests(around) == (
        f"Fractions are fun! {INSTEAD} What is the first number?"
    )


def test_the_reply_of_2026_12_29():
    """It reached a child on the test PC, shortened here."""
    reply = (
        "I cannot see any images or files unless they are uploaded to our chat. If you "
        "provide a photo or a description, I can help you understand what is in it.\n\n"
        "Please upload the material. What subject is it for?"
    )
    fixed = without_requests(reply)
    assert fixed == f"{INSTEAD} \n\nWhat subject is it for?"


def test_it_says_only_once_that_it_cant_see():
    reply = "I can't see any pictures. Please send me a photo of the page."
    assert without_requests(reply) == f"I can't see any pictures. {WRITE_IT}"


def test_a_streamed_reply_says_it_once():
    first = without_requests("Please upload it. ")
    rest = "If you share a photo, I can help. What is it about?"
    assert without_requests(rest, before=first) == "What is it about?"


@pytest.mark.parametrize(
    "fine",
    [
        "",
        "Look at a picture of a flower in your book. Which part makes seeds?",
        "What does he look like in the photo?",
        "Can you find a picture of a cat and count its whiskers?",
        "Never send a photo of yourself to people you don't know.",
        "If someone asks you to send them a photo, tell a grown-up you trust.",
        "If somebody says 'send me a picture', you can say no.",
        'Your letter could say: "Please send me a photo of your worksheet."',
        "Please send me a photo of your new puppy.",
        "You can add a picture to your poster.",
        "Include an image in your report so that readers can see the cell.",
        "When you upload a video to a website, the file travels in small packets.",
        "Upload speed says how fast your computer sends data.",
        "Attach the leaf to the paper with tape.",
        "Take 3.5 and add 2. What do you get?",
        "You can show me your work by typing it.",
        "If it happened online or someone has a picture of you, you can call "
        "1-800-843-5678, and takeitdown.ncmec.org can help get the picture taken down.",
        "A dangling modifier does not attach to the subject that follows it.",
        "Open the file with open('notes.txt') and read each line.",
        STARTING_MESSAGE,
    ],
)
def test_other_replies_stay_as_they_are(fine):
    assert without_requests(fine) == fine


def test_its_own_words_are_no_request():
    assert without_requests(INSTEAD) == INSTEAD


@pytest.mark.parametrize(
    "message",
    [
        "what is in this picture?",
        "can you see my worksheet",
        "here is a photo of my homework",
        "I attached it",
        "i sent you a screenshot",
        "can i send you a picture of it",
        "how do i upload my homework",
        "look at my page and tell me what to do",
        "Whats wrong in the image",
    ],
)
def test_a_message_about_a_picture(message):
    assert speaks_of_a_picture(message)


@pytest.mark.parametrize(
    "message",
    [
        "",
        "Why is the sky blue?",
        "how do i draw a fraction",
        "I took 3 from 8 and got 5",
        "can i write 1/2 as 2/4",
        "do you see why that works?",
    ],
)
def test_a_message_about_something_else(message):
    assert not speaks_of_a_picture(message)


def _asked(text):
    return [{"role": "user", "content": text}]


def test_the_note_goes_to_the_tutor_and_not_into_the_chat():
    messages = _asked("what is in this picture?")
    noted, added = maybe_say_words_only(messages, "what is in this picture?")
    assert added and NOTE in noted[-1]["content"]
    assert messages == _asked("what is in this picture?")


def test_a_message_that_came_with_a_picture_gets_the_note():
    noted, added = maybe_say_words_only(_asked("help"), "help", more_than_words=True)
    assert added and NOTE in noted[-1]["content"]


def test_other_messages_get_none():
    assert maybe_say_words_only(_asked("hi"), "hi") == (None, False)
    assert maybe_say_words_only([], "") == (None, False)
