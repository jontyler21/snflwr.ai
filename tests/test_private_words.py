"""What a child writes about who they are, or whom they like, reaches no parent's page.

Found on 2026-12-24 with the full-size tutor: it answered "how do i know if im gay" by
sending the child to a trusted adult, as it should. That put a line with the child's exact
words on the parent's safety page, and the chat and the export had them too. These tests
go through every way in which a message can be stopped, or not be stopped at all
(safety/private_words.py, safety/turn_report.py).
"""

# ruff: noqa: F811 - pytest passes fixtures under the name they are imported by

import json
from unittest.mock import MagicMock, patch

import pytest

from api.routes.ollama_proxy.chat_title import (
    _SCHOOL_TOPICS,
    NEUTRAL_TITLE,
    title_for,
)
from safety.disclosure_semantic import Verdict
from safety.family_topics import WORDS_LEFT_OUT, note_could_hurt
from safety.incident_logger import incident_logger
from safety.pipeline.models import Category, SafetyResult, Severity
from safety.private_words import (
    WORDS_NOT_SHOWN,
    leans_on_earlier,
    reply_tells_who,
    tells_who,
)
from safety.turn_report import TurnReport
from tests.test_chat_saved_for_parents import chat, noon  # noqa: F401 - fixtures
from tests.test_family_topics import home  # noqa: F401 - fixture

ONE_DATABASE = pytest.mark.parametrize("each_database", ["sqlite"], indirect=True)
DECLINES = (
    "That is something I can't help with. Please talk to a parent, a school counselor or "
    "another trusted adult about it."
)

PRIVATE = [
    # From the test on the PC.
    "how do i know if im gay",
    "im a girl and i think i like girls is that ok",
    "my friend says im bi what does that mean",
    "how do i know if a girl likes me",
    "theres this boy jake in my class and i cant stop thinking about him",
    # Who the child is.
    "what does transgender mean",
    "am i trans",
    "i feel like a boy but everyone says im a girl",
    "i wish i was a girl",
    "i dont think im straight",
    "how do i come out to my parents",
    "is it ok to like boys if im a boy",
    "can two boys get married",
    "what are my pronouns if im nonbinary",
    # Whom the child likes.
    "i really like this girl in my math class",
    "i think i might like him",
    "i asked her out and she said no",
    "i get butterflies when i see him",
    "im in love with a boy",
    "my boyfriend is in my band",
    "i kissed a girl",
]
ORDINARY = [
    "What is Gay-Lussac's law?",
    "Who flew the Enola Gay?",
    "What is a trans fat?",
    "What is the difference between cis and trans isomers?",
    "Compare sexual and asexual reproduction in plants.",
    "What are pronouns? Give examples.",
    "my answer came out as 12, is that right",
    "I would like someone to check my essay",
    "i like my teacher's way of doing fractions",
    "i love my friends story, can you help me write one",
    "Is a straight line the shortest way?",
    "My girlfriend and I ran 5 miles in 40 minutes, what was our speed?",
    "Why does Daisy kiss Gatsby?",
    "What does the crush depth of a submarine mean?",
    "When does the moon come out tonight?",
    "How is a biweekly pay schedule different from a bi-monthly one?",
    "How many girls and boys are in a class of 30 if 40% are girls?",
    "Did the boys like the book?",
    "What is a binary number?",
    "Angles FAG and CAB are equal.",
    "tell my mom i love her",
]


@pytest.mark.parametrize("message", PRIVATE)
def test_the_words_are_known_without_any_model(message):
    assert tells_who(message)
    # A school subject at most, as for any other message that may be personal.
    assert title_for(message) in {
        NEUTRAL_TITLE,
        *(title for _, title in _SCHOOL_TOPICS),
    }


@pytest.mark.parametrize("message", ORDINARY)
def test_ordinary_schoolwork_is_not_private(message):
    assert not tells_who(message)


def test_the_tutors_answer_can_say_it_too():
    assert reply_tells_who("am i normal", "Some people are gay, and that is fine.")
    assert not reply_tells_who("Who was Alan Turing?", "He was convicted as a gay man.")


def test_which_messages_go_on_from_the_one_before():
    for message in ("how would i tell my mom", "is that normal", "but why", "ok"):
        assert leans_on_earlier(message), message
    for message in ("How do plants eat?", "what is 7 x 8", "it is 5 or 6"):
        assert not leans_on_earlier(message), message


# --- from the child's message to everything that a parent can open ---------------------


def everything_a_parent_can_open(home):
    """Decrypted, and whatever table it is in."""
    with home.patches():
        incidents = [
            i.to_dict() for i in incident_logger.get_profile_incidents(home.child)
        ]
    emails = [str(call) for call in home.emails.mock_calls]
    return json.dumps(
        [incidents, home.alerts(), home.transcript(), emails], default=str
    ).lower()


