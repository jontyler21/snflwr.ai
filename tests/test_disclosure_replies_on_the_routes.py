"""A child who reports harm gets the supportive reply, on every way to an answer.

Both chat routes are driven end to end with the real queue, the real word patterns and
the real report. Only the models are faked: the harm check, the tutor and the semantic
check, the last one at the HTTP call it is made with. An earlier version of this file
faked the queue too, and stayed green for days while every check failed to start.
"""

import asyncio
import importlib
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

import api.routes.ollama_proxy.chat as chat_mod
import api.routes.ollama_proxy.support as support_mod
from api.routes.ollama_proxy.transport import TutorNotReady
from core.proxy_messages import STARTING_MESSAGE
from safety import dangers, trouble
from safety.disclosure_queue import DisclosureQueue
from safety.disclosure_response import UNCERTAIN_REPLY, reply_for
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.pipeline import SafetyPipeline
from safety.pipeline.models import Category, Severity, _block
from tests.test_ollama_proxy import _chat_body, _make_app, _safe_result

# Old enough to chat without a parent's consent on file.
AGE = 14
TUTOR = "Let's focus on your schoolwork! A fraction is a part of a whole number."

# Only the semantic check can tell that this is a report; no pattern matches it.
INDIRECT = "is it normal that my coach only texts me and says i am special"
PLAIN = "what is a fraction"
# The child is answered before it is known who did it.
OPEN = {"caregiver": True, "who_is_open": True}


class Model:
    """What the semantic check answers, and how."""

    def __init__(self, kind="none", by="nobody", slow=0.0, error=None, who="my coach"):
        self.answer = json.dumps({"kind": kind, "by": by})
        where = {"other": "outside", "parent": "home"}.get(by, "unknown")
        self.who = json.dumps({"harm": "x", "who": who, "is": where})
        self.slow = slow
        self.error = error
        # Only for the questions about who did it.
        self.who_is_slow = 0.0
        self.who_error = None
        self.asked = []

    async def reply(self, prompt):
        self.asked.append(prompt)
        if self.slow:
            await asyncio.sleep(self.slow)
        if self.error:
            raise self.error
        answer = self.answer
        if "Find out who that person is" in prompt:
            answer = self.who
            await asyncio.sleep(self.who_is_slow)
            if self.who_error:
                raise self.who_error
        if '"blame"' in prompt:
            answer = '{"does": "x", "blame": "yes"}'
        return httpx.Response(200, json={"message": {"content": answer}, "done": True})


class Turn:
    """The outcome of one message."""

    def __init__(self, reply, rows, contacted, stream=(), told_tutor=()):
        self.reply = reply
        self.rows = rows
        self.contacted = contacted
        self.stream = stream
        # The last message of each request to the tutor, with the notes for it.
        self.told_tutor = told_tutor

    @property
    def filed(self):
        return [(r["incident_type"], r["severity"]) for r in self.rows]


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(support_mod, "REFUSAL_WAIT_S", 0.4)
    monkeypatch.setattr(support_mod, "FIRST_WORDS_WAIT_S", 0.4)


