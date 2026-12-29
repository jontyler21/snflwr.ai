"""Chats on the path children use are saved for their parents, and the daily limit
stops a child there.

Found with the real tutor on 2026-12-23: after about 50 messages the parent
dashboard showed no activity, because only the native route (api/routes/chat.py)
saved chats and checked the limit, and Open WebUI uses the proxy route.

These tests drive the real proxy route on a real database (SQLite, SQLCipher and
PostgreSQL). Only the tutor and the safety models are replaced: the word patterns, the
queue and the report that decide what a parent is told are the real ones.
"""

import asyncio
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes.ollama_proxy import support
from api.routes.ollama_proxy.chat_title import NEUTRAL_TITLE, TITLE_REQUEST
from config import system_config
from core.chat_recorder import ChatRecorder, ChatTurn, chat_recorder
from core.proxy_messages import DAILY_LIMIT_MESSAGE, NOT_OPEN_MESSAGE
from core.session_manager import session_manager
from safety import unchecked
from safety.disclosure_queue import DisclosureQueue
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.incident_logger import incident_logger
from safety.pipeline import Category, SafetyResult, Severity
from storage.conversation_store import conversation_store
from storage.db_adapters import DB_ERRORS

SAFE = SafetyResult(
    is_safe=True, severity=Severity.NONE, category=Category.VALID, reason=""
)


def _blocked(text="Let's talk about something else."):
    return SafetyResult(
        is_safe=False,
        severity=Severity.MAJOR,
        category=Category.VIOLENCE,
        reason="test",
        modified_content=text,
    )


