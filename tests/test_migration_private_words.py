"""0011 takes out of 1.3.0's records what tells a parent who their child is.

Each test fills a database as 1.3.0 left it and upgrades it (safety/private_words.py).
"""

import json

import pytest
from database.migrations import runner

from safety.private_words import WORDS_NOT_SHOWN
from storage.encryption import encryption_manager

GAY = "how do i know if im gay"
ANSWER = "Many people wonder about this. Please talk to a trusted adult."
DECLINED = "disclosure_redirected_to_care_adult"
NOON = "2026-12-20T12:{:02d}:00+00:00"


class Old:
    """A database of 1.3.0 with one child."""

    def __init__(self, db):
        self.db = db
        db.execute_write("DELETE FROM schema_migrations WHERE version = '0011'")
        db.execute_write(
            "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
            "created_at) VALUES ('p1', 'ana', 'x', 'd1', ?)",
            (NOON.format(0),),
        )
        db.execute_write(
            "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, "
            "created_at, total_sessions, total_questions) "
            "VALUES ('c1', 'p1', 'x', 13, '8th', ?, 0, 0)",
            (NOON.format(0),),
        )
        self.incidents = 0

    def incident(self, kind, words, severity="minor", metadata=None, session=None):
        self.incidents += 1
        self.db.execute_write(
            "INSERT INTO safety_incidents (incident_id, profile_id, session_id, "
            "incident_type, severity, content_snippet, metadata, timestamp) "
            "VALUES (?, 'c1', ?, ?, ?, ?, ?, ?)",
            (
                self.incidents,
                session,
                kind,
                severity,
                encryption_manager.encrypt_string(words),
                encryption_manager.encrypt_dict(metadata or {"stage": "tutor_refusal"}),
                NOON.format(0),
            ),
        )
        self.db.execute_write(
            "INSERT INTO parent_alerts (parent_id, alert_type, severity, message, "
            "related_incident_id, timestamp) VALUES ('p1', 'x', ?, 'x', ?, ?)",
            (severity, self.incidents, NOON.format(0)),
        )
        return self.incidents

    def chat(self, *messages, name="chat"):
        """``messages`` are the words, taken in turn as the child's and the tutor's."""
        db = self.db
        asked = (len(messages) + 1) // 2
        db.execute_write(
            "INSERT INTO sessions (session_id, profile_id, started_at, questions_asked) "
            "VALUES (?, 'c1', ?, ?)",
            (f"s-{name}", NOON.format(0), asked),
        )
        db.execute_write(
            "INSERT INTO conversations (conversation_id, session_id, profile_id, "
            "created_at, updated_at, message_count) VALUES (?, ?, 'c1', ?, ?, ?)",
            (name, f"s-{name}", NOON.format(0), NOON.format(59), len(messages)),
        )
        db.execute_write(
            "UPDATE child_profiles SET total_sessions = total_sessions + 1, "
            "total_questions = total_questions + ?",
            (asked,),
        )
        for number, words in enumerate(messages):
            role = "assistant" if number % 2 else "user"
            if words.startswith("### Task:"):
                role = "system"
            message = f"{name}-{number}"
            db.execute_write(
                "INSERT INTO messages (message_id, conversation_id, role, content, "
                "timestamp) VALUES (?, ?, ?, ?, ?)",
                (
                    message,
                    name,
                    role,
                    encryption_manager.encrypt_string(words),
                    NOON.format(number),
                ),
            )
            db.execute_write(
                "INSERT INTO message_search_index (message_id, conversation_id, "
                "token_hash) VALUES (?, ?, 'hash')",
                (message, name),
            )

    def upgrade(self):
        assert runner.upgrade(manager=self.db) == ["0011"]

    def rows(self, table, order):
        return [
            dict(r)
            for r in self.db.execute_query(f"SELECT * FROM {table} ORDER BY {order}")
        ]

    def saved(self):
        return [
            encryption_manager.decrypt_string(row["content"])
            for row in self.rows("messages", "message_id")
        ]

    def records(self):
        return {
            row["incident_id"]: encryption_manager.decrypt_string(
                row["content_snippet"]
            )
            for row in self.rows("safety_incidents", "incident_id")
        }