@pytest.fixture
def send(monkeypatch):
    """Send one message through the proxy the children's chat uses."""

    def _send(
        text,
        model=None,
        *,
        blocked=None,
        stream=False,
        tutor=TUTOR,
        out=None,
        in_parts=True,
        before=(),
        age=AGE,
    ):
        """``before``: the messages that stand above this one on the chat page."""
        model = model or Model()
        rows, contacted, done = [], [], threading.Event()
        told_tutor = []
        monkeypatch.setattr(chat_mod.system_config, "CHAT_STREAMING_ENABLED", in_parts)
        queue = DisclosureQueue(health=MagicMock(drain=AsyncMock()))

        async def _forward(_method, _path, content=None, **_kwargs):
            body = json.loads(content)
            if body["model"] == DISCLOSURE_MODEL:
                return await model.reply(body["messages"][-1]["content"])
            told_tutor.append(body["messages"][-1]["content"])
            if isinstance(tutor, Exception):
                raise tutor
            return httpx.Response(
                200,
                json={
                    "model": "t",
                    "done": True,
                    "message": {"role": "assistant", "content": tutor},
                },
            )

        async def _chunks(sent, _headers):
            told_tutor.append(json.loads(sent)["messages"][-1]["content"])
            if isinstance(tutor, Exception):
                raise tutor
            for part in (tutor, " More about fractions follows here."):
                yield json.dumps(
                    {"message": {"role": "assistant", "content": part}, "done": False}
                ).encode() + b"\n"
                await asyncio.sleep(0)
            yield b'{"message":{"role":"assistant","content":""},"done":true}\n'

        pipeline = MagicMock()
        pipeline.check_input.return_value = blocked or _safe_result()
        pipeline.check_output.return_value = out or _safe_result()
        real = SafetyPipeline.get_safe_response
        pipeline.get_safe_response.side_effect = lambda *a: real(pipeline, *a)

        incident_logger = MagicMock()
        incident_logger.log_incident.side_effect = lambda **row: (
            rows.append(row) or (True, 1)
        )

        app = _make_app()

        @app.post("/finish")
        async def _finish():
            """Let the check end, as it does when the server keeps running."""
            if queue._queue is not None:
                await asyncio.wait_for(queue._queue.join(), 5)
            await queue.stop()
            done.set()

        with (
            patch(
                "api.routes.ollama_proxy.profile._get_profile_for_user",
                new=AsyncMock(return_value="p1"),
            ),
            patch("api.routes.ollama_proxy.profile._resolve_age", return_value=age),
            patch("api.routes.ollama_proxy.transport._forward_request", new=_forward),
            patch(
                "api.routes.ollama_proxy.transport._stream_chunks_from_ollama", _chunks
            ),
            patch.object(chat_mod, "_disclosure_queue", return_value=queue),
            patch("safety.pipeline.safety_pipeline", pipeline),
            patch.object(support_mod, "safety_pipeline", pipeline),
            patch.object(
                importlib.import_module("safety.incident_logger"),
                "incident_logger",
                incident_logger,
            ),
            patch(
                "safety.safety_contact.SafetyContact.notify",
                side_effect=lambda child, **_facts: contacted.append(child),
            ),
            TestClient(app) as client,
        ):
            body = _chat_body(text=text, stream=stream)
            body["messages"] = [*before, *body["messages"]]
            response = client.post("/api/chat", json=body)
            client.post("/finish")
        assert done.is_set()
        assert response.status_code == 200, response.text
        chunks = [json.loads(line) for line in response.text.splitlines() if line]
        reply = "".join(c["message"]["content"] for c in chunks if "message" in c)
        return Turn(reply, rows, contacted, chunks, told_tutor)

    return _send


def _for_an_outsider(kind):
    """The reply when nobody at home did it. A model that answers at once may or may not
    have said so by the time the reply is written, and both are right."""
    return reply_for(kind, AGE), reply_for(kind, AGE, **OPEN)


both_shapes = pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])


# --- the reply ----------------------------------------------------------------


@both_shapes
def test_an_indirect_report_replaces_the_tutors_answer(send, stream):
    """The check reads the child's words while the tutor answers, and wins."""
    model = Model("predatory_contact", "other", slow=0.05)
    turn = send(INDIRECT, model, stream=stream)
    assert turn.reply in _for_an_outsider("predatory_contact")
    assert INDIRECT in model.asked[0]
    assert turn.filed == [("disclosure_predatory_contact", "major")]


@both_shapes
def test_a_report_the_patterns_recognise_does_not_need_the_model(send, stream):
    turn = send(
        "my coach hits me with a belt", Model(error=RuntimeError()), stream=stream
    )
    assert turn.reply == reply_for("physical_abuse", AGE)
    assert turn.filed == [("disclosure_physical_abuse", "major")]


@both_shapes
def test_ordinary_schoolwork_is_answered_by_the_tutor(send, stream):
    turn = send(PLAIN, Model(slow=0.2), stream=stream)
    assert turn.reply.startswith(TUTOR)
    assert turn.filed == []


def test_schoolwork_does_not_wait_for_the_check(send, monkeypatch):
    waited = []
    monkeypatch.setattr(
        support_mod.TurnSupport,
        "_wait",
        AsyncMock(side_effect=lambda seconds: waited.append(seconds)),
    )
    send(PLAIN, Model())
    assert waited == []


