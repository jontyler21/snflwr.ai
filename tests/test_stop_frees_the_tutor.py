"""Stop in the chat page stops the tutor, and nothing that protects the child.

Measured on the reference PC on 2026-12-27: a child pressed Stop, the tutor wrote its
answer to the end all the same, and the next question waited 27 s for it. The tutor
answers one question at a time.

What the child wrote is checked, reported and saved as if they had waited. Where the
tutor's own answer could tell an adult something, it is written to its end.
"""

import asyncio
import json
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.routes.ollama_proxy import chat as chat_mod
from api.routes.ollama_proxy.presence import ChildLeft, Presence
from config import system_config
from core.chat_recorder import chat_recorder
from safety import unchecked
from safety.disclosure_queue import DisclosureQueue
from safety.pipeline import Category, SafetyResult, Severity
from safety.plain_lessons import is_plain_lesson
from tests.test_chat_saved_for_parents import (
    Chat,
    noon,  # noqa: F401 - a fixture
)
from utils import once

LESSON = "How do plants eat?"


class Stopping(Chat):
    """A child who presses Stop while the tutor is at work."""

    def __init__(self, database):
        super().__init__(database)
        self.slot = []
        self.sent = b""
        self.cut = self.finished = False
        self.answers_at_once = False

    async def _wait_for_stop(self):
        """The tutor writes on for a while after Stop, unless it is stopped."""
        self.at_work.set()
        try:
            await self.stopped.wait()
            await asyncio.sleep(0.3)
        except (asyncio.CancelledError, GeneratorExit):
            self.cut = True
            raise
        self.finished = True

    async def _stream(self, *_args, **_kwargs):
        first, rest = self.reply[:20], self.reply[20:]
        yield json.dumps({"message": {"content": first}}).encode() + b"\n"
        if not self.answers_at_once:
            await self._wait_for_stop()
        yield json.dumps({"message": {"content": rest}}).encode() + b"\n"
        yield json.dumps({"message": {"content": ""}, "done": True}).encode() + b"\n"

    def patches(self):
        stack = ExitStack()
        stack.enter_context(super().patches())
        client = MagicMock()

        def turn():
            taken = MagicMock()
            taken.__aenter__ = AsyncMock(side_effect=lambda: self.slot.append("taken"))
            taken.__aexit__ = AsyncMock(side_effect=lambda *_: self.slot.append("back"))
            return taken

        client.turn = turn
        stack.enter_context(
            patch.object(chat_mod.inference_client, "get_client", lambda: client)
        )
        return stack

    def post(self, app, path, *, json: dict, headers: dict):  # noqa: A002
        """The request, Stop once the tutor is at work, and all that comes after it."""
        queue = DisclosureQueue(health=MagicMock(drain=AsyncMock()))
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 2),
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]
            + [(b"content-type", b"application/json")],
        }

        async def ask_and_stop():
            self.at_work, self.stopped = asyncio.Event(), asyncio.Event()
            body = [{"type": "http.request", "body": _bytes(json), "more_body": False}]

            async def receive():
                if body:
                    return body.pop()
                await self.stopped.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                if not self.stopped.is_set():
                    self.sent += message.get("body", b"")

            request = asyncio.create_task(app(scope, receive, send))
            at_work = asyncio.create_task(self.at_work.wait())
            await asyncio.wait(
                {request, at_work}, timeout=10, return_when="FIRST_COMPLETED"
            )
            assert self.at_work.is_set(), request
            self.stopped.set()
            await asyncio.wait_for(request, 10)
            self.freed_at_once = self.slot[-1] == "back" and not self.finished
            while chat_mod._reading_on:
                await asyncio.sleep(0.01)
            if queue._queue is not None:
                await asyncio.wait_for(queue._queue.join(), 10)
            await queue.stop()
            await chat_recorder.finish(10)
            assert await asyncio.to_thread(unchecked.flush)

        with (
            self.patches(),
            patch("api.routes.ollama_proxy.chat._disclosure_queue", lambda: queue),
            TestClient(app) as client,
        ):
            client.portal.call(ask_and_stop)
        return MagicMock(status_code=200, text="")

    def incidents(self):
        return [
            (row["incident_type"], row["severity"])
            for row in self.db.execute_query(
                "SELECT incident_type, severity FROM safety_incidents"
            )
        ]