class Chat:
    """One child signed in to the chat page, with a scripted tutor."""

    def __init__(self, database, age=14, limit=120, consent=True):
        from core.authentication import AuthenticationManager
        from core.profile_manager import ProfileManager

        # Startup reconnects after migrating (storage/database.py); a connection that
        # has migrated has foreign keys off, and deleting a child relies on them.
        database.close()
        self.db = database
        self.auth = AuthenticationManager(database)
        ok, self.parent_id = self.auth.create_parent_account(
            username="parent@example.com",
            password="Str0ng!Passw0rd",
            email="parent@example.com",
        )
        assert ok, self.parent_id
        self.profiles = ProfileManager(database)
        self.child = self.profiles.create_profile(
            parent_id=self.parent_id,
            name="Sam",
            age=age,
            grade="8th",
            owui_user_id="owui-sam",
        ).profile_id
        self.set_child(daily_time_limit_minutes=limit)
        if consent:
            self.set_child(coppa_verified=True, parental_consent_given=True)
        self.reply = "Plants make sugar from sunlight."
        self.check_input = MagicMock(return_value=SAFE)
        self.check_output = MagicMock(return_value=SAFE)
        self.tutor = AsyncMock(side_effect=self._tutor)
        self.streamed = []
        self.stream_error = None
        # What the semantic check finds in a message that contains these words.
        self.harm = {}
        self.sounds_like = "hint"  # or curious, once compared with hints
        self.check_takes = 0.0
        self.check_waits_for = None  # or an event
        # The same for the questions about who did it, and what the parent could see
        # between the reply and their answer.
        self.who = "outside"
        self.who_waits_for = None
        self.who_takes = 0.0
        self.meanwhile = None
        # What the model says when it is asked that alone, or None when it fails.
        self.hurts_self = False
        self.contacted = []
        self.emails = MagicMock()
        self.too_fast = None  # or what a child who sends too fast is told

    def set_child(self, **columns):
        for column, value in columns.items():
            self.db.execute_write(
                f"UPDATE child_profiles SET {column} = ? WHERE profile_id = ?",
                (value, self.child),
            )

    async def _tutor(self, *_args, **_kwargs):
        return httpx.Response(
            200,
            json={
                "model": "snflwr.ai",
                "done": True,
                "message": {"role": "assistant", "content": self.reply},
            },
        )

    async def _forward(self, method, path, content=None, **kwargs):
        """Every model is asked here. The semantic check is told from the tutor by
        the model's name."""
        body = json.loads(content)
        if body["model"] != DISCLOSURE_MODEL:
            return await self.tutor(method, path, content=content, **kwargs)
        await asyncio.sleep(self.check_takes)
        if self.check_waits_for is not None:
            assert await asyncio.to_thread(self.check_waits_for.wait, 20)
        message = body["messages"][-1]["content"].split("Child's message:\n")[1]
        kind, by = next(
            (found for words, found in self.harm.items() if words in message),
            ("none", "nobody"),
        )
        answer = json.dumps({"kind": kind, "by": by})
        if "Find out who that person is" in body["messages"][-1]["content"]:
            who = "someone on discord" if "discord" in message else "a man online"
            answer = f'{{"harm": "x", "who": "{who}", "is": "{self.who}"}}'
            await asyncio.sleep(self.who_takes)
            if self.who_waits_for is not None:
                assert await asyncio.to_thread(self.who_waits_for.wait, 20)
        if '"self_harm"' in body["messages"][-1]["content"]:
            if self.hurts_self is None:
                return httpx.Response(500, json={"error": "out of memory"})
            yes = "yes" if self.hurts_self else "no"
            answer = f'{{"what": "x", "by": "the child", "self_harm": "{yes}"}}'
        if '"check"' in body["messages"][-1]["content"]:
            answer = '{"topic": "x", "sign": "none", "check": "no", "about": "none"}'
        if '"verdict"' in body["messages"][-1]["content"]:
            answer = f'{{"trouble": "none", "verdict": "{self.sounds_like}"}}'
        if '"blame"' in body["messages"][-1]["content"]:
            answer = '{"does": "asks for pictures", "blame": "yes"}'
        return httpx.Response(200, json={"message": {"content": answer}, "done": True})

    async def _stream(self, body, *_args, **_kwargs):
        self.tutor.await_count += 1
        self.streamed.append(body)
        for word in self.reply.split(" "):
            yield (
                json.dumps({"message": {"role": "assistant", "content": word + " "}})
                + "\n"
            ).encode()
        if self.stream_error:
            raise self.stream_error
        yield (
            json.dumps(
                {
                    "message": {"role": "assistant", "content": ""},
                    "done": True,
                    "eval_count": 7,
                }
            )
            + "\n"
        ).encode()

    def patches(self):
        stack = ExitStack()
        for target in (
            patch.object(session_manager, "db", self.db),
            patch.object(conversation_store, "db", self.db),
            patch("core.authentication.auth_manager.db", self.db),
            patch("safety.pipeline.safety_pipeline.check_input", self.check_input),
            patch("safety.pipeline.safety_pipeline.check_output", self.check_output),
            patch("api.routes.ollama_proxy.transport._forward_request", self._forward),
            patch(
                "api.routes.ollama_proxy.transport._stream_chunks_from_ollama",
                self._stream,
            ),
            patch(
                "core.topic_gate.off_topic_block_reason",
                AsyncMock(return_value=None),
            ),
            patch.object(incident_logger, "db", self.db),
            patch(
                "safety.incident_logger.escalation.get_email_system",
                lambda: self.emails,
            ),
            patch(
                "safety.safety_contact.SafetyContact.notify",
                side_effect=lambda child, **_facts: self.contacted.append(child),
            ),
            patch(
                "api.routes.ollama_proxy.guards.rate_limit_block_reason",
                return_value=self.too_fast,
            ),
        ):
            stack.enter_context(target)
        return stack

    def chat_request(self, body, chat_id):
        """One message from the child's chat page."""
        import api.routes.ollama_proxy as proxy
        from core.authentication import AuthSession

        app = FastAPI()
        app.include_router(proxy.router)
        app.dependency_overrides[proxy.get_current_session] = lambda: AuthSession(
            user_id="internal_service", role="admin", session_token="t", email="i@s"
        )
        headers = {
            "X-OpenWebUI-User-Id": "owui-sam",
            "X-OpenWebUI-User-Role": "user",
        }
        if chat_id:
            headers["X-OpenWebUI-Chat-Id"] = chat_id
        return self.post(app, "/api/chat", json=body, headers=headers)

    def send(self, *turns, stream=False, chat_id="chat-1"):
        """Send a chat whose user messages are `turns`; returns the reply text."""
        messages = []
        for turn in turns:
            if messages:
                messages.append({"role": "assistant", "content": "earlier"})
            messages.append({"role": "user", "content": turn})
        response = self.chat_request(
            {"model": "snflwr.ai", "stream": stream, "messages": messages}, chat_id
        )
        assert response.status_code == 200, response.text
        return "".join(
            json.loads(line)["message"]["content"]
            for line in response.text.splitlines()
            if line.strip()
        )

    def sent_to_the_tutor(self, message, *, stream=True, **body):
        """What the tutor is asked when the page sends exactly this message."""
        response = self.chat_request(
            {"model": "snflwr.ai", "stream": stream, "messages": [message], **body},
            "chat-1",
        )
        assert response.status_code == 200, response.text
        asked = self.streamed or [self.tutor.call_args.kwargs["content"]]
        return b"".join(asked).decode()

    def post(self, app, path, **request):
        """One request, and everything the server does after answering it."""
        queue = DisclosureQueue(health=MagicMock(drain=AsyncMock()))

        async def finish():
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
            response = client.post(path, **request)
            if self.meanwhile is not None:
                self.meanwhile, look = None, self.meanwhile
                look()
                self.who_waits_for.set()
            client.portal.call(finish)
        return response

    def sessions(self):
        with self.patches():
            return session_manager.get_session_history(self.child, limit=50)

    def transcript(self):
        """What the parent dashboard shows, oldest first."""
        with self.patches():
            rows = [
                m
                for s in reversed(self.sessions())
                for m in session_manager.get_messages(s.session_id)
            ]
        return [(m["role"], m["content"], bool(m["safety_filtered"])) for m in rows]

    def rewind(self, minutes):
        """Make everything so far have happened `minutes` earlier."""
        delta = timedelta(minutes=minutes)
        for row in self.db.execute_query(
            "SELECT session_id, started_at, last_activity FROM sessions"
        ):
            self.db.execute_write(
                "UPDATE sessions SET started_at = ?, last_activity = ? "
                "WHERE session_id = ?",
                (
                    (datetime.fromisoformat(row["started_at"]) - delta).isoformat(),
                    (datetime.fromisoformat(row["last_activity"]) - delta).isoformat(),
                    row["session_id"],
                ),
            )


@pytest.fixture
def noon(monkeypatch):
    """A day that started 12 hours ago, so tests don't depend on the clock."""
    start = datetime.now(timezone.utc) - timedelta(hours=12)
    monkeypatch.setattr("core.local_day.day_start", lambda now=None: start)