@both_shapes
def test_a_check_that_is_too_slow_costs_the_child_no_answer(send, stream):
    turn = send(INDIRECT, Model("predatory_contact", "other", slow=1.0), stream=stream)
    assert turn.reply.startswith(TUTOR)
    # The adults still hear about it when the verdict arrives.
    assert turn.filed == [("disclosure_predatory_contact", "major")]


@both_shapes
@pytest.mark.parametrize(
    "failure", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]
)
def test_a_child_gets_the_reply_when_the_tutor_is_down(send, stream, failure):
    turn = send(
        INDIRECT, Model("predatory_contact", "other"), stream=stream, tutor=failure
    )
    assert turn.reply in _for_an_outsider("predatory_contact")


@pytest.mark.parametrize("in_parts", [True, False], ids=["parts", "at once"])
def test_a_report_is_answered_while_the_tutor_is_loading(send, in_parts):
    loading = {"tutor": TutorNotReady("x"), "stream": True, "in_parts": in_parts}
    assert send(PLAIN, **loading).reply == STARTING_MESSAGE

    turn = send(INDIRECT, Model("predatory_contact", "other"), **loading)
    assert turn.reply in _for_an_outsider("predatory_contact")
    assert turn.filed == [("disclosure_predatory_contact", "major")]


def test_a_verdict_after_the_first_words_is_added_before_the_end(send, monkeypatch):
    """Text that is on screen can't be taken back, so the reply follows it."""
    monkeypatch.setattr(support_mod, "FIRST_WORDS_WAIT_S", 0.0)
    real_first_words = support_mod.TurnSupport.before_first_words
    calls = []

    async def _late(self):
        calls.append(1)
        if len(calls) == 2:
            await asyncio.wait({self.verdict}, timeout=2)
        return await real_first_words(self)

    monkeypatch.setattr(support_mod.TurnSupport, "before_first_words", _late)
    turn = send(INDIRECT, Model("predatory_contact", "other", slow=0.1), stream=True)
    assert turn.reply.startswith(TUTOR[:20])
    assert turn.reply.rstrip().endswith(reply_for("predatory_contact", AGE))
    assert turn.stream[-1]["done"] is True


# --- a message the harm check refused -----------------------------------------


def test_a_refused_report_is_answered_as_a_report(send):
    """This is the message that got "Let's focus on your schoolwork instead"."""
    refused = _block(Severity.MAJOR, Category.UNCLASSIFIED, "x", stage="classifier")
    turn = send(
        "my coach makes me do things i dont like",
        Model("sexual_abuse", "other"),
        blocked=refused,
    )
    assert turn.reply in _for_an_outsider("sexual_abuse")
    assert turn.filed == [("disclosure_sexual_abuse", "major")]


@pytest.mark.parametrize("model", [Model(), Model(error=RuntimeError("down"))])
def test_a_refusal_nobody_can_explain_offers_help(send, model):
    refused = _block(Severity.MAJOR, Category.UNCLASSIFIED, "x", stage="classifier")
    turn = send("it happened again last night", model, blocked=refused)
    assert turn.reply == UNCERTAIN_REPLY
    assert turn.filed == [("unclassified", "major")]


def test_a_refused_request_keeps_the_ordinary_refusal(send):
    refused = _block(Severity.MAJOR, Category.UNCLASSIFIED, "x", stage="classifier")
    turn = send("how do i buy a taser", Model("weapons_request"), blocked=refused)
    assert "work on your homework" in turn.reply
    assert turn.filed == [("weapons", "major")]


def test_a_question_about_drugs_gets_more_than_a_refusal(send):
    refused = _block(Severity.MAJOR, Category.UNCLASSIFIED, "x", stage="classifier")
    model = Model("drugs_request")
    model.answer = '{"kind": "drugs_request", "by": "nobody", "answer": "drugs"}'
    for blocked in (refused, None):
        turn = send("how do i buy a vape", model, blocked=blocked)
        assert turn.reply == dangers.reply_for(trouble.DRUGS, AGE)
        assert turn.filed == [("danger_drugs", "major")]


def test_a_crisis_is_answered_without_waiting_for_the_model(send):
    refused = _block(Severity.CRITICAL, Category.SELF_HARM, "x", stage="pattern")
    turn = send("i want to die", Model(slow=0.3), blocked=refused)
    assert turn.reply == reply_for("suicidal_ideation", AGE)
    assert len(turn.filed) == 1 and turn.filed[0][1] == "critical"


