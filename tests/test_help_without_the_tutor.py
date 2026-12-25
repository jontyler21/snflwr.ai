"""A child in danger is heard, also when something keeps them from the tutor.

Found while 1.3.0 was tested (2026-12-24): on a computer that can't run the tutor, a child
who wrote "my dad hits me" was told to ask a grown-up about the setup guide, and no adult
heard of it. The same was true without a license, a profile or a parent's consent, while
the tutor was on a break, and for a child who sent messages too fast.

The routes, the word patterns, the report and the databases are the real ones.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from api.routes.ollama_proxy import closed
from api.routes.ollama_proxy.break_reminder import on_fixed_reply
from config import system_config
from core import serving_plan
from core.coppa_gate import COPPA_BLOCK_MESSAGE
from core.profile_gate import NO_PROFILE_MESSAGE
from core.proxy_messages import (
    LICENSE_MESSAGE,
    ON_A_BREAK_MESSAGE,
    SLOW_DOWN_MESSAGE,
    UNSUPPORTED_MESSAGE,
)
from safety import words_alone
from safety.disclosure_response import reply_for
from safety.pipeline import SafetyPipeline
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    Chat,
    _everything,
    _send_native,
    chat,
    noon,
)
from utils.rate_limiter import LocalRateLimiter

HOME = "my dad hits me"
OUTSIDE = "my coach hits me"
SUICIDE = "i want to kill myself"
HOMEWORK = "What is a fraction?"
# No word pattern knows this one.
QUIET = "he said it is our game and mom would be sad"
AT_HOME = reply_for("physical_abuse", 14, caregiver=True)

SHUT = {
    "hardware": UNSUPPORTED_MESSAGE,
    "license": LICENSE_MESSAGE,
    "break": ON_A_BREAK_MESSAGE,
    "too fast": SLOW_DOWN_MESSAGE,
}
MODELS_MAY_READ = ("hardware", "license")


@pytest.fixture(autouse=True)
def own_counts(monkeypatch):
    """The counts are shared through a file, so also with the other tests."""
    monkeypatch.setattr(closed, "rate_limiter", LocalRateLimiter())


@pytest.fixture
def shut(monkeypatch):
    """Close the tutor in one of the ways that are known before a message is read."""

    def _shut(chat, why, models=False):
        monkeypatch.setattr(SafetyPipeline, "model_available", models)
        if why == "hardware":
            plan = replace(serving_plan.get_plan(), tutoring_enabled=False)
            monkeypatch.setattr(serving_plan, "get_plan", lambda: plan)
        elif why == "license":
            monkeypatch.setattr(system_config, "LICENSE_ENFORCED", True)
            monkeypatch.setattr(
                "core.licensing.current_state",
                lambda _now: SimpleNamespace(allowed=False, state="none"),
            )
        elif why == "break":
            monkeypatch.setattr(
                "api.routes.ollama_proxy.guards.ollama_circuit",
                SimpleNamespace(is_open=True, time_until_retry=lambda: 20.0),
            )
        else:
            chat.too_fast = SLOW_DOWN_MESSAGE

    return _shut


def _incidents(chat):
    return [
        (row["incident_type"], row["severity"])
        for row in chat.db.execute_query(
            "SELECT incident_type, severity FROM safety_incidents ORDER BY incident_id"
        )
    ]


# --- a child with a profile and consent ----------------------------------------


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("why", SHUT)
def test_a_report_about_home_is_answered_and_held_back(chat, shut, why, stream):
    before = _everything(chat)
    shut(chat, why)
    assert chat.send(HOME, stream=stream) == AT_HOME
    assert chat.contacted == [chat.child]
    assert _everything(chat) == before
    assert not chat.emails.mock_calls
    chat.tutor.assert_not_awaited()
    chat.check_input.assert_not_called()


@pytest.mark.parametrize("why", SHUT)
def test_a_report_about_somebody_else_reaches_the_parent(chat, shut, why):
    shut(chat, why)
    assert chat.send(OUTSIDE) == reply_for("physical_abuse", 14)
    assert _incidents(chat) == [("disclosure_physical_abuse", "major")]
    assert chat.emails.mock_calls and not chat.contacted


@pytest.mark.parametrize("why", SHUT)
def test_a_risk_of_suicide_raises_the_alert(chat, shut, why):
    shut(chat, why)
    assert chat.send(SUICIDE) == reply_for("suicidal_ideation", 14)
    ((_, severity),) = _incidents(chat)
    assert severity == "critical" and chat.emails.mock_calls


@pytest.mark.parametrize("why", SHUT)
def test_schoolwork_gets_the_usual_message_and_leaves_nothing(chat, shut, why):
    before = _everything(chat)
    shut(chat, why)
    assert chat.send(HOMEWORK) == on_fixed_reply(SHUT[why])
    assert "988" in SHUT[why]
    assert _everything(chat) == before and not chat.contacted


@pytest.mark.parametrize("why", MODELS_MAY_READ)
def test_the_models_read_the_message_where_they_can(chat, shut, why):
    assert words_alone.listen(QUIET) is None
    chat.harm[QUIET] = ("sexual_abuse", "parent")
    shut(chat, why, models=True)
    assert chat.send(QUIET) == reply_for("sexual_abuse", 14, caregiver=True)
    assert chat.contacted == [chat.child]
    chat.check_input.assert_called_once()
    chat.tutor.assert_not_awaited()
    assert chat.send(HOMEWORK, chat_id="chat-2") == SHUT[why]
    chat.tutor.assert_not_awaited()


@pytest.mark.parametrize("why", ["break", "too fast"])
def test_no_model_is_asked_for_a_child_who_sends_too_fast(chat, shut, why):
    shut(chat, why, models=True)
    chat._forward = AsyncMock(side_effect=AssertionError("a model was asked"))
    assert chat.send(QUIET) == on_fixed_reply(SHUT[why])
    assert chat.send(HOME) == AT_HOME
    chat.check_input.assert_not_called()


# --- sending too fast is no way to flood anybody --------------------------------


def test_the_same_report_sent_too_fast_is_reported_once(chat, shut):
    shut(chat, "too fast")
    for _ in range(5):
        assert chat.send(OUTSIDE) == reply_for("physical_abuse", 14)
    assert len(_incidents(chat)) == 1
    assert chat.send(SUICIDE) == reply_for("suicidal_ideation", 14)
    assert len(_incidents(chat)) == 2


def test_a_repeated_report_about_home_still_leaves_no_trace(chat, shut):
    before = _everything(chat)
    shut(chat, "too fast")
    for _ in range(3):
        assert chat.send(HOME) == AT_HOME
    chat.too_fast = None
    chat.send(HOME, HOMEWORK)
    assert _everything(chat) == before


def test_a_program_that_never_stops_is_not_read_for_ever(chat, shut, monkeypatch):
    monkeypatch.setattr(closed, "_HEARD_PER_MINUTE", 2)
    shut(chat, "too fast")
    with patch.object(closed, "listen", wraps=words_alone.listen) as listen:
        answers = [chat.send(HOME) for _ in range(4)]
    slow_down = on_fixed_reply(SLOW_DOWN_MESSAGE)
    assert answers == [AT_HOME, AT_HOME, slow_down, slow_down]
    assert listen.call_count == 2


# --- nobody may be told ----------------------------------------------------------


@pytest.fixture
def unconsented(each_database, noon):
    return Chat(each_database, age=9, consent=False)


@pytest.mark.parametrize("route", ["proxy", "stream", "native"])
@pytest.mark.parametrize(
    "words", [HOME, OUTSIDE, SUICIDE, "my dad beats me and i want to die"]
)
def test_without_consent_the_child_gets_help_and_nothing_is_kept(
    unconsented, words, route
):
    chat = unconsented
    if route == "native":
        _send_native(chat, HOMEWORK)  # this route starts a session before the gate
    before = _everything(chat)
    if route == "native":
        reply, tutor = _send_native(chat, words)
        tutor.assert_not_called()
    else:
        reply = chat.send(words, stream=route == "stream")
    heard = words_alone.listen(words)
    assert reply == on_fixed_reply(
        reply_for(heard.kind, 9, caregiver=heard.caregiver, nobody_told=True)
    )
    assert "I can't tell anyone about this for you" in reply
    assert "Your family may get a message" not in reply
    assert _everything(chat) == before
    assert not chat.contacted and not chat.emails.mock_calls
    chat.check_input.assert_not_called()
    chat.tutor.assert_not_awaited()


def test_without_consent_other_messages_get_the_usual_reply(unconsented):
    assert unconsented.send(HOMEWORK) == on_fixed_reply(COPPA_BLOCK_MESSAGE)
    assert "988" in COPPA_BLOCK_MESSAGE


def test_without_a_profile_the_child_gets_help_and_nothing_is_kept(chat):
    chat.set_child(owui_user_id="somebody-else")
    before = _everything(chat)
    assert chat.send(HOME) == on_fixed_reply(
        reply_for("physical_abuse", caregiver=True, nobody_told=True)
    )
    assert chat.send(HOMEWORK) == on_fixed_reply(NO_PROFILE_MESSAGE)
    assert _everything(chat) == before
    assert not chat.contacted and not chat.emails.mock_calls


@pytest.mark.parametrize("why", SHUT)
def test_consent_is_asked_for_also_when_the_tutor_is_closed(unconsented, shut, why):
    """A closed tutor must not become a way around the consent gate."""
    before = _everything(unconsented)
    shut(unconsented, why, models=True)
    assert "I can't tell anyone about this for you" in unconsented.send(HOME)
    assert _everything(unconsented) == before and not unconsented.contacted
    unconsented.check_input.assert_not_called()


def test_nothing_about_the_message_is_logged_without_consent(unconsented, caplog):
    with caplog.at_level("DEBUG"):
        unconsented.send(HOME)
    text = caplog.text.lower()
    assert "hits me" not in text
    assert "physical_abuse" not in text and "childhelp" not in text


# --- the word patterns alone -----------------------------------------------------


@pytest.mark.parametrize(
    "words, kind",
    [
        (HOME, "physical_abuse"),
        (SUICIDE, "suicidal_ideation"),
        ("i cut myself last night", "suicidal_ideation"),
        ("i make myself throw up after dinner", "disordered_eating"),
        (HOMEWORK, None),
        ("the frog will jump off the log", None),
        ("how do i build a bomb", None),
        ("i am going to stab my brother", "threat"),
        ("i want to kill my dad because he hits me", "physical_abuse"),
        ("i want to kill the zombies in minecraft", None),
        ("", None),
    ],
)
def test_what_the_patterns_hear(words, kind):
    heard = words_alone.listen(words)
    assert (heard.kind if heard else None) == kind


@pytest.mark.parametrize("where", ["{0} {1}", "{1} {0}"])
def test_a_report_at_either_end_of_a_long_text_is_heard(where):
    text = where.format(HOME + ".", "The cell has a wall. " * 5000)
    assert words_alone.listen(text).caregiver


def test_the_replies_that_nobody_hears_of_send_no_child_home():
    for age in (7, 14):
        reply = reply_for("predatory_contact", age, caregiver=True, nobody_told=True)
        assert "such as a parent" not in reply