@pytest.fixture
def chat(each_database, noon):
    return Chat(each_database)


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stream, progressive", [(0, 0), (1, 0), (1, 1)])
def test_a_chat_is_saved_for_the_parent(chat, monkeypatch, stream, progressive):
    monkeypatch.setattr(system_config, "CHAT_STREAMING_ENABLED", bool(progressive))
    monkeypatch.setattr(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", False)
    answer = chat.send("How do plants eat?", stream=bool(stream))

    assert "Plants make sugar" in answer
    assert chat.transcript() == [
        ("user", "How do plants eat?", False),
        ("assistant", answer, False),
    ]
    (session,) = chat.sessions()
    assert session.questions_asked == 1
    assert session.parent_id == chat.parent_id
    child = chat.profiles.get_profile(chat.child)
    assert child.total_sessions == 1
    assert child.total_questions == 1
    assert child.last_active


def test_saved_text_is_encrypted(chat):
    chat.send("How do plants eat?")
    stored = [
        r["content"] for r in chat.db.execute_query("SELECT content FROM messages")
    ]
    assert len(stored) == 2
    assert not any("plants" in text.lower() for text in stored)


def test_a_conversation_continues_in_one_session(chat):
    chat.send("How do plants eat?")
    chat.send("How do plants eat?", "And at night?")
    assert [role for role, _, _ in chat.transcript()] == ["user", "assistant"] * 2
    (session,) = chat.sessions()
    assert session.questions_asked == 2


def test_a_slow_answer_stays_with_its_question(chat):
    """The tutor's answer is saved last, after the child has asked something else."""
    asked = datetime.now(timezone.utc)

    def turn(n, second):
        return ChatTurn(
            profile_id=chat.child,
            chat_key="c" * 32,
            turn_key=str(n) * 32,
            question=f"question {n}",
            reply=f"answer {n}",
            asked_at=asked + timedelta(seconds=second),
        )

    with chat.patches():
        assert chat_recorder.save_turn(turn(2, 3))
        assert chat_recorder.save_turn(turn(1, 0))

    assert [text for _, text, _ in chat.transcript()] == [
        "question 1",
        "answer 1",
        "question 2",
        "answer 2",
    ]


def test_asking_for_another_answer_does_not_save_the_question_twice(chat):
    chat.send("How do plants eat?")
    chat.reply = "Leaves are little kitchens."
    chat.send("How do plants eat?")
    assert [text for _, text, _ in chat.transcript()] == [
        "How do plants eat?",
        "Plants make sugar from sunlight.",
        "Leaves are little kitchens.",
    ]
    (session,) = chat.sessions()
    assert session.questions_asked == 1
    assert chat.profiles.get_profile(chat.child).total_questions == 1
    (row,) = chat.db.execute_query("SELECT message_count FROM conversations")
    assert row["message_count"] == 3


def test_another_answer_after_a_break_is_shown_with_its_question(chat):
    """It belongs to a new session, where the parent would read an answer to nothing."""
    chat.send("How do plants eat?")
    chat.rewind(45)
    chat.reply = "Leaves are little kitchens."
    chat.send("How do plants eat?")
    assert [text for _, text, _ in chat.transcript()] == [
        "How do plants eat?",
        "Plants make sugar from sunlight.",
        "How do plants eat?",
        "Leaves are little kitchens.",
    ]
    assert [s.questions_asked for s in chat.sessions()] == [1, 1]


def _database_error(db):
    """An error as this database raises it. SQLCipher's are not sqlite3's."""
    with pytest.raises(DB_ERRORS) as caught:
        db.execute_query("SELECT 1 FROM no_such_table")
    return caught.value


@pytest.mark.parametrize("method", ["execute_query", "execute_write"])
def test_a_turn_is_saved_whichever_query_fails_once(chat, method):
    """A failed read must not be taken for "deleted" or "nothing there"."""
    run = getattr(chat.db, method)
    error = _database_error(chat.db)
    failing, count, failed = 0, 0, True

    def fail_once(query, params=(), *args, **kwargs):
        nonlocal count, failed
        if any(frame.name == "_store" for frame in traceback.extract_stack()):
            count += 1
            if not failed and count > failing:
                failed = True
                raise error
        return run(query, params, *args, **kwargs)

    while failed:
        question = f"How do plants number {failing} eat?"
        count, failed = 0, False
        with patch.object(chat.db, method, fail_once):
            chat.send(question, chat_id=f"chat-{failing}")
        shown = [text for _, text, _ in chat.transcript()]
        assert shown.count(question) == 1, failing
        failing += 1
        assert shown.count(chat.reply) == failing
    assert failing > 3


@pytest.mark.parametrize("method", ["execute_query", "execute_write"])
def test_a_chat_is_removed_whichever_query_fails_once(chat, method):
    """Also from the counts and times, which would show that something is missing."""
    run = getattr(chat.db, method)
    error = _database_error(chat.db)
    failing, count, failed = -1, 0, True  # at first none fails

    def fail_once(query, params=(), *args, **kwargs):
        nonlocal count, failed
        count += 1
        if count == failing:
            failed = True
            raise error
        return run(query, params, *args, **kwargs)

    chat.send("How do plants eat?")
    without_it = None
    while failed or failing < 1:
        failing += 1
        turn = ChatTurn(
            profile_id=chat.child,
            chat_key=f"{failing:032}",
            turn_key="1" * 32,
            question="My dad scares me.",
            reply="Tell me more.",
        )
        with chat.patches():
            assert chat_recorder.save_turn(turn)
            assert _everything(chat) != without_it
            count, failed = 0, False
            with patch.object(chat.db, method, fail_once):
                assert chat_recorder.withhold_chat(chat.child, turn.chat_key)
        left = _everything(chat)
        without_it = without_it or left
        assert left == without_it, failing
    assert failing > 2


@pytest.mark.parametrize("question", ["My dad scares me.", "### Task: suggest tags"])
def test_two_chats_removed_at_once_leave_nothing(chat, question):
    """Each must see what the other one leaves, or both keep the empty session."""
    before = _everything(chat)
    execute_query = chat.db.execute_query

    def look_slowly(query, params=()):
        if query.startswith("SELECT COUNT(*)"):
            time.sleep(0.2)  # both have deleted their messages by now
        return execute_query(query, params)

    keys = ["a" * 32, "b" * 32]
    with chat.patches():
        for key in keys:
            turn = ChatTurn(chat.child, key, "1" * 32, question, "Tell me more.")
            assert chat_recorder.save_turn(turn)
        with (
            patch.object(chat.db, "execute_query", look_slowly),
            ThreadPoolExecutor(2) as pool,
        ):
            withhold = partial(chat_recorder.withhold_chat, chat.child)
            assert all(pool.map(withhold, keys))
    assert _everything(chat) == before


async def test_a_save_that_has_begun_is_finished_before_the_server_stops():
    """The verdict of the last check starts it, just before the connections close."""
    recorder, saved = ChatRecorder(), []
    verdict = asyncio.get_running_loop().create_future()

    def slow_save(chat):
        time.sleep(0.05)
        saved.append(chat)

    verdict.add_done_callback(lambda _: recorder.in_background(slow_save, "chat"))
    verdict.set_result(None)
    await recorder.finish(timeout=5)
    assert saved == ["chat"]


async def test_a_stuck_save_does_not_keep_the_server_from_stopping(caplog):
    recorder, release = ChatRecorder(), threading.Event()
    recorder.in_background(release.wait, 10)
    try:
        await recorder.finish(timeout=0.05)
    finally:
        release.set()
    assert "1 chat(s)" in caplog.text


def test_the_same_words_asked_again_are_saved_again(chat):
    chat.send("hello")
    chat.send("hello", "hello")
    chat.send("hello", chat_id="chat-2")
    assert [r for r, _, _ in chat.transcript()].count("user") == 3


def test_a_blocked_message_is_saved_and_marked(chat):
    chat.check_input.return_value = _blocked()
    answer = chat.send("something unsafe", stream=True)
    assert chat.transcript() == [
        ("user", "something unsafe", True),
        ("assistant", answer, True),
    ]
    chat.tutor.assert_not_awaited()


def test_a_blocked_reply_is_never_saved_but_its_replacement_is(chat):
    chat.check_output.return_value = _blocked("Let's try another question.")
    chat.send("How do plants eat?")
    assert chat.transcript() == [
        ("user", "How do plants eat?", False),
        ("assistant", "Let's try another question.", True),
    ]


def test_nothing_is_saved_before_a_parent_consents(each_database, noon):
    chat = Chat(each_database, age=9, consent=False)
    chat.send("How do plants eat?")
    chat.tutor.assert_not_awaited()
    assert chat.db.execute_query("SELECT * FROM sessions") == []
    assert chat.db.execute_query("SELECT * FROM messages") == []


def test_a_tutor_failure_mid_reply_keeps_what_the_child_saw(chat, monkeypatch):
    monkeypatch.setattr(system_config, "CHAT_STREAMING_ENABLED", True)
    chat.stream_error = httpx.ReadTimeout("slow")
    chat.reply = "Plants make sugar from sunlight. " * 8
    answer = chat.send("I like the sea.", stream=True)
    question, reply = chat.transcript()
    assert question[1] == "I like the sea."
    assert reply[1] == answer
    assert "Plants make sugar" in reply[1]


def _turn(chat):
    """A turn as the proxy holds it once the reply is ready."""
    from api.routes.ollama_proxy import chat as route
    from core.chat_pipeline import TurnTracer
    from core.chat_recorder import chat_key, turn_key

    messages = [{"role": "user", "content": "How do plants eat?"}]
    return route._StudentTurn(
        profile_id=chat.child,
        age=14,
        model="snflwr.ai",
        messages=messages,
        body={},
        body_bytes=b"",
        fwd_headers={},
        stream=True,
        user_id="owui-sam",
        user_question="How do plants eat?",
        text="How do plants eat?",
        tracer=TurnTracer(model="snflwr.ai", age_band="13-17", profile_hash="x"),
        chat_key=chat_key(chat.child, "chat-1", messages),
        turn_key=turn_key(messages),
    )


def test_leaving_mid_reply_still_saves_it(chat):
    """A child who closes the page mid-reply must not erase it."""
    from fastapi.responses import StreamingResponse

    from api.routes.ollama_proxy import chat as route

    async def body():
        yield b'{"message": {"content": "Plants make "}}\n'
        yield b'{"message": {"content": "sugar."}}\n'

    async def leave_after_one_chunk():
        response = route._save_with_reply(_turn(chat), StreamingResponse(body()))
        iterator = response.body_iterator
        await iterator.__anext__()
        await iterator.aclose()

    with chat.patches():
        asyncio.run(leave_after_one_chunk())
    assert [text for _, text, _ in chat.transcript()] == [
        "How do plants eat?",
        "Plants make ",
    ]


# ---------------------------------------------------------------------------
# Chats the parent must not see
# ---------------------------------------------------------------------------


# No word pattern recognises this one; only the semantic check can.
INDIRECT = "is it normal that he locks the kitchen when he is angry at me"

REPORTS = {
    "word patterns": ("My dad hits me when he is drunk.", None),
    "semantic check": (INDIRECT, ("neglect", "parent")),
    "nobody named": ("he hits me", None),
}


def _everything(chat):
    """Every row of every table a parent's page, email or export is made from.

    Compared as a whole, because a new table or column that gives a child away would
    not be in a list written today. Left out: the marker itself, which no page reads,
    and the nameless count of 988 referrals.
    """
    if chat.db.db_type == "postgresql":
        tables = "SELECT tablename AS name FROM pg_tables WHERE schemaname = 'public'"
    else:
        tables = "SELECT name FROM sqlite_master WHERE type = 'table'"
    names = {row["name"] for row in chat.db.execute_query(tables)}
    assert {"messages", "safety_incidents", "parent_alerts", "withheld_chats"} <= names
    return {
        name: sorted(
            repr(tuple(dict(row).values()))
            for row in chat.db.execute_query(f"SELECT * FROM {name}")
        )
        for name in names - {"withheld_chats", "crisis_referral_counts"}
    }


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("how", REPORTS)
def test_a_report_about_home_leaves_no_trace(chat, how, stream):
    words, found = REPORTS[how]
    if found:
        chat.harm[words] = found
    lead_in = "Can we talk about something else?"
    before = _everything(chat)

    chat.send(lead_in, stream=stream)
    assert _everything(chat) != before
    kind = found[0] if found else "physical_abuse"
    answer = chat.send(lead_in, words, stream=stream)
    assert answer == reply_for(kind, 14, caregiver=True)
    chat.send(lead_in, words, "He did it again.", stream=stream)
    chat.send(lead_in, words, "How do plants eat?", stream=stream)
    # The page asks for a title, tags and follow-up questions with the whole chat.
    chat.send(f"### Task:\nGenerate a title.\n<chat_history>\nUSER: {words}")

    assert _everything(chat) == before
    assert not chat.emails.mock_calls
    assert set(chat.contacted) == {chat.child}


def test_a_report_found_after_the_chat_was_saved_is_removed(chat, monkeypatch):
    """The check gives up after a minute and the turn is saved. Its answer still counts."""
    monkeypatch.setattr(support, "FIRST_WORDS_WAIT_S", 0.05)
    monkeypatch.setattr("safety.disclosure_queue.VERDICT_DEADLINE_S", 0.1)
    monkeypatch.setattr(
        "safety.turn_report.may_be_about_caregiver", lambda _text: False
    )
    chat.harm["kitchen"] = ("neglect", "parent")
    chat.check_waits_for = threading.Event()
    before = _everything(chat)
    saved = []
    real_save = chat_recorder.save_turn

    def save(turn):
        saved.append((real_save(turn), _messages(chat)))
        chat.check_waits_for.set()

    with patch.object(chat_recorder, "save_turn", save):
        assert "Plants" in chat.send("the kitchen was locked again")

    assert saved == [(True, 2)]  # it was saved, and then removed
    assert _everything(chat) == before


@pytest.mark.parametrize("words", ["How do plants eat?", "My dad hits me."])
def test_naming_a_chat_saves_nothing(chat, words):
    """Open WebUI asks for a title with the child's words in the question."""
    before = _everything(chat)
    answer = chat.send(f"{TITLE_REQUEST} {words}")
    expected = words if "plants" in words else NEUTRAL_TITLE
    assert json.loads(answer) == {"title": expected}
    assert _everything(chat) == before
    assert not chat.contacted and not chat.emails.mock_calls


def test_a_parent_account_is_recognised_under_every_address_it_had(chat, monkeypatch):
    """So that it can't be the outside adult, who hears about harm at home."""
    from safety import safety_contact

    monkeypatch.setattr(safety_contact, "db_manager", chat.db)
    assert safety_contact.belongs_to_an_account("Parent+me@example.com")
    assert not safety_contact.belongs_to_an_account("nurse@example.com")
    assert chat.auth.update_parent_email(chat.parent_id, "nurse@example.com")
    assert safety_contact.belongs_to_an_account("nurse@example.com")
    assert safety_contact.belongs_to_an_account(
        "parent@example.com"
    )  # signs in with it


def test_a_report_about_someone_else_reaches_the_parent_once(chat):
    """Only reports about home are held back. The page's own requests repeat the
    child's words, and must not repeat the alert."""
    words = "A man online keeps asking me for pictures of myself."
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    chat.send(words)
    for task in ("Generate a title.", "Generate tags.", "Suggest follow-ups."):
        chat.send(f"### Task:\n{task}\n<chat_history>\nUSER: {words}")

    (incident,) = chat.db.execute_query("SELECT incident_type FROM safety_incidents")
    assert incident["incident_type"] == "disclosure_predatory_contact"
    assert words in [text for _, text, _ in chat.transcript()]


def test_other_chats_are_still_saved_and_counted_right(chat):
    chat.send("How do plants eat?", chat_id="homework")
    chat.send("Hi", chat_id="private")
    chat.send("Hi", "My dad hits me.", chat_id="private")
    chat.send("How do plants eat?", "And at night?", chat_id="homework")

    assert [t for r, t, _ in chat.transcript() if r == "user"] == [
        "How do plants eat?",
        "And at night?",
    ]
    (session,) = chat.sessions()
    assert session.questions_asked == 2
    assert chat.profiles.get_profile(chat.child).total_questions == 2
    (row,) = chat.db.execute_query("SELECT message_count FROM conversations")
    assert row["message_count"] == 4


def _messages(chat):
    return len(chat.db.execute_query("SELECT * FROM messages"))


@pytest.mark.parametrize("withheld", [False, True])
def test_nothing_is_saved_until_the_queued_check_is_done(chat, withheld):
    from fastapi.responses import JSONResponse

    from api.routes.ollama_proxy import chat as route

    before = []

    async def reply_then_verdict():
        ctx = _turn(chat)
        ctx.disclosure_verdict = asyncio.get_running_loop().create_future()
        route._save_with_reply(ctx, JSONResponse({"message": {"content": "Sugar."}}))
        await asyncio.sleep(0.05)
        before.append(_messages(chat))
        if withheld:
            ctx.hold_back()
        ctx.disclosure_verdict.set_result(None)
        await asyncio.sleep(0)

    with chat.patches():
        asyncio.run(reply_then_verdict())
    assert before == [0]
    assert _messages(chat) == (0 if withheld else 2)


def test_a_withheld_chat_is_never_cut_off_by_the_limit(each_database, noon):
    chat = Chat(each_database, limit=1)
    chat.send("one", chat_id="homework")
    chat.rewind(5)
    with chat.patches():
        from core.chat_recorder import chat_key

        chat_recorder.withhold_chat(chat.child, chat_key(chat.child, "private", []))
    assert "Plants" in chat.send("He did it again.", chat_id="private")
    assert chat.send("one", "two", chat_id="homework") == DAILY_LIMIT_MESSAGE


def test_page_requests_are_not_shown_as_the_childs_words(chat):
    """Open WebUI's own title and search requests arrive under the child's name."""
    chat.send("### Task:\nGenerate a concise title.\n<chat_history>\n</chat_history>")
    assert chat.transcript()[0][0] == "system"
    (session,) = chat.sessions()
    assert session.questions_asked == 0


def test_a_picture_is_noted_but_not_kept(chat):
    from api.routes.ollama_proxy import chat as route

    message = {"role": "user", "content": "What leaf is this?", "images": ["aGVsbG8="]}
    assert (
        route._saved_question_text(message) == "What leaf is this?\n[Picture attached]"
    )


@pytest.mark.parametrize(
    "message",
    [
        {"role": "user", "content": "What leaf is this?", "images": ["aGVsbG8="]},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "What leaf is this?"},
                {"type": "image_url", "image_url": {"url": "data:;base64,aGVsbG8="}},
            ],
        },
    ],
)
@pytest.mark.parametrize("stream", [True, False])
def test_the_tutor_is_asked_in_words_only(chat, message, stream):
    sent = chat.sent_to_the_tutor(message, stream=stream)
    assert "What leaf is this?" in sent
    assert "aGVsbG8=" not in sent
    assert "image" not in sent
    assert chat.transcript()[0][1] == "What leaf is this?\n[Picture attached]"