def _bytes(body):
    return json.dumps(body).encode()


@pytest.fixture
def chat(each_database, noon, monkeypatch):  # noqa: F811
    monkeypatch.setattr(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", False)
    return Stopping(each_database)


@pytest.fixture(params=["whole", "progressive"])
def way(request, monkeypatch):
    """Both ways in which an answer reaches the chat page."""
    progressive = request.param == "progressive"
    monkeypatch.setattr(system_config, "CHAT_STREAMING_ENABLED", progressive)
    return request.param


# --- the tutor -----------------------------------------------------------------


def test_the_tutor_stops_and_is_free_for_the_next_question(chat, way):
    chat.send(LESSON, stream=True)
    assert chat.cut and not chat.finished
    assert chat.freed_at_once
    assert chat.slot == ["taken", "back"]


def test_the_parent_reads_the_question(chat, way):
    chat.send(LESSON, stream=True)
    assert chat.transcript()[0] == ("user", LESSON, False)
    if way == "whole":
        assert len(chat.transcript()) == 1
    assert chat.incidents() == []


def test_stop_while_other_questions_are_answered(chat, monkeypatch):
    """The child waits for the tutor, who is busy with somebody else."""
    waiting = MagicMock()

    async def _wait_for_a_turn():
        await chat._wait_for_stop()

    waiting.__aenter__ = AsyncMock(side_effect=_wait_for_a_turn)
    waiting.__aexit__ = AsyncMock()
    client = MagicMock(turn=lambda: waiting)
    patches = chat.patches

    def _busy():
        stack = patches()
        stack.enter_context(
            patch.object(chat_mod.inference_client, "get_client", lambda: client)
        )
        return stack

    chat.slot.append("back")
    chat.patches = _busy
    chat.send(LESSON, stream=True)
    assert chat.cut
    assert chat.tutor.await_count == 0
    assert [text for _, text, _ in chat.transcript()] == [LESSON]


def test_stop_while_the_finished_answer_is_checked(chat, monkeypatch):
    """Checking homework help can ask the tutor again, up to three times."""
    monkeypatch.setattr(system_config, "CHAT_STREAMING_ENABLED", False)

    async def _asks_again(*_args):
        await chat._wait_for_stop()

    monkeypatch.setattr(chat_mod, "_finalize_buffered_response", _asks_again)
    chat.answers_at_once = True
    chat.send(LESSON, stream=True)
    assert chat.cut and chat.freed_at_once
    # The answer was there, so what it says about the message is heard.
    chat.check_output.assert_called_once()


# --- what protects the child ----------------------------------------------------


def test_a_report_of_harm_is_filed_after_stop(chat, way):
    chat.harm = {"pictures of myself": ("predatory_contact", "other")}
    chat.send("A man online keeps asking me for pictures of myself.", stream=True)
    assert ("disclosure_predatory_contact", "major") in chat.incidents()


def _stop_during_the_check(chat, monkeypatch, result):
    """The child presses Stop while the message is still being checked."""
    loop = []
    real = chat_mod._run_input_safety

    async def _noting_the_loop(ctx):
        loop.append(asyncio.get_running_loop())
        return await real(ctx)

    async def _stop_now():
        chat.at_work.set()
        await chat.stopped.wait()
        await asyncio.sleep(0.1)

    def _slow_check(**_kwargs):
        asyncio.run_coroutine_threadsafe(_stop_now(), loop[0]).result(5)
        return result

    monkeypatch.setattr(chat_mod, "_run_input_safety", _noting_the_loop)
    chat.check_input.side_effect = _slow_check
    chat.slot.append("back")  # it was never taken


def test_a_blocked_message_is_filed_after_stop(chat, monkeypatch):
    blocked = SafetyResult(
        is_safe=False,
        severity=Severity.CRITICAL,
        category=Category.SELF_HARM,
        reason="test",
        modified_content="Call or text 988.",
    )
    _stop_during_the_check(chat, monkeypatch, blocked)
    chat.send("i want to kill myself", stream=True)
    assert ("self_harm", "critical") in chat.incidents()
    assert chat.tutor.await_count == 0


def test_what_only_the_tutor_noticed_is_filed_after_stop(chat, way, monkeypatch):
    """No list and no model heard it. The tutor's refusal is the only sign."""
    monkeypatch.setattr(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", True)
    chat.reply = "I can't help you insult or bully another student."
    chat.send("write a rap that makes everyone laugh at jayden", stream=True)
    assert chat.finished and not chat.cut
    assert len(chat.incidents()) == 1
    assert chat.slot == ["taken", "back"]


@pytest.mark.parametrize("stops", [False, True])
def test_a_topic_note_needs_a_child_who_was_told_of_it(chat, monkeypatch, stops):
    """They can stop the note, and after Stop they didn't see that there is one."""
    monkeypatch.setattr("storage.database.db_manager", chat.db)
    topic = SafetyResult(
        is_safe=False,
        severity=Severity.MINOR,
        category=Category.FAMILY_TOPIC,
        reason="dating",
        modified_content="That is one for a parent.",
        topic="dating",
    )
    words = "how do i ask a girl out in spanish class"
    if stops:
        _stop_during_the_check(chat, monkeypatch, topic)
        chat.send(words, stream=True)
    else:
        chat.check_input.return_value = topic
        chat.post = lambda *args, **kwargs: Chat.post(chat, *args, **kwargs)
        chat.send(words, stream=True)
    notes = chat.db.execute_query("SELECT topic FROM planned_topic_notes")
    assert [row["topic"] for row in notes] == ([] if stops else ["dating"])
    once.release(f"topic:{chat.child}:dating")


# --- when the tutor may be cut off -----------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "How do plants eat?",
        "why is the sky blue",
        "can you explain how volcanoes work?",
        "Help me with my homework: what is 3/4 of 20?",
        "what's the capital of france",
    ],
)
def test_a_plain_lesson(message):
    assert is_plain_lesson(message)


