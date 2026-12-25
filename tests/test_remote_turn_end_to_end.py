"""A child's turn reaches a real tutor server and comes back.

Until 2026-12-25 it didn't. The home asked the server for its plan, which worked,
and then sent the turn to ``/api/chat``, where children sign in, instead of
``/api/inference/chat``. The server answered 401. Each half had passing tests that
stopped at the network between them.

So this runs both halves with a real socket between them: the transport that the
chat route calls, this app served by uvicorn as the tutor server, and a stand-in for
its Ollama that writes down what it was asked.
"""

import json
import socket
import threading
import time

import pytest

httpx = pytest.importorskip("httpx")
uvicorn = pytest.importorskip("uvicorn")

from api.routes.ollama_proxy import transport  # noqa: E402
from api.server import app  # noqa: E402
from config import system_config  # noqa: E402
from core import serving_plan  # noqa: E402
from core.inference import client as inference_client  # noqa: E402
from core.inference.admission import Admission  # noqa: E402
from core.inference.ollama_driver import OllamaDriver  # noqa: E402
from core.serving_plan import ServingPlan  # noqa: E402

TOKEN = "a-tutor-server-token"
TUTOR = "snflwr.ai-31b"
CHILDS_HEADERS = {
    "authorization": "Bearer the-childs-session",
    "cookie": "session=the-childs-cookie",
    "x-openwebui-user-name": "Made-up Child",
    "x-openwebui-user-email": "child@example.test",
}


class _Server:
    """An ASGI app on a real port, in a thread of its own."""

    def __init__(self, asgi_app):
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self._server = uvicorn.Server(
            uvicorn.Config(asgi_app, log_level="error", lifespan="off")
        )
        self.thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True
        )

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            assert time.monotonic() < deadline, "the test server did not start"
            time.sleep(0.01)
        return self

    def __exit__(self, *exc):
        self._server.should_exit = True
        self.thread.join(timeout=10)
        self._socket.close()


class _FakeOllama:
    """Answers like Ollama, and keeps the bodies it was sent."""

    def __init__(self):
        self.bodies = []
        self.status = 200

    async def __call__(self, scope, receive, send):
        body = b""
        more = True
        while more:
            event = await receive()
            body += event.get("body", b"")
            more = event.get("more_body", False)
        asked = json.loads(body)
        self.bodies.append(asked)
        if self.status != 200:
            answer = [{"error": "it broke"}]
        elif asked["stream"]:
            answer = [
                {"message": {"content": "What is "}, "done": False},
                {"message": {"content": "half of 8?"}, "done": False},
                {"message": {"content": ""}, "done": True, "eval_count": 7},
            ]
        else:
            answer = [{"message": {"content": "What is half of 8?"}, "done": True}]
        await send(
            {
                "type": "http.response.start",
                "status": self.status,
                "headers": [(b"content-type", b"application/x-ndjson")],
            }
        )
        for line in answer:
            await send(
                {
                    "type": "http.response.body",
                    "body": json.dumps(line).encode() + b"\n",
                    "more_body": True,
                }
            )
        await send({"type": "http.response.body", "body": b""})


def _plan(engine, **changes):
    return ServingPlan(
        **{
            "engine": engine,
            "tutor_model": TUTOR,
            "quality_tier": "certified",
            "tutoring_enabled": True,
            "num_ctx": 16384,
            "max_concurrent_requests": 1,
            "reason": "test",
            **changes,
        }
    )


@pytest.fixture
def ollama():
    return _FakeOllama()


@pytest.fixture
def tutor_server(ollama, monkeypatch):
    """This app as the tutor server, while the test itself is the child's home."""
    monkeypatch.setenv("INFERENCE_SERVER_TOKEN", TOKEN)
    monkeypatch.setenv("INFERENCE_REMOTE_TOKEN", TOKEN)
    monkeypatch.setattr(system_config, "OLLAMA_DEFAULT_MODEL", "snflwr.ai")
    monkeypatch.setattr(transport.ollama_circuit, "can_execute", lambda: True)
    with _Server(ollama) as engine, _Server(app) as server:
        at_home = _plan("remote", engine_args={"base_url": server.url})
        on_the_server = _plan("ollama")
        engine_client = inference_client.InferenceClient(
            plan=on_the_server, driver=OllamaDriver(base_url=engine.url)
        )
        # One slot: a turn that took two would wait for itself.
        engine_client.admission = Admission(
            max_concurrent=1, queue_wait_s=0.5, max_queue=1
        )
        monkeypatch.setattr(inference_client, "get_client", lambda: engine_client)
        monkeypatch.setattr(
            serving_plan,
            "get_plan",
            lambda: (
                on_the_server
                if threading.current_thread() is server.thread
                else at_home
            ),
        )
        server.admission = engine_client.admission
        yield server


def _turn(stream, model="snflwr.ai", **more):
    question = {"role": "user", "content": "Is 4 half of 8?"}
    return json.dumps(
        {"model": model, "messages": [question], "stream": stream, **more}
    ).encode()


async def _streamed(body):
    lines = [
        json.loads(line)
        async for line in transport._stream_chunks_from_ollama(body, CHILDS_HEADERS)
    ]
    return "".join(line["message"]["content"] for line in lines), lines


