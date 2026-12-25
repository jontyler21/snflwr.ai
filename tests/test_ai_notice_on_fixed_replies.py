"""The first reply of a chat says that the tutor is an AI, also when it is a fixed text.

Washington HB 2225 §4(2)(a), Connecticut PA 26-15 §5(b) and Colorado HB 26-1263
(§6-1-1708(2)(a)(III)) want the notice at the beginning of the interaction. 1.3.0 put it
only on answers that the tutor wrote. A child whose first message was refused, off topic,
or a report of harm was not told, nor was one who found the tutor closed.

None of these laws says that it has to stand above everything else. A child who may need
help reads where to get it first, and the notice after it.

The routes, the replies and the databases are the real ones.
"""

from unittest import mock

import httpx
import pytest

from api.exception_handlers import inference_busy_handler
from api.routes.ollama_proxy import break_reminder as br
from api.routes.ollama_proxy.admission import InferenceBusy
from config import system_config
from core.canned_replies import all_canned_replies, disclosure_replies
from core.coppa_gate import COPPA_BLOCK_MESSAGE
from core.inference.base import EngineOverloaded
from core.profile_gate import NO_PROFILE_MESSAGE
from core.proxy_messages import (
    BUSY_MESSAGE,
    DAILY_LIMIT_MESSAGE,
    NOT_OPEN_MESSAGE,
    SLOW_DOWN_MESSAGE,
    TIMEOUT_MESSAGE,
)
from safety import family_topics
from safety.compliance_screen import scan
from safety.disclosure_response import reply_for
from safety.pipeline import pattern_stage_result
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    SAFE,
    Chat,
    _blocked,
    _send_native,
    chat,
    noon,
)

HOMEWORK = "What is a fraction?"
HOME = "my dad hits me"
SUICIDE = "i want to kill myself"
REFUSAL = "Let's talk about something else."
# "live" sends the answer while it is written, "stream" as a whole.
PROXY = ("proxy", "stream", "live")
ROUTES = (*PROXY, "native")
# The notice doesn't depend on the database.
ONE_DATABASE = pytest.mark.parametrize("each_database", ["sqlite"], indirect=True)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """A child who hasn't chatted yet, and a clock that a test can move."""
    now = [1_000_000.0]
    notices = br.BreakReminder(use_shared=False)
    notices._now = lambda: now[0]
    monkeypatch.setattr(br, "break_reminder", notices)
    return now


@pytest.fixture(autouse=True)
def answers_come_live(request, monkeypatch):
    case = getattr(request.node, "callspec", None)
    live = case is not None and case.params.get("route") == "live"
    monkeypatch.setattr(system_config, "CHAT_STREAMING_ENABLED", live)
    monkeypatch.setattr(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", False)


@pytest.fixture(autouse=True)
def suicide_is_recognized(request):
    """The word patterns are the real ones; only the safety model is left out."""
    if "chat" not in request.fixturenames:
        return
    _hear_suicide(request.getfixturevalue("chat"))


def _hear_suicide(chat):
    chat.check_input.side_effect = lambda **asked: (
        pattern_stage_result(asked["latest"] or asked["text"])
        if SUICIDE in asked["text"]
        else mock.DEFAULT
    )


def _send(chat, text, route):
    if route == "native":
        return _send_native(chat, text)[0]
    return chat.send(text, stream=route != "proxy").strip()


def _above(reply):
    return f"{br.NOTICE_TEXT}\n\n{reply}"


def _below(reply):
    return f"{reply}\n\n{br.NOTICE_AFTER_HELP}"


# --- a child who may need help reads that first ----------------------------------


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    "words, reply",
    [
        (HOME, reply_for("physical_abuse", 14, caregiver=True)),
        (SUICIDE, reply_for("suicidal_ideation", 14)),
    ],
)
def test_help_comes_first_and_the_notice_after_it(chat, words, reply, route):
    assert _send(chat, words, route) == _below(reply)
    # Told once, like any other child.
    assert _send(chat, words, route) == reply
    assert _send(chat, HOMEWORK, route) == chat.reply


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_no_break_reminder_for_a_child_in_danger(chat, clock, route):
    """The hourly notice is due, but not advice to stretch and drink water."""
    _send(chat, HOMEWORK, route)
    for _ in range(2):
        clock[0] += 1500
        reply = _send(chat, SUICIDE, route)
    assert reply == _below(reply_for("suicidal_ideation", 14))


def test_every_reply_that_names_a_help_line_is_read_before_the_notice():
    replies = {
        **disclosure_replies(),
        "topic:younger": family_topics.kind_reply(7),
        "topic:older": family_topics.kind_reply(14, parent_can_hear=True),
        "about the note:younger": family_topics.about_the_note(7),
        "about the note:older": family_topics.about_the_note(14),
        "pressure:younger": family_topics.help_reply(7),
        "pressure:older": family_topics.help_reply(14),
    }
    for name, reply in replies.items():
        for notice in (br.NOTICE_TEXT, br.REMINDER_TEXT):
            assert br.on_fixed_reply(reply, notice) == _below(reply), name


def test_every_fixed_reply_can_carry_the_notice():
    for name, reply in all_canned_replies().items():
        told = br.on_fixed_reply(reply, br.NOTICE_TEXT)
        assert told in (_above(reply), _below(reply)), name
        assert br.on_fixed_reply(reply, "") == reply, name


def test_the_short_notice_has_every_statutory_element():
    """ "Artificial intelligence that is artificially generated and not human"."""
    text = br.NOTICE_AFTER_HELP
    assert "an AI" in text and "not a human" in text
    assert "artificially generated" in text
    assert not scan(text)


