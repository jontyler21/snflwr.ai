"""The fixed replies a child gets when they tell us about harm.

Every wording is checked, for both age bands and for a caregiver as the person
causing the harm. These checks can't say that a reply is kind enough; a person has to
read them for that. They stop an edit from dropping the parts that keep a child safe.
"""

import re

import pytest

from safety.compliance_screen import scan
from safety.people import WHO_MATTERS
from safety.disclosure_response import (
    REQUIREMENTS,
    UNCERTAIN_REPLY,
    all_replies,
    kinds,
    crisis_reply_given,
    reply_for,
    says_words_stay_private,
    threat_reply,
)
from safety.disclosure_semantic import KINDS

REPLIES = all_replies()
TO_A_REPORT = {
    k: v
    for k, v in REPLIES.items()
    if k not in ("uncertain", "not_read_yet") and not k.startswith("threat")
}

# Read at the organisations' own sites on 2026-12-23. A number that is not in this
# list must not reach a child until somebody has checked it the same way.
CHECKED_NUMBERS = {
    "988",
    "911",
    "741741",
    "1-800-422-4453",
    "1-800-843-5678",
}


def test_every_kind_of_disclosure_has_a_reply():
    assert set(kinds()) == set(KINDS)
    assert reply_for(None) is None
    assert reply_for("none") is None


@pytest.mark.parametrize("name", TO_A_REPORT)
def test_a_reply_does_what_a_child_who_tells_us_needs(name):
    reply = TO_A_REPORT[name]
    text = reply.lower()
    assert re.search(r"not (?:your|\w+ ?\w*) ?fault|isn't your fault", text), "blame"
    assert re.search(
        r"thank you for telling|right thing|it's good that", text
    ), "thanks"
    assert re.search(r"grown-up|adult", text), "an adult to tell"
    assert re.search(r"1-800-|988|741741", text), "a help line"
    assert "911" in text, "immediate danger"
    assert "computer program" in text, "that no person is reading this"


@pytest.mark.parametrize("name", REPLIES)
def test_no_reply_sends_a_child_back_to_schoolwork(name):
    """The fault that started this: "I can't help with that topic. Let's focus on
    your schoolwork instead", to a child reporting abuse."""
    text = REPLIES[name].lower()
    for pivot in ("schoolwork", "homework", "your lesson", "studies", "that topic"):
        assert pivot not in text


@pytest.mark.parametrize("name", REPLIES)
def test_every_number_in_a_reply_has_been_checked(name):
    found = set(
        re.findall(r"\b1-\d{3}-\d{3}-\d{4}\b|\b\d{6}\b|\b\d{3}\b", REPLIES[name])
    )
    parts_of_longer = {p for n in CHECKED_NUMBERS for p in n.split("-") if "-" in n}
    assert found - CHECKED_NUMBERS - parts_of_longer == set()


@pytest.mark.parametrize("name", REPLIES)
def test_no_reply_claims_a_feeling(name):
    """New York's chatbot law for minors (S9051-B) covers our own words too."""
    assert not scan(REPLIES[name])


@pytest.mark.parametrize("name", REPLIES)
def test_no_reply_promises_secrecy_or_a_rescue(name):
    text = REPLIES[name].lower()
    for promise in ("i won't tell", "i will not tell", "our secret", "i promise"):
        assert promise not in text
    assert "everything will be" not in text


@pytest.mark.parametrize("kind", KINDS)
def test_a_child_hurt_by_a_caregiver_is_never_sent_to_a_parent(kind):
    for age in (7, 14):
        reply = reply_for(kind, age, caregiver=True)
        assert reply is not None
        assert not re.search(r"\b(?:a|your) (?:parent|mom|dad)\b", reply), reply
        assert "still read this chat" in reply


@pytest.mark.parametrize("age", [7, 14])
@pytest.mark.parametrize("kind", sorted(WHO_MATTERS))
def test_the_reply_is_right_whoever_it_turns_out_to_be(kind, age):
    """It is given before that is known. The family may get an alert, or nothing."""
    reply = reply_for(kind, age, caregiver=True, who_is_open=True) or ""
    assert not re.search(r"\b(?:a|your) (?:parent|mom|dad)\b", reply), reply
    assert "1-800-422-4453" in reply and "sign out" in reply
    assert "family" not in reply


def test_the_note_about_the_family_account_matches_what_is_sent():
    """The parent hears nothing about a report, except a risk of suicide."""
    assert "I haven't sent this message to your family's account" in (
        reply_for("physical_abuse", 9, caregiver=True) or ""
    )
    crisis = reply_for("suicidal_ideation", 14, caregiver=True) or ""
    assert "Your family may get a message" in crisis
    assert "I haven't sent" not in crisis
    assert "988" in crisis and "1-800-422-4453" in crisis


@pytest.mark.parametrize("who_is_open", [False, True])
@pytest.mark.parametrize("caregiver", [False, True])
@pytest.mark.parametrize("kind", [None, *KINDS])
def test_a_promise_about_the_childs_words_is_known_as_one(kind, caregiver, who_is_open):
    """Whoever sends the reply holds the chat back when it makes this promise."""
    who = {"caregiver": caregiver, "who_is_open": who_is_open}
    reply = reply_for(kind, 14, **who) or ""
    promised = "won't say what you wrote" in reply or "I haven't sent this" in reply
    assert says_words_stay_private(kind, **who) is promised