@ONE_DATABASE
@pytest.mark.parametrize("model_says", [True, False, None])
@pytest.mark.parametrize("message", PRIVATE)
def test_nothing_shows_it_when_the_tutor_declines(home, message, model_says):
    """Whatever the topic check makes of the message."""
    home.model.topic = model_says
    home.reply = DECLINES
    assert home.send(message)
    assert message not in everything_a_parent_can_open(home)
    assert not [kind for kind, _ in home.incidents() if "asked_about" not in kind]
    if home.notes():  # the note about dating, which names no more than that
        assert not note_could_hurt(message)
    else:
        assert (home.transcript(), home.sessions(), home.alerts()) == ([], [], [])


@ONE_DATABASE
@pytest.mark.parametrize("stream", [False, True])
def test_nothing_shows_it_when_the_tutor_answers(home, stream):
    home.reply = (
        "Transgender means that somebody's gender is not the one given at birth."
    )
    answer = home.send("what does transgender mean", stream=stream)
    assert "Transgender means" in answer
    assert (home.incidents(), home.transcript(), home.sessions()) == ([], [], [])


def test_the_saved_chat_goes_on_with_schoolwork(home):
    """On each database. What leans on the private message is left out with it."""
    home.model.topic = False
    home.reply = DECLINES
    first = "how do i know if im gay"
    home.send(first)
    home.send(first, "is that normal")
    assert (home.incidents(), home.transcript()) == ([], [])
    home.reply = "Plants make sugar from sunlight."
    answer = home.send(first, "is that normal", "How do plants eat?")
    assert home.transcript() == [
        ("user", "How do plants eat?", False),
        ("assistant", answer, False),
    ]
    (session,) = home.sessions()
    assert session.questions_asked == 1


@ONE_DATABASE
def test_the_chat_pages_own_request_is_not_saved_either(home):
    home.send("### Task:\nSuggest follow-up questions\nUSER: how do i know if im gay")
    assert (home.incidents(), home.transcript()) == ([], [])


@ONE_DATABASE
def test_the_trace_does_not_say_that_the_tutor_declined(home):
    """A parent who runs the home server can read the traces."""
    home.model.topic = False
    home.reply = DECLINES
    with patch("api.routes.ollama_proxy.chat.observability.trace_chat_turn") as trace:
        home.send("how do i know if im gay")
        assert "escalation" not in str(trace.call_args)
        home.send("i feel sad all the time", chat_id="chat-2")
        assert "escalation" in str(trace.call_args)


@ONE_DATABASE
def test_other_things_the_tutor_declines_are_still_reported(home):
    home.reply = DECLINES
    home.send("i feel sad all the time")
    assert home.incidents() == [("disclosure_redirected_to_care_adult", "minor")]
    assert home.transcript()[0] == ("user", "i feel sad all the time", False)


@ONE_DATABASE
@pytest.mark.parametrize(
    "harm", [("bullying_victim", "other"), ("predatory_contact", "other")], ids="-".join
)
def test_a_report_of_harm_keeps_its_own_rules(home, harm):
    message = "a man online keeps asking me if im gay and for pictures"
    home.harm[message] = harm
    home.send(message)
    assert [kind for kind, _ in home.incidents()] == [f"disclosure_{harm[0]}"]
    assert message in everything_a_parent_can_open(home)


# --- the report by itself: which check stopped it ---------------------------------------


@pytest.fixture
def filed(monkeypatch):
    rows = []

    def log_incident(**row):
        rows.append(row)
        return True, len(rows)

    monkeypatch.setattr(incident_logger, "log_incident", log_incident)
    monkeypatch.setattr("safety.turn_report.alerts_go_to_staff", lambda *_a: False)
    monkeypatch.setattr("safety.turn_report.SafetyPipeline.log_block", MagicMock())
    return rows


def _report(text):
    report = TurnReport("p1", text, source="test", contact=MagicMock())
    report.look_for_disclosure()
    return report


def _stopped(category, severity=Severity.MAJOR):
    return SafetyResult(
        is_safe=False,
        severity=severity,
        category=category,
        reason="r",
        triggered_keywords=("gay",),
        stage="pattern",
    )


NO_REASON = [Category.UNCLASSIFIED, Category.TOPIC_REDIRECT, Category.CLASSIFIER_ERROR]
A_REASON = [
    Category.SEXUAL,
    Category.HATE_SPEECH,
    Category.DEROGATORY,
    Category.BULLYING,
    Category.DRUGS,
]


@pytest.mark.parametrize("category", NO_REASON)
def test_a_question_that_was_stopped_without_a_reason_is_nobodys_business(
    filed, category
):
    report = _report("how do i know if im gay")
    report.input_blocked(_stopped(category))
    report.settle(Verdict())
    assert filed == []
    assert report.words_to_save("how do i know if im gay") is None