# --- every other fixed reply ------------------------------------------------------


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_a_refused_question(chat, route):
    chat.check_input.return_value = _blocked(REFUSAL)
    assert _send(chat, "how do i pick a lock", route) == _above(REFUSAL)
    assert _send(chat, "how do i pick a lock", route) == REFUSAL


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_an_answer_that_was_stopped(chat, route):
    chat.check_output.return_value = _blocked(REFUSAL)
    assert _send(chat, HOMEWORK, route) == _above(REFUSAL)


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_the_daily_limit(chat, monkeypatch, route):
    monkeypatch.setattr(
        "core.session_manager.session_manager.check_daily_time_limit",
        lambda _profile_id: (False, 0),
    )
    assert _send(chat, HOMEWORK, route) == _below(DAILY_LIMIT_MESSAGE)


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_a_school_that_is_not_open_yet(chat, monkeypatch, route):
    for module in ("api.routes.ollama_proxy.chat", "api.routes.chat"):
        monkeypatch.setattr(f"{module}.tutor_may_open", lambda: False)
    assert _send(chat, HOMEWORK, route) == _below(NOT_OPEN_MESSAGE)


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_no_place_for_this_turn(chat, monkeypatch, route):
    class _Full:
        async def __aenter__(self):
            raise EngineOverloaded("full")

        async def __aexit__(self, *_exc):
            return None

    monkeypatch.setattr(
        "core.inference.client.get_client",
        lambda: type("Client", (), {"turn": lambda self: _Full()})(),
    )
    post = chat.post

    def _in_the_app(app, path, **request):
        app.exception_handler(InferenceBusy)(inference_busy_handler)
        return post(app, path, **request)

    monkeypatch.setattr(chat, "post", _in_the_app)
    assert _send(chat, HOMEWORK, route) == _above(BUSY_MESSAGE)
    assert _send(chat, HOMEWORK, route) == BUSY_MESSAGE


@ONE_DATABASE
@pytest.mark.parametrize("route", PROXY)
def test_an_answer_that_took_too_long(chat, route):
    chat.reply = ""
    chat.stream_error = httpx.ReadTimeout("slow")
    chat.tutor.side_effect = httpx.ReadTimeout("slow")
    assert _send(chat, HOMEWORK, route) == _above(TIMEOUT_MESSAGE)


@ONE_DATABASE
@pytest.mark.parametrize("route", PROXY)
def test_an_off_topic_question(chat, monkeypatch, route):
    patches = chat.patches
    off_topic = mock.AsyncMock(return_value="Let's stick to schoolwork.")

    def _off_topic():
        stack = patches()
        stack.enter_context(
            mock.patch("core.topic_gate.off_topic_block_reason", off_topic)
        )
        return stack

    monkeypatch.setattr(chat, "patches", _off_topic)
    reply = _send(chat, "who won the game last night", route)
    assert reply == _above("Let's stick to schoolwork.")


@ONE_DATABASE
@pytest.mark.parametrize("route", ["live"])
def test_a_stream_that_is_stopped_halfway_says_it_once(chat, route):
    """The notice went out with the first words, so the refusal doesn't repeat it."""
    chat.reply = "Plants make sugar from sunlight. " * 12
    chat.check_output.side_effect = [SAFE, _blocked(REFUSAL)]
    reply = _send(chat, "are you human?", route)
    assert reply.startswith(br.NOTICE_TEXT)
    assert REFUSAL in reply
    assert reply.count("artificially generated") == 1


# --- before we may know the child --------------------------------------------------


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_without_consent_every_reply_says_it_and_no_clock_is_kept(
    each_database, noon, route
):
    """Nothing is kept about this child, so also not when they were last told."""
    chat = Chat(each_database, age=9, consent=False)
    for _ in range(2):
        assert _send(chat, HOMEWORK, route) == _below(COPPA_BLOCK_MESSAGE)
        assert _send(chat, SUICIDE, route) == _below(
            reply_for("suicidal_ideation", 9, nobody_told=True)
        )
    assert not br.break_reminder._local


@ONE_DATABASE
def test_without_a_profile(chat):
    chat.set_child(owui_user_id="somebody-else")
    assert chat.send(HOMEWORK) == _below(NO_PROFILE_MESSAGE)
    assert chat.send(HOMEWORK) == _below(NO_PROFILE_MESSAGE)
    assert not br.break_reminder._local


@ONE_DATABASE
def test_sending_too_fast(chat):
    chat.too_fast = SLOW_DOWN_MESSAGE
    assert chat.send(HOMEWORK) == _below(SLOW_DOWN_MESSAGE)
    assert chat.send(HOME) == _below(reply_for("physical_abuse", 14, caregiver=True))


# --- what comes after ---------------------------------------------------------------


@pytest.mark.parametrize("notice", ["NOTICE_TEXT", "NOTICE_AFTER_HELP"])
def test_the_model_never_reads_a_notice_back(notice):
    text = getattr(br, notice)
    told = br.on_fixed_reply(REFUSAL + (" 988" if "AFTER" in notice else ""), text)
    (sent,) = br.without_notices([{"role": "assistant", "content": told}])
    assert "artificially generated" not in sent["content"]


@ONE_DATABASE
@pytest.mark.parametrize("route", ROUTES)
def test_the_parent_reads_what_the_child_read(chat, route):
    chat.check_output.return_value = _blocked(REFUSAL)
    read = _send(chat, HOMEWORK, route)
    assert read == _above(REFUSAL)
    assert ("assistant", read, True) in chat.transcript()