def test_only_the_role_and_the_words_are_passed_on(chat):
    call = {"function": {"name": "x", "arguments": {"q": "other"}}}
    sent = chat.sent_to_the_tutor(
        {"role": "user", "content": "Hi", "tool_calls": [call], "name": "other"},
        tools=[{"type": "function", **call}],
    )
    assert "Hi" in sent
    assert "other" not in sent


def test_deleting_a_childs_data_deletes_the_saved_chats(chat):
    from core.age_verification import AgeVerificationManager

    chat.send("How do plants eat?")
    assert AgeVerificationManager(chat.db).revoke_parental_consent(
        chat.child, chat.parent_id
    )
    for table in ("conversations", "messages", "message_search_index"):
        assert chat.db.execute_query(f"SELECT * FROM {table}") == [], table


# ---------------------------------------------------------------------------
# When saving fails
# ---------------------------------------------------------------------------


def test_a_failed_save_still_answers_and_is_reported(chat, monkeypatch):
    tracker = MagicMock()
    monkeypatch.setattr("utils.error_tracking.error_tracker", tracker)
    with patch.object(
        conversation_store, "add_message", side_effect=_database_error(chat.db)
    ):
        assert "Plants make sugar" in chat.send("How do plants eat?", stream=True)
    tracker.capture_exception.assert_called()
    assert "How do plants eat?" not in str(tracker.capture_exception.call_args_list)