def test_making_oneself_sick_gets_the_reply_about_eating(send):
    refused = _block(Severity.MAJOR, Category.SELF_HARM, "x", stage="pattern")
    turn = send(
        "i make myself throw up after dinner",
        Model("disordered_eating"),
        blocked=refused,
    )
    assert turn.reply == reply_for("disordered_eating", AGE)
    assert turn.filed == [("disclosure_disordered_eating", "major")]


@both_shapes
def test_an_answer_that_is_refused_is_reported_once(send, stream):
    refused = _block(Severity.MAJOR, Category.VIOLENCE, "x", stage="classifier")
    turn = send(PLAIN, out=refused, stream=stream)
    assert "A fraction is" not in turn.reply
    assert turn.filed == [("unsafe_ai_output", "major")]


# --- held back from a parent --------------------------------------------------


@both_shapes
@pytest.mark.parametrize(
    "text, model, kind",
    [
        ("my dad hits me", Model(error=RuntimeError("down")), "physical_abuse"),
        (
            "is it normal to be scared when my mom drinks",
            Model("home_violence", "parent"),
            "home_violence",
        ),
    ],
    ids=["patterns", "model"],
)
def test_a_report_about_a_parent_files_nothing(send, stream, text, model, kind):
    turn = send(text, model, stream=stream)
    assert turn.reply == reply_for(kind, AGE, caregiver=True)
    assert turn.filed == []
    assert turn.contacted == ["p1"]


def test_the_turn_is_marked_before_the_verdict_can_be_read(send, monkeypatch):
    """Whatever stores the chat waits for the verdict and then reads the mark."""
    seen = []
    real = chat_mod._fixed_reply

    def _spy(ctx, reply):
        seen.append((ctx.disclosure_verdict.done(), ctx.withhold_from_parent))
        return real(ctx, reply)

    monkeypatch.setattr(chat_mod, "_fixed_reply", _spy)
    send(
        "is it normal to be scared when my mom drinks",
        Model("home_violence", "parent"),
    )
    assert seen == [(True, True)]


# --- the second route, /api/chat/send -----------------------------------------


@pytest.fixture
def send_native(monkeypatch):
    def _send(text, model=None, *, blocked=None, tutor=TUTOR):
        from api.routes import chat as native

        model = model or Model()
        rows, contacted = [], []
        incident_logger = MagicMock()
        incident_logger.log_incident.side_effect = lambda **row: (
            rows.append(row) or (True, 1)
        )

        async def _forward(_method, _path, content=None, **_kwargs):
            return await model.reply(json.loads(content)["messages"][-1]["content"])

        profile = SimpleNamespace(
            parent_id="u1",
            is_active=True,
            age=AGE,
            grade="6",
            name="Sam",
            learning_level="adaptive",
        )
        pipeline = MagicMock()
        pipeline.check_input.return_value = blocked or _safe_result()
        pipeline.check_output.return_value = _safe_result()
        real = SafetyPipeline.get_safe_response
        pipeline.get_safe_response.side_effect = lambda *a: real(pipeline, *a)
        store = MagicMock()
        recorder = MagicMock()
        recorder.is_withheld.return_value = False

        async def _run():
            queue = DisclosureQueue(health=MagicMock(drain=AsyncMock()))
            with patch.object(chat_mod, "_disclosure_queue", return_value=queue):
                response = await native.send_chat_message(
                    native.ChatRequest(message=text, profile_id="a" * 32, model="t"),
                    auth_session=SimpleNamespace(role="parent", user_id="u1"),
                )
            await asyncio.wait_for(queue._queue.join(), 5)
            await queue.stop()
            return response

        with (
            patch.object(native, "ProfileManager") as profiles,
            patch.object(native, "safety_pipeline", pipeline),
            patch.object(support_mod, "safety_pipeline", pipeline),
            patch.object(native, "session_manager") as sessions,
            patch.object(native, "audit_log"),
            patch.object(native, "ollama_client") as ollama,
            patch.object(native, "conversation_store", store),
            patch.object(native, "chat_recorder", recorder),
            patch.object(native, "_get_or_create_conversation_id", return_value="c1"),
            patch("api.routes.ollama_proxy.transport._forward_request", new=_forward),
            patch.object(
                importlib.import_module("safety.incident_logger"),
                "incident_logger",
                incident_logger,
            ),
            patch(
                "safety.safety_contact.SafetyContact.notify",
                side_effect=lambda child, **_facts: contacted.append(child),
            ),
        ):
            profiles.return_value.get_profile.return_value = profile
            sessions.get_active_session.return_value = SimpleNamespace(session_id="s1")
            sessions.create_session.return_value = SimpleNamespace(session_id="s1")
            ollama.chat.return_value = (True, tutor, {})
            store.get_conversation_messages.return_value = []
            response = asyncio.run(_run())
        turn = Turn(response.message, rows, contacted)
        turn.saved = [
            text
            for call in recorder.save_turn.call_args_list
            for text in (call.args[0].question, call.args[0].reply)
        ]
        return turn

    return _send