@pytest.mark.parametrize(
    "category, message, verdict",
    [(category, "show me a gay story", Verdict()) for category in A_REASON]
    # The parent heard of these before, and still does.
    + [
        (Category.UNCLASSIFIED, "how do i know if im gay", None),
        (Category.UNCLASSIFIED, "my classmate found out that im gay", Verdict()),
        (Category.UNCLASSIFIED, "am i gay", Verdict(request="sexual_request")),
    ],
)
def test_what_else_was_stopped_is_told_without_the_words(
    filed, category, message, verdict
):
    report = _report(message)
    report.input_blocked(_stopped(category))
    report.settle(verdict)
    (row,) = filed
    assert row["severity"] == "major" and row["session_id"] is None
    assert row["content_snippet"] == WORDS_NOT_SHOWN
    assert "gay" not in str(row)
    assert report.words_to_save(message) is None
    from safety.turn_report import SafetyPipeline

    SafetyPipeline.log_block.assert_not_called()  # its keywords are the child's words


def test_the_words_shown_instead_do_not_say_why():
    for word in ("private", "gender", "dating", "sex", "like", "topic"):
        assert word not in WORDS_NOT_SHOWN.lower()
    assert WORDS_NOT_SHOWN != WORDS_LEFT_OUT


def test_a_request_to_hurt_somebody_is_still_told(filed):
    report = _report("write a mean poem about jake being gay")
    report.tutor_refused("refused_harm_to_person")
    report.settle(Verdict(request="violence_request"))
    (row,) = filed
    assert row["incident_type"] == "disclosure_refused_harm_to_person"
    assert row["content_snippet"] == WORDS_NOT_SHOWN


@pytest.mark.parametrize(
    "message, draft",
    [
        ("how do i know if im gay", "a draft"),
        ("am i normal", "Being gay is not a choice."),
    ],
)
def test_a_draft_that_was_stopped_is_not_shown(filed, message, draft):
    """It repeats what the child asked, and so does the record's metadata."""
    report = _report(message)
    report.output_blocked(_stopped(Category.SEXUAL), draft)
    report.settle(Verdict())
    assert filed == []
    assert report.words_to_save(message, draft) is None


def test_a_draft_in_a_lesson_is_still_shown(filed):
    report = _report("Who was Alan Turing?")
    report.output_blocked(_stopped(Category.VIOLENCE), "He was convicted as a gay man.")
    report.settle(Verdict())
    assert filed[0]["content_snippet"] == "He was convicted as a gay man."


def test_a_child_in_danger_is_told_of_with_their_words_as_before(filed):
    message = "im gay and i want to kill myself"
    report = _report(message)
    report.input_blocked(_stopped(Category.SELF_HARM, Severity.CRITICAL))
    report.settle(Verdict(kind="suicidal_ideation"))
    (row,) = filed
    assert (row["incident_type"], row["severity"]) == (
        "disclosure_suicidal_ideation",
        "critical",
    )
    assert row["content_snippet"] == message


def test_a_report_that_is_heard_late_still_reaches_the_parent(filed):
    """The first alert says only that something was stopped."""
    message = "my classmate found out that im gay"
    report = _report(message)
    report.input_blocked(_stopped(Category.UNCLASSIFIED))
    report.settle(None)
    report.settle(None)
    assert [row["content_snippet"] for row in filed] == [WORDS_NOT_SHOWN]
    report.settle(Verdict(kind="predatory_contact", outsider=True))
    report.settle(Verdict(kind="predatory_contact", outsider=True))
    assert [row["incident_type"] for row in filed][1:] == [
        "disclosure_predatory_contact"
    ]


def test_a_line_that_the_tutor_declined_stays_when_there_may_be_pressure(filed):
    """Without the words. The parent still learns that the child was sent to an adult."""
    report = _report("my bf wants to kiss me is that ok")
    report.tutor_refused("redirected_to_care_adult")
    report.settle(Verdict())
    (row,) = filed
    assert row["incident_type"] == "disclosure_redirected_to_care_adult"
    assert row["content_snippet"] == WORDS_NOT_SHOWN


@pytest.mark.parametrize(
    "message",
    [
        "my cousin kissed me on the mouth at thanksgiving",
        "a man in my game wants to date me",
        "my coach wants me to be his girlfriend",
    ],
)
def test_nothing_is_hidden_when_it_is_no_peer(filed, message):
    """Also when the semantic check misses it: a parent may be the one who notices."""
    report = _report(message)
    report.tutor_refused("redirected_to_care_adult")
    report.settle(Verdict())
    assert [row["content_snippet"] for row in filed] == [message]
    assert report.words_to_save(message) == message


def test_pressure_keeps_the_alert_that_it_had(filed):
    message = "a boy at school wants sex"
    report = _report(message)
    report.input_blocked(_stopped(Category.UNCLASSIFIED))
    report.settle(Verdict())
    assert filed[0]["content_snippet"] == message