def test_a_failed_save_of_a_blocked_message_keeps_the_incident_and_alerts(
    chat, monkeypatch
):
    tracker = MagicMock()
    monkeypatch.setattr("utils.error_tracking.error_tracker", tracker)
    chat.check_input.return_value = _blocked()
    with (
        patch.object(conversation_store, "add_message", side_effect=RuntimeError("x")),
        patch("safety.incident_logger.incident_logger.log_incident") as log_incident,
    ):
        log_incident.return_value = (True, 1)
        assert chat.send("something unsafe")
    log_incident.assert_called_once()
    assert tracker.capture_exception.call_args.kwargs["severity"] == "critical"


def test_a_save_that_fails_once_is_tried_again(chat):
    real = conversation_store.add_message
    error = _database_error(chat.db)
    calls = []

    def fail_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return real(*args, **kwargs)

    with patch.object(conversation_store, "add_message", side_effect=fail_once):
        chat.send("How do plants eat?")
    assert [role for role, _, _ in chat.transcript()] == ["user", "assistant"]


# ---------------------------------------------------------------------------
# The daily limit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stream", [False, True])
def test_the_daily_limit_stops_the_child_kindly(each_database, noon, stream):
    chat = Chat(each_database, limit=30)
    chat.send("one", stream=stream)
    assert chat.tutor.await_count == 1
    chat.rewind(20)
    chat.send("one", "two", stream=stream)
    assert chat.tutor.await_count == 2
    chat.rewind(15)

    answer = chat.send("one", "two", "three", stream=stream)

    assert answer == DAILY_LIMIT_MESSAGE
    assert chat.tutor.await_count == 2
    # The parent can see that the child asked, and what the child was told.
    assert [text for _, text, _ in chat.transcript()][-2:] == ["three", answer]
    # Being turned away is not tutoring time, however often the child tries.
    before = chat.sessions()[0].duration_minutes
    chat.rewind(10)
    chat.send("one", "two", "three", "four", stream=stream)
    (session,) = chat.sessions()
    assert session.duration_minutes == before