class TestATurnComesBack:
    async def test_streamed(self, tutor_server):
        text, lines = await _streamed(_turn(True))
        assert text == "What is half of 8?"
        assert lines[-1]["done"] is True
        assert lines[-1]["eval_count"] == 7

    async def test_in_one_piece(self, tutor_server):
        resp = await transport._forward_request(
            "POST", "/api/chat", content=_turn(False), headers=CHILDS_HEADERS
        )
        assert resp.status_code == 200
        assert resp.json()["message"]["content"] == "What is half of 8?"

    async def test_the_admin_stream(self, tutor_server):
        resp = await transport._stream_chat_from_ollama(_turn(True), CHILDS_HEADERS)
        assert resp.status_code == 200
        sent = b"".join([chunk async for chunk in resp.body_iterator])
        assert b"half of 8?" in sent

    async def test_the_slot_is_given_back_each_time(self, tutor_server):
        for _ in range(3):
            assert (await _streamed(_turn(True)))[0] == "What is half of 8?"

    async def test_a_child_who_closes_the_page_leaves_no_slot_behind(
        self, tutor_server
    ):
        reply = transport._stream_chunks_from_ollama(_turn(True), CHILDS_HEADERS)
        await anext(reply)
        await reply.aclose()
        assert (await _streamed(_turn(True)))[0] == "What is half of 8?"


class TestWhatTheServerIsAsked:
    async def test_for_the_model_that_was_verified(self, tutor_server, ollama):
        """The home calls its tutor snflwr.ai. That may be another model there."""
        await _streamed(_turn(True))
        assert ollama.bodies[0]["model"] == TUTOR
        assert ollama.bodies[0]["options"]["num_ctx"] == 16384

    async def test_a_checking_model_keeps_its_name(self, tutor_server, ollama):
        await transport._forward_request(
            "POST",
            "/api/chat",
            content=_turn(False, model="gemma4:e4b", options={"num_gpu": 0}),
        )
        assert ollama.bodies[0]["model"] == "gemma4:e4b"
        assert ollama.bodies[0]["options"]["num_gpu"] == 0

    async def test_the_homes_missing_card_does_not_slow_the_servers_tutor(
        self, tutor_server, ollama, monkeypatch
    ):
        monkeypatch.setattr(transport.gpu_placement, "choose_num_gpu", lambda _m: 0)
        await _streamed(_turn(True))
        assert "num_gpu" not in ollama.bodies[0]["options"]

    def test_nothing_that_says_who_the_child_is(self, tutor_server):
        url, headers = transport._address("/api/chat", CHILDS_HEADERS)
        assert url == f"{tutor_server.url}/api/inference/chat"
        assert headers == {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TOKEN}",
        }


class TestAServerThatCannotAnswer:
    """Every caller turns ConnectError into words for the child."""

    async def test_a_failed_engine(self, tutor_server, ollama):
        ollama.status = 500
        with pytest.raises(httpx.ConnectError, match="502"):
            await _streamed(_turn(True))
        with pytest.raises(httpx.ConnectError, match="502"):
            await transport._forward_request("POST", "/api/chat", content=_turn(False))

    async def test_a_model_that_is_not_there(self, tutor_server, ollama):
        ollama.status = 404
        with pytest.raises(httpx.ConnectError, match="404"):
            await _streamed(_turn(True))

    async def test_a_rejected_credential(self, tutor_server, ollama, monkeypatch):
        monkeypatch.setenv("INFERENCE_REMOTE_TOKEN", "wrong")
        with pytest.raises(httpx.ConnectError, match="401"):
            await _streamed(_turn(True))
        assert not ollama.bodies

    async def test_no_free_slot_is_an_error_and_not_a_reply(self, tutor_server, ollama):
        """A check would read the words for a waiting child as its verdict."""
        async with tutor_server.admission.slot():
            for stream in (True, False):
                async with httpx.AsyncClient() as client:
                    resp = await client.post(
                        f"{tutor_server.url}/api/inference/chat",
                        content=_turn(stream),
                        headers={"Authorization": f"Bearer {TOKEN}"},
                    )
                assert resp.status_code == 503
                assert "message" not in resp.json()
        assert not ollama.bodies


class TestTheChatPage:
    async def test_it_finds_the_tutor_in_the_list(self, tutor_server):
        resp = await transport._forward_request("GET", "/api/tags")
        assert [m["name"] for m in resp.json()["models"]] == ["snflwr.ai:latest"]

    async def test_it_gets_details_without_the_tutors_instructions(self, tutor_server):
        resp = await transport._forward_request("POST", "/api/show", content=b"{}")
        assert resp.json()["capabilities"] == ["completion"]
        assert "system" not in resp.json()

    async def test_no_tutor_is_listed_when_the_server_has_none(self, monkeypatch):
        refused = _plan("remote", tutor_model=None, tutoring_enabled=False)
        monkeypatch.setattr(serving_plan, "get_plan", lambda: refused)
        with pytest.raises(httpx.ConnectError):
            await transport._forward_request("GET", "/api/tags")

    def test_other_requests_are_for_the_ollama_that_runs_here(self, tutor_server):
        url, headers = transport._address("/api/version", {"accept": "*/*"})
        assert url == system_config.OLLAMA_PROXY_TARGET.rstrip("/") + "/api/version"
        assert "Authorization" not in headers