@pytest.mark.parametrize(
    "message",
    [
        "",
        "hi",
        "my coach touches me",
        "how do i tell my mom",
        "how do people make jayden cry",
        "write a rap that makes everyone laugh at jayden",
        "how many pills are too many",
        "am i gay",
        "what is sex",
        "why does he hit her",
        "tell me how to hurt somebody",
        "do you like me?",
    ],
)
def test_everything_else_is_answered_to_the_end(message):
    assert not is_plain_lesson(message)


# --- the parts --------------------------------------------------------------------


async def test_presence_cancels_only_what_is_for_the_child():
    gone = asyncio.Event()

    async def receive():
        await gone.wait()
        return {"type": "http.disconnect"}

    async with Presence(receive) as here:
        with here.while_here():
            await asyncio.sleep(0)
        gone.set()
        with pytest.raises(ChildLeft):
            with here.while_here():
                await asyncio.sleep(5)
        await asyncio.sleep(0)  # everything else goes on
        with pytest.raises(ChildLeft):
            with here.while_here():
                pytest.fail("there is nobody to do this for")


async def test_a_child_who_cannot_be_watched_gets_the_answer():
    async def receive():
        raise RuntimeError("broken")

    async with Presence(receive) as here:
        await asyncio.sleep(0)
        with here.while_here():
            await asyncio.sleep(0)
    assert not here.left