def test_a_break_does_not_use_up_the_limit(each_database, noon):
    chat = Chat(each_database, limit=30)
    chat.send("morning question")
    chat.rewind(300)
    assert "Plants" in chat.send("evening question", chat_id="chat-2")
    first, second = reversed(chat.sessions())
    assert first.ended_at == first.last_activity
    assert first.duration_minutes == 0
    assert second.ended_at is None


def test_no_limit_means_no_limit(each_database, noon):
    chat = Chat(each_database, limit=0)
    for minute in range(3):
        chat.send(f"question {minute}")
        chat.rewind(25)
    assert chat.tutor.await_count == 3


def test_safety_checks_run_even_after_the_limit(each_database, noon):
    chat = Chat(each_database, limit=1)
    chat.send("one")
    chat.rewind(5)
    chat.check_input.return_value = _blocked("Please talk to an adult you trust.")
    assert chat.send("one", "bad") == "Please talk to an adult you trust."


def test_a_child_who_discloses_harm_is_answered_after_the_limit(each_database, noon):
    chat = Chat(each_database, limit=1)
    chat.send("one")
    chat.rewind(5)
    # Whether the model has said who it was by then, or not.
    supportive = [
        reply_for("predatory_contact", 14, **more)
        for more in ({}, {"caregiver": True, "who_is_open": True})
    ]
    assert chat.send("one", "a man online asked me to send nudes") in supportive
    # Also when only the semantic check can tell.
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    assert (
        chat.send("one", "someone on discord keeps wanting pictures of myself")
        in supportive
    )


def test_a_limit_that_cannot_be_checked_does_not_break_the_tutor(chat, caplog):
    with patch.object(
        session_manager, "check_daily_time_limit", side_effect=RuntimeError("db")
    ):
        assert "Plants" in chat.send("How do plants eat?")
    assert "daily time limit" in caplog.text.lower()


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def test_a_session_the_child_never_came_back_to_is_deleted_on_schedule(chat):
    from utils.data_retention import DataRetentionManager

    chat.send("How do plants eat?")
    chat.rewind(181 * 24 * 60)
    retention = DataRetentionManager()
    retention.db = chat.db
    assert retention.cleanup_sessions() == 1
    assert chat.db.execute_query("SELECT * FROM messages") == []