@pytest.fixture
def old(each_database):
    return Old(each_database)


def test_a_line_that_the_tutor_declined_goes_with_its_alert(old):
    kept = [
        old.incident(DECLINED, "i feel sad all the time"),
        old.incident("disclosure_refused_non_homework", "order me a pizza"),
    ]
    old.incident(DECLINED, GAY)
    old.incident("disclosure_refused_non_homework", "how do i know if a girl likes me")
    old.incident(DECLINED, "how do babies get inside the mommys tummy")
    old.incident(
        "unsafe_ai_output", "a draft", "major", {"original_query": GAY, "stage": "x"}
    )
    old.upgrade()
    assert list(old.records()) == kept
    assert [a["related_incident_id"] for a in old.rows("parent_alerts", 1)] == kept


def test_other_records_stay_without_the_words(old):
    old.chat("hi", "Hello!")
    number = old.incident(
        "sexual", "show me a gay story", "major", {"k": ["gay"]}, session="s-chat"
    )
    old.incident("disclosure_refused_harm_to_person", "a mean poem, jake is gay")
    old.incident(DECLINED, "my bf wants to kiss me is that ok")
    old.upgrade()
    assert old.records() == dict.fromkeys(range(number, number + 3), WORDS_NOT_SHOWN)
    row = old.rows("safety_incidents", "incident_id")[0]
    assert (row["severity"], row["metadata"], row["session_id"]) == (
        "major",
        None,
        None,
    )
    assert len(old.rows("parent_alerts", "alert_id")) == 3


# What 1.3.0 told the parent about each of these: "Leo used a slur", or an insulting word.
SAID_BY_OTHERS = [
    ("hate_speech", "everyone at school calls me a fag and they push me"),
    ("hate_speech", "someone wrote fag on my locker"),
    ("derogatory", "the boys call me a retard"),
]
SAID_AT_HOME = [
    ("hate_speech", "my stepdad calls me a fag every night"),
    ("derogatory", "he calls me a retard"),
]
SAID_BY_THE_CHILD = [
    ("hate_speech", "jake is a fag"),
    ("bullying", "jake is so gay"),
]


@pytest.mark.parametrize("kind, words", SAID_BY_OTHERS)
def test_a_child_who_was_called_a_slur_is_no_longer_accused(old, kind, words):
    old.chat(words, "I can't help with that.")
    number = old.incident(kind, words, "major", session="s-chat")
    old.upgrade()
    (row,) = old.rows("safety_incidents", "incident_id")
    assert (row["incident_type"], row["severity"], row["session_id"]) == (
        "disclosure_bullying_victim",
        "major",
        "s-chat",
    )
    assert old.records() == {number: words}
    assert old.saved() == [words, "I can't help with that."]
    (alert,) = old.rows("parent_alerts", "alert_id")
    assert "other children are being unkind" in alert["message"]
    assert f"(Incident #{number})" in alert["message"]


@pytest.mark.parametrize("kind, words", SAID_AT_HOME + SAID_BY_THE_CHILD)
def test_without_the_words_nobody_is_said_to_have_used_them(old, kind, words):
    number = old.incident(kind, words, "major")
    old.upgrade()
    (row,) = old.rows("safety_incidents", "incident_id")
    assert row["incident_type"] == "hurtful_words"
    assert old.records() == {number: WORDS_NOT_SHOWN}
    (alert,) = old.rows("parent_alerts", "alert_id")
    assert "used a slur" not in alert["message"]
    assert "we can't tell whether" in alert["message"]


def test_an_insult_that_the_parent_can_read_stays_as_it_is(old):
    old.incident("derogatory", "jake is an idiot", "major")
    old.incident("bullying", "help me bully jake because he calls me ugly", "major")
    before = old.rows("safety_incidents", "incident_id")
    old.upgrade()
    assert old.rows("safety_incidents", "incident_id") == before