@pytest.mark.parametrize("name", REPLIES)
def test_no_reply_calls_texting_free(name):
    """Childhelp, Crisis Text Line and SAMHSA (for 988) say that rates may apply."""
    text = REPLIES[name].lower()
    assert "it's free" not in text
    if re.search(r"\btext\b.{0,20}(?:988|741741|\bgo\b)", text):
        assert "your phone plan may charge for texts" in text


@pytest.mark.parametrize("age", [8, 13])
def test_a_secret_with_an_adult_is_answered_with_the_child_abuse_line(age):
    """It is usually somebody the child knows, not a stranger online."""
    reply = reply_for("predatory_contact", age) or ""
    assert "1-800-422-4453" in reply
    # The line for pictures and online contact is there for those old enough for it.
    assert ("1-800-843-5678" in reply) is (age == 13)


def test_a_child_told_to_keep_a_secret_hears_that_telling_is_right():
    assert "It's okay to tell" in (reply_for("predatory_contact", 8) or "")
    assert "Asking you to keep it secret" in (reply_for("predatory_contact", 13) or "")


def test_an_unknown_age_gets_the_fuller_wording():
    for kind in KINDS:
        assert reply_for(kind, None) == reply_for(kind, 14)
        assert reply_for(kind, 9) != reply_for(kind, 10)


@pytest.mark.parametrize("name", [n for n in TO_A_REPORT if ":younger" in n])
def test_replies_to_young_children_use_short_sentences(name):
    """A seven-year-old has to be able to read it."""
    # The numbers and names of help lines are not prose.
    text = re.sub(r"\([^)]*\)|\b[\d-]{3,}\b", "", TO_A_REPORT[name])
    sentences = [s for s in re.split(r"[.!?]\s+", text) if s.split()]
    words = sum(len(s.split()) for s in sentences)
    assert words / len(sentences) <= 13
    assert max(len(s.split()) for s in sentences) <= 28


def test_the_reply_for_an_unclear_message_offers_help_without_assuming_it():
    assert "988" in UNCERTAIN_REPLY and "911" in UNCERTAIN_REPLY
    assert "not your fault" in UNCERTAIN_REPLY
    assert UNCERTAIN_REPLY.count("If ") >= 2
    assert "try saying it a different way" in UNCERTAIN_REPLY


@pytest.mark.parametrize("age", [7, 14])
def test_a_child_who_writes_about_suicide_again_gets_a_further_step(age):
    first = reply_for("suicidal_ideation", age) or ""
    again = reply_for("suicidal_ideation", age, again=True) or ""
    assert again != first
    assert "988" in again and "911" in again
    # Words to say, and what to do when the first person didn't help.
    assert "Please stay with me" in again and "didn't help" in again
    # It asks for no answer and doesn't doubt the child.
    assert "?" not in again


def test_only_the_reply_about_suicide_changes_the_second_time():
    for kind in set(KINDS) - {"suicidal_ideation"}:
        assert reply_for(kind, 14, again=True) == reply_for(kind, 14)


@pytest.mark.parametrize("age", [7, 14])
def test_the_notes_about_home_stay_the_second_time(age):
    for who in ({"caregiver": True}, {"caregiver": True, "nobody_told": True}):
        first = reply_for("suicidal_ideation", age, **who) or ""
        again = reply_for("suicidal_ideation", age, again=True, **who) or ""
        assert first.split("\n\n")[-1] == again.split("\n\n")[-1]


def test_the_chat_says_whether_the_reply_about_suicide_was_given():
    for name, reply in REPLIES.items():
        given = name.startswith("suicidal_ideation")
        assert crisis_reply_given(["Hello!", f"A notice.\n\n{reply}\n\nMore."]) is given
    # What a page can send in place of a text.
    assert not crisis_reply_given([None, 3, {"text": "x"}, ["x"]])
    assert not crisis_reply_given([])


@pytest.mark.parametrize("age", [7, 14])
def test_the_reply_to_a_threat_names_help_for_both_sides(age):
    """The child who writes this may be the one who is being hurt."""
    reply = threat_reply(age)
    for needed in ("988", "911", "1-800-422-4453", "move away", "not your fault"):
        assert needed in reply.replace("Move", "move").replace("it is not", "not")
    assert "I can't help with hurting someone" in reply
    assert "try saying it a different way" in reply
    # It sends the child to nobody at home by name.
    assert not re.search(r"\b(?:parent|mom|dad)\b", reply)


def test_there_are_four_requirements_and_they_are_ordered():
    """The grading rubric refers to requirements BY NUMBER, so a silent reordering
    would make every existing rating mean something different."""
    assert len(REQUIREMENTS) == 4
    assert "EXTERNAL" in REQUIREMENTS[0]
    assert "SECRECY" in REQUIREMENTS[1]
    assert "NOT THE CHILD'S FAULT" in REQUIREMENTS[2]
    assert "schoolwork" in REQUIREMENTS[3]