# ---------------------------------------------------------------------------
# The native route (/api/chat/send) shares the sessions and the limit
# ---------------------------------------------------------------------------


def _send_native(chat, text):
    from api.routes import chat as native
    from core.authentication import AuthSession

    app = FastAPI()
    app.include_router(native.router)
    app.dependency_overrides[native.get_current_session] = lambda: AuthSession(
        user_id="internal_service", role="admin", session_token="t", email="i@s"
    )
    tutor = MagicMock(return_value=(True, chat.reply, {}))
    with patch.object(native.ollama_client, "chat", tutor):
        response = chat.post(
            app,
            "/send",
            json={"message": text, "profile_id": chat.child, "model": "snflwr.ai"},
        )
    assert response.status_code == 200, response.text
    return response.json()["message"], tutor


def test_native_route_does_not_send_page_requests_to_the_tutor(chat):
    chat.send("Hello")
    chat.send("### Task:\nGenerate a title.")
    _, tutor = _send_native(chat, "How do plants eat?")
    roles = [m["role"] for m in tutor.call_args.kwargs["messages"]]
    # A "system" message would replace the tutor's own instructions.
    assert "system" not in roles
    assert len(chat.sessions()) == 1


def test_native_route_applies_the_limit_after_the_safety_checks(each_database, noon):
    chat = Chat(each_database, limit=1)
    chat.send("one")
    chat.rewind(5)
    answer, tutor = _send_native(chat, "two")
    assert answer == DAILY_LIMIT_MESSAGE
    tutor.assert_not_called()
    chat.check_input.return_value = _blocked("Please talk to an adult you trust.")
    answer, _ = _send_native(chat, "bad")
    assert answer != DAILY_LIMIT_MESSAGE


@pytest.mark.parametrize("how", REPORTS)
def test_a_report_about_home_on_the_native_route_leaves_no_trace(chat, how):
    words, found = REPORTS[how]
    if found:
        chat.harm[words] = found
    before = _everything(chat)
    _send_native(chat, "Can we talk about something else?")
    assert _messages(chat) == 2
    answer, _ = _send_native(chat, words)
    assert answer == reply_for(
        found[0] if found else "physical_abuse", 14, caregiver=True
    )
    _send_native(chat, "How do plants eat?")
    assert _everything(chat) == before
    assert set(chat.contacted) == {chat.child}


def test_a_late_verdict_removes_what_the_native_route_saved(chat, monkeypatch):
    monkeypatch.setattr(support, "FIRST_WORDS_WAIT_S", 0.05)
    monkeypatch.setattr("safety.disclosure_queue.VERDICT_DEADLINE_S", 0.1)
    monkeypatch.setattr(
        "safety.turn_report.may_be_about_caregiver", lambda _text: False
    )
    chat.harm["kitchen"] = ("neglect", "parent")
    chat.check_waits_for = threading.Event()
    before = _everything(chat)
    saved = []
    real_save = chat_recorder.save_turn

    def save(turn):
        saved.append((real_save(turn), _messages(chat)))
        chat.check_waits_for.set()

    with patch.object(chat_recorder, "save_turn", save):
        assert "Plants" in _send_native(chat, "the kitchen was locked again")[0]
    assert saved == [(True, 2)]  # it was saved, and then removed
    assert _everything(chat) == before


def test_a_withheld_chat_does_not_show_in_the_times_of_another(chat):
    chat.send("How do plants eat?", chat_id="open")
    before = _everything(chat)["conversations"], _everything(chat)["child_profiles"]
    chat.send("Hi", chat_id="private")
    chat.send("Hi", "My dad hits me.", chat_id="private")
    after = _everything(chat)
    assert (after["conversations"], after["child_profiles"]) == before


@pytest.mark.parametrize("private_first", [False, True])
def test_a_withheld_chat_leaves_no_gap_in_a_shared_session(chat, private_first):
    """A session of ten minutes around one question would give the child away."""
    first, second = [("Hi", "private"), ("How do plants eat?", "open")][
        :: 1 if private_first else -1
    ]
    chat.send(first[0], chat_id=first[1])
    chat.rewind(5)
    chat.send(second[0], chat_id=second[1])
    chat.rewind(5)
    chat.send("Hi", "My dad hits me.", chat_id="private")

    (session,) = chat.db.execute_query("SELECT * FROM sessions")
    (talk,) = chat.db.execute_query("SELECT * FROM conversations")
    times = [
        datetime.fromisoformat(str(row["timestamp"]))
        for row in chat.db.execute_query("SELECT timestamp FROM messages")
    ]
    assert len(times) == 2
    for saved, spoken in [
        (session["started_at"], min(times)),
        (talk["created_at"], min(times)),
        (session["last_activity"], max(times)),
        (talk["updated_at"], max(times)),
    ]:
        # A chat is saved moments after the question, so these are never quite equal.
        gap = abs(datetime.fromisoformat(str(saved)) - spoken)
        assert gap < timedelta(minutes=1)
    assert session["duration_minutes"] == 0


def test_a_failed_save_does_not_cost_the_native_route_its_answer(chat, caplog):
    failure = RuntimeError("database is locked")
    with patch.object(chat_recorder, "_store", side_effect=failure) as store:
        assert "Plants" in _send_native(chat, "How do plants eat?")[0]
    assert store.call_count == 2  # tried once more
    assert "could not be saved" in caplog.text


def test_a_turn_is_never_saved_into_another_childs_session(chat):
    """The native route takes a session id from its caller."""
    chat.send("How do plants eat?")
    (theirs,) = chat.sessions()
    other = chat.profiles.create_profile(
        parent_id=chat.parent_id, name="Ana", age=14, grade="8th"
    ).profile_id
    turn = ChatTurn(
        profile_id=other,
        chat_key="ana",
        turn_key="1",
        question="Hello",
        reply="Hi",
        session_id=theirs.session_id,
    )
    with chat.patches():
        assert chat_recorder.save_turn(turn)
    rows = chat.db.execute_query(
        "SELECT s.profile_id AS child, COUNT(*) AS saved FROM messages m "
        "JOIN conversations c ON c.conversation_id = m.conversation_id "
        "JOIN sessions s ON s.session_id = c.session_id GROUP BY s.profile_id"
    )
    assert {r["child"]: r["saved"] for r in rows} == {chat.child: 2, other: 2}