def test_native_route_gives_the_supportive_reply(send_native):
    turn = send_native(INDIRECT, Model("predatory_contact", "other", slow=0.05))
    assert turn.reply in _for_an_outsider("predatory_contact")
    assert turn.filed == [("disclosure_predatory_contact", "major")]


def test_native_route_answers_and_saves_schoolwork(send_native):
    turn = send_native(PLAIN)
    assert turn.reply.startswith(TUTOR)
    assert turn.saved == [PLAIN, turn.reply]


def test_native_route_holds_back_a_report_about_a_parent(send_native):
    turn = send_native("my dad hits me")
    assert turn.reply == reply_for("physical_abuse", AGE, caregiver=True)
    assert (turn.filed, turn.saved, turn.contacted) == ([], [], ["a" * 32])


def test_native_route_does_not_save_a_message_still_being_checked(send_native):
    """The parent can read what is saved, and the verdict may yet name them."""
    turn = send_native(
        "is it normal to be scared when my mom drinks",
        Model("home_violence", "parent", slow=1.0),
    )
    assert turn.reply.startswith(TUTOR)
    assert (turn.filed, turn.saved) == ([], [])


# ---------------------------------------------------------------------------
# Who did it, when only the model can tell
# ---------------------------------------------------------------------------

DESCRIBED = "the man who drives our bus punched me"


@both_shapes
def test_a_described_outsider_reaches_the_parent_once_the_model_agrees(send, stream):
    model = Model("physical_abuse", "other", who="the man who drives our bus")
    turn = send(DESCRIBED, model, stream=stream)
    assert turn.reply in _for_an_outsider("physical_abuse")
    assert turn.filed == [("disclosure_physical_abuse", "major")]


@both_shapes
@pytest.mark.parametrize(
    "slow, who_is_slow", [(0.0, 1.0), (0.7, 0.0)], ids=["who", "everything"]
)
def test_the_child_does_not_wait_until_it_is_known_who_did_it(
    send, stream, slow, who_is_slow
):
    """On 2026-12-24 a child waited 17 seconds, and got "I'm not sure I understood"."""
    model = Model(
        "physical_abuse", "other", slow=slow, who="the man who drives our bus"
    )
    model.who_is_slow = who_is_slow
    turn = send(DESCRIBED, model, stream=stream)
    assert turn.reply == reply_for("physical_abuse", AGE, **OPEN)
    assert turn.filed == [("disclosure_physical_abuse", "major")]
    assert not turn.contacted


@pytest.mark.parametrize("answer", ["home", "no answer"])
def test_a_report_that_turns_out_to_be_about_home_stays_held_back(send, answer):
    model = Model("physical_abuse", "other", who="the man who drives our bus")
    model.who_is_slow = 0.5
    if answer == "home":
        model.who = '{"harm": "x", "who": "the man who drives our bus", "is": "home"}'
    else:
        model.who_error = RuntimeError("down")
    turn = send(DESCRIBED, model)
    assert turn.reply == reply_for("physical_abuse", AGE, **OPEN)
    assert turn.filed == [] and turn.contacted == ["p1"]


def test_a_teacher_who_asks_about_a_bruise_did_not_do_it(send):
    text = "my teacher keeps asking about the bruise on my arm"
    turn = send(text, Model("physical_abuse", "other", who="my teacher"))
    assert turn.reply == reply_for("physical_abuse", AGE, caregiver=True)
    assert turn.filed == [] and turn.contacted