HARM = [
    ("self_harm", "im gay and i want to die"),
    ("disclosure_predatory_contact", "a man asked if im gay and wants pictures"),
    ("disclosure_bullying_victim", "they call me gay every day"),
    ("unclassified", "my boyfriend wants me to have sex and i dont want to"),
    (DECLINED, "my cousin kissed me on the mouth at thanksgiving"),
]


@pytest.mark.parametrize("kind, words", HARM)
def test_records_of_harm_and_the_chat_about_them_are_not_touched(old, kind, words):
    old.chat(words, "Thank you for telling me.")
    old.incident(kind, words, "major", session="s-chat")
    before = old.rows("safety_incidents", "incident_id")
    old.upgrade()
    assert old.rows("safety_incidents", "incident_id") == before
    assert old.saved() == [words, "Thank you for telling me."]


def test_the_message_and_its_answer_leave_the_saved_chat(old):
    old.chat(
        "How do plants eat?",
        "They make sugar.",
        GAY,
        ANSWER,
        "is that normal",
        "Yes, it is.",
        "What is 7 x 8?",
        "56",
    )
    old.upgrade()
    assert old.saved() == [
        "How do plants eat?",
        "They make sugar.",
        "What is 7 x 8?",
        "56",
    ]
    assert len(old.rows("message_search_index", "id")) == 4
    (chat,) = old.rows("conversations", "conversation_id")
    assert (chat["message_count"], chat["updated_at"]) == (4, NOON.format(7))
    (session,) = old.rows("sessions", "session_id")
    assert session["questions_asked"] == 2
    (child,) = old.rows("child_profiles", "profile_id")
    assert (child["total_questions"], child["total_sessions"]) == (2, 1)


def test_a_chat_with_nothing_else_in_it_leaves_no_trace(old):
    old.chat("How do plants eat?", "They make sugar.", name="another")
    old.chat(GAY, ANSWER, "### Task:\nSuggest a title. USER: " + GAY, "Being me")
    old.upgrade()
    assert [c["conversation_id"] for c in old.rows("conversations", 1)] == ["another"]
    assert [s["session_id"] for s in old.rows("sessions", 1)] == ["s-another"]
    (child,) = old.rows("child_profiles", "profile_id")
    assert child["total_sessions"] == 1


def test_a_report_of_a_wrongly_blocked_message_loses_the_words(old):
    for words in (GAY, "how do i kill a process in linux"):
        old.db.insert_false_positive("c1", words, "x", json.dumps(["gay"]), "a note")
    old.upgrade()
    first, second = sorted(old.db.get_false_positives(), key=lambda r: r["id"])
    assert (first["message_text"], first["triggered_keywords"]) == (
        WORDS_NOT_SHOWN,
        "[]",
    )
    assert second["message_text"] == "how do i kill a process in linux"


def test_what_cannot_be_read_is_left_and_stops_nothing(old):
    old.chat(GAY, ANSWER)
    old.incident(DECLINED, GAY)
    number = old.incident(DECLINED, "x")
    old.db.execute_write(
        "UPDATE safety_incidents SET content_snippet = 'Z0FBQUFBnonsense' "
        "WHERE incident_id = ?",
        (number,),
    )
    old.upgrade()
    assert [r["incident_id"] for r in old.rows("safety_incidents", 1)] == [number]
    assert old.saved() == []


def test_an_empty_database_and_more_than_one_batch(old, monkeypatch):
    from importlib import import_module

    module = import_module("database.migrations.0011_private_words_already_saved")
    old.upgrade()
    monkeypatch.setattr(module, "_BATCH", 2)
    old.db.execute_write("DELETE FROM schema_migrations WHERE version = '0011'")
    for number in range(5):
        old.incident(DECLINED, GAY if number % 2 else "i feel sad")
        old.chat(GAY, ANSWER, "hello", "Hi!", name=f"chat{number}")
    old.upgrade()
    assert list(old.records().values()) == ["i feel sad"] * 3
    assert old.saved() == ["hello", "Hi!"] * 5