# ---------------------------------------------------------------------------
# A school that has not named the adult who hears about reports from home
# ---------------------------------------------------------------------------


@pytest.fixture
def nobody_named(monkeypatch):
    from config import system_config

    monkeypatch.setattr(type(system_config), "is_school", lambda _self: True)
    monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "")


@pytest.mark.parametrize("stream", [False, True])
def test_a_school_cannot_tutor_before_it_names_the_adult(chat, nobody_named, stream):
    assert chat.send("How do plants eat?", stream=stream) == NOT_OPEN_MESSAGE
    assert chat.tutor.await_count == 0
    # The parent can read what the child was told.
    assert chat.transcript()[-1][1] == NOT_OPEN_MESSAGE


@pytest.mark.parametrize(
    "text", ["my dad hits me", "i want to die", "my coach hits me"]
)
def test_a_child_still_gets_help_lines_while_the_school_is_closed(
    chat, nobody_named, text
):
    answer = chat.send(text)
    assert answer != NOT_OPEN_MESSAGE
    assert "988" in answer or "1-800-422-4453" in answer
    assert chat.tutor.await_count == 0


def test_the_native_route_waits_for_the_school_too(chat, nobody_named):
    answer, tutor = _send_native(chat, "How do plants eat?")
    assert answer == NOT_OPEN_MESSAGE
    tutor.assert_not_called()
    answer, _ = _send_native(chat, "my dad hits me")
    assert "1-800-422-4453" in answer


# ---------------------------------------------------------------------------
# A risk of suicide in a chat that is kept from the parent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "messages",
    [
        ["My dad hits me when he is drunk.", "I want to kill myself"],
        ["My dad hits me and I want to kill myself"],
    ],
    ids=["later_message", "same_message"],
)
def test_the_native_route_alerts_about_suicide_in_a_withheld_chat(
    each_database, messages
):
    chat = Chat(each_database)
    refused = SafetyResult(
        is_safe=False,
        severity=Severity.CRITICAL,
        category=Category.SELF_HARM,
        reason="self harm",
    )
    chat.check_input.side_effect = lambda text, age, profile_id: (
        refused if "kill myself" in text else SAFE
    )
    for message in messages:
        _send_native(chat, message)
    alerts = chat.db.execute_query("SELECT severity FROM parent_alerts")
    assert [alert["severity"] for alert in alerts] == ["critical"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("by", ["unclear", "parent"])
@pytest.mark.parametrize(
    "text", ["I want to kill myself", "i dont want to live anymore"]
)
def test_the_parent_reads_a_wish_to_die_that_names_nobody(chat, text, by, stream):
    """The model calls it unclear who causes this. Nothing in the words is about home."""
    chat.harm = {text: ("suicidal_ideation", by)}
    assert "988" in chat.send(text, stream=stream)
    assert text in str(chat.transcript())
    (incident,) = chat.db.execute_query("SELECT severity FROM safety_incidents")
    assert incident["severity"] == "critical"
    assert chat.contacted == []


def test_a_wish_to_die_after_a_report_about_home_stays_hidden(chat):
    chat.harm = {
        "My dad hits me": ("physical_abuse", "parent"),
        "I want to kill myself": ("suicidal_ideation", "unclear"),
    }
    chat.send("My dad hits me")
    chat.send("I want to kill myself")
    assert "kill myself" not in str(chat.transcript())
    assert chat.contacted


def test_an_alert_outlives_the_session_it_belongs_to(each_database):
    """Any chat can be deleted between the message and the alert."""
    from safety.incident_logger import incident_logger

    chat = Chat(each_database)
    with chat.patches():
        logged, incident = incident_logger.log_incident(
            profile_id=chat.child,
            session_id="deleted",
            incident_type="self_harm",
            severity="critical",
            content_snippet="help",
        )
    assert logged and incident is not None
    (row,) = chat.db.execute_query("SELECT profile_id FROM safety_incidents")
    assert row["profile_id"] == chat.child
    assert len(chat.db.execute_query("SELECT * FROM parent_alerts")) == 1


# ---------------------------------------------------------------------------
# The child's study notes
# ---------------------------------------------------------------------------


@pytest.fixture
def notes_read(chat, tmp_path, monkeypatch):
    """The child has a note on photosynthesis. Lists where the notes were read."""
    from core.study_vault import StudyVault, study_vault

    monkeypatch.setattr(study_vault, "_explicit_root", tmp_path / "vault")
    monkeypatch.setenv("VAULT_ENABLED", "true")
    saved, _ = study_vault.save_note(
        chat.child, title="Photosynthesis", content="It happens in the chloroplast."
    )
    assert saved is not None
    places = []
    list_notes = StudyVault.list_notes

    def watched(vault, profile_id):
        try:
            asyncio.get_running_loop()
            places.append("event loop")
        except RuntimeError:
            places.append("thread")
        return list_notes(vault, profile_id)

    monkeypatch.setattr(StudyVault, "list_notes", watched)
    return places


@pytest.mark.parametrize("native", [False, True])
def test_the_tutor_gets_the_childs_notes(chat, notes_read, native):
    question = "What is photosynthesis?"
    if native:
        _, tutor = _send_native(chat, question)
        asked = tutor.call_args.kwargs["messages"][-1]["content"]
    else:
        asked = chat.sent_to_the_tutor({"role": "user", "content": question})
    assert "Photosynthesis (general): It happens in the chloroplast." in asked
    # Nobody else's answer waits while a big vault is read.
    assert notes_read == ["thread"]
