"""The student page over real connections, with a stand-in for snflwr-api."""

import asyncio
import io
import json
import multiprocessing
import re
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from student_page import answers, config, old_chats, passwords, tutor, web
from student_page import store as store_module
from student_page.__main__ import main
from student_page.answers import NO_ANSWER
from student_page.attempts import MOST, WITHIN, Attempts
from student_page.config import Config, ConfigError
from student_page.store import (
    DatabaseFailed,
    Layout,
    Store,
    StoreError,
    Taken,
    WrongKey,
)
from student_page.web import make_app

import config as snflwr_config

REPO_ROOT = Path(__file__).resolve().parent.parent
FILE_KEY = bytes([3] * 32)
API_KEY = "an-internal-key"


def until(is_so, seconds=10.0):
    end = time.monotonic() + seconds
    while not (result := is_so()):
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.01)
    return result


@contextmanager
def served(app):
    """The app on a port of its own, until the block ends."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, ws="none")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until(lambda: server.started)
    try:
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(20)
        assert not thread.is_alive()


class StandIn:
    """Answers like snflwr-api, and remembers what it was asked."""

    def __init__(self):
        self.asked = []
        # The second part of an answer waits for this when the message says "slowly".
        self.go_on = threading.Event()
        self.nobody_waits = threading.Event()
        self.app = Starlette(routes=[Route("/api/chat", self._chat, methods=["POST"])])

    async def _chat(self, request: Request) -> Response:
        body = await request.json()
        self.asked.append((request.headers, body))
        last = body["messages"][-1]["content"]
        if last == "break":
            return Response(status_code=502)
        if last == "nonsense":
            return Response("<html>")
        if last == "break off":
            return StreamingResponse(self._parts(["A bit", {"error": "no memory"}]))
        if body["stream"]:
            return StreamingResponse(self._answer(request, "slowly" in last))
        name = last.removeprefix(tutor.NAME_THIS_CHAT)
        words = f"You wrote: {last}"
        if name != last:
            words = json.dumps({"title": f"About {name}"})
        return JSONResponse(self._said(words))

    @staticmethod
    def _said(words):
        return {"message": {"role": "assistant", "content": words}, "done": False}

    async def _parts(self, parts):
        for part in parts:
            line = part if isinstance(part, dict) else self._said(part)
            yield json.dumps(line, ensure_ascii=False).encode() + b"\n"

    async def _answer(self, request, slowly):
        try:
            async for line in self._parts(["What do you\u2028"]):
                # In two pieces, as a network may deliver it.
                yield line[:20]
                yield line[20:]
            while slowly and not self.go_on.is_set():
                await asyncio.sleep(0.01)
            async for line in self._parts(["know already?", ""]):
                yield line
        except asyncio.CancelledError:
            self.nobody_waits.set()
            raise


class Browser(httpx.Client):
    def __init__(self, url):
        super().__init__(
            base_url=url, headers={"Sec-Fetch-Site": "same-origin"}, timeout=20
        )

    def request(self, method, url, **more):
        # httpx, like a browser, returns a Secure cookie over HTTPS only.
        if getattr(self, "cookie", None):
            more["headers"] = {**(more.get("headers") or {}), "Cookie": self.cookie}
        return super().request(method, url, **more)

    def sign_in(self, name):
        form = {"name": name, "password": "Tiger cloud piano"}
        response = self.post("/student/sign-in", json=form)
        assert response.status_code == 200, response.text
        self.cookie = response.headers["set-cookie"].partition(";")[0]
        return response

    def say(self, text, chat=None):
        message = {"chat": chat, "text": text}
        response = self.post("/student/messages", json=message)
        assert response.status_code == 200, response.text
        return _lines(response.content)

    def json_at(self, path):
        response = self.get(path)
        assert response.status_code == 200, response.text
        return response.json()


def _lines(content):
    return [json.loads(line) for line in content.split(b"\n") if line]


@contextmanager
def the_file(folder):
    """The file that a page uses at the same time."""
    store = Store(folder / "student-page.db", FILE_KEY)
    try:
        yield store
    finally:
        store.close()


def with_students(folder):
    store = Store(folder / "student-page.db", FILE_KEY)
    stored = passwords.hash_of("tigercloudpiano")
    store.add_student("maya", "snflwr-maya", Layout.YOUNG, stored)
    store.add_student("leo", "snflwr-leo", Layout.TEEN, stored)
    return store


@contextmanager
def page_for(api_url, folder, secure_cookies=True):
    settings = Config("127.0.0.1", 0, api_url, API_KEY, secure_cookies)
    with served(make_app(settings, with_students(folder))) as url:
        with Browser(url) as browser:
            yield browser


@pytest.fixture
def api():
    return StandIn()


@pytest.fixture
def browser(api, tmp_path):
    with served(api.app) as api_url, page_for(api_url, tmp_path) as browser:
        yield browser
        api.go_on.set()


class TestAChat:
    def test_a_student_asks_and_the_chat_is_kept(self, browser, api):
        signed_in = browser.sign_in("Maya ")
        assert signed_in.json() == {"name": "maya", "layout": "young"}
        cookie = signed_in.headers["set-cookie"]
        assert cookie.startswith("__Host-snflwr-student=")
        for part in (
            "HttpOnly",
            "Secure",
            "SameSite=strict",
            "Path=/",
            "Max-Age=2419200",
        ):
            assert f"; {part}" in cookie
        assert browser.json_at("/student/me") == signed_in.json()

        first, *answer = browser.say(" Why is the sky blue? ")
        chat = first["chat"]
        assert answer == [
            {"text": "What do you\u2028"},
            {"text": "know already?"},
            {"done": True},
            {"title": "About Why is the sky blue?"},
        ]
        again = browser.say("It scatters light", chat)
        assert again[-1] == {"done": True}
        assert not any("title" in line for line in again)

        messages = browser.json_at(f"/student/chats/{chat}")
        said = "What do you\u2028know already?"
        assert [message["text"] for message in messages] == [
            "Why is the sky blue?",
            said,
            "It scatters light",
            said,
        ]
        assert messages[1] == {"role": "assistant", "text": said, "whole": True}
        (listed,) = browser.json_at("/student/chats")
        assert listed["title"] == "About Why is the sky blue?"

        headers, body = api.asked[-1]
        assert headers["authorization"] == f"Bearer {API_KEY}"
        assert headers["x-openwebui-user-id"] == "snflwr-maya"
        assert headers["x-openwebui-user-role"] == "user"
        assert headers["x-openwebui-chat-id"] == chat
        assert body["messages"] == [
            {"role": "user", "content": "Why is the sky blue?"},
            {"role": "assistant", "content": said},
            {"role": "user", "content": "It scatters light"},
        ]

    def test_a_message_is_heard_when_the_page_is_closed_at_once(self, browser, api):
        browser.sign_in("maya")
        text = "slowly, my dad scares me"
        body = json.dumps({"chat": None, "text": text}).encode()
        host, port = browser.base_url.host, browser.base_url.port
        with socket.create_connection((host, port)) as page:
            page.sendall(
                b"POST /student/messages HTTP/1.1\r\n"
                b"Host: x\r\nSec-Fetch-Site: same-origin\r\n"
                b"Content-Type: application/json\r\n"
                + f"Cookie: {browser.cookie}\r\n".encode()
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
        # The page is gone before any answer came.
        until(lambda: api.asked)
        assert api.asked[0][1]["messages"][0]["content"] == text
        # snflwr-api learns that nobody waits, and what was shown until then is kept.
        until(api.nobody_waits.is_set)
        chat = until(
            lambda: next(
                (
                    chat["id"]
                    for chat in browser.json_at("/student/chats")
                    if chat["title"] != "New chat"
                ),
                None,
            )
        )
        messages = browser.json_at(f"/student/chats/{chat}")
        assert messages[1] == {
            "role": "assistant",
            "text": "What do you\u2028",
            "whole": False,
        }

    def test_a_second_message_waits_for_the_answer(self, browser, api, monkeypatch):
        monkeypatch.setattr(answers, "_NEXT_IN_LINE", 0.2)
        browser.sign_in("maya")
        chat = browser.say("hi")[0]["chat"]
        slow = {"chat": chat, "text": "slowly"}
        second = {"chat": chat, "text": "and?"}
        headers = {"Cookie": browser.cookie}
        with browser.stream(
            "POST", "/student/messages", json=slow, headers=headers
        ) as answer:
            refused = browser.post("/student/messages", json=second)
            assert refused.status_code == 409
            assert "still answering" in refused.json()["problem"]
            api.go_on.set()
            assert _lines(answer.read())[-1] == {"done": True}
        # As soon as the page hears the end, the chat is free.
        assert browser.post("/student/messages", json=second).status_code == 200

    def test_after_stop_the_next_message_is_taken(self, browser, api):
        browser.sign_in("maya")
        slow = {"chat": None, "text": "slowly"}
        headers = {"Cookie": browser.cookie}
        with browser.stream(
            "POST", "/student/messages", json=slow, headers=headers
        ) as answer:
            chat = json.loads(next(answer.iter_lines()))["chat"]
            until(lambda: api.asked)
        # The program still waits a moment, in case the first one is on its way.
        assert browser.say("and?", chat)[-1] == {"done": True}
        kept = browser.json_at(f"/student/chats/{chat}")
        assert [message["text"] for message in kept][::2] == ["slowly", "and?"]

    def test_the_program_stops_only_after_the_answer(self, api, tmp_path):
        with served(api.app) as api_url:
            with page_for(api_url, tmp_path) as browser:
                browser.sign_in("maya")
                body = {"chat": None, "text": "slowly"}
                headers = {"Cookie": browser.cookie}
                with browser.stream(
                    "POST", "/student/messages", json=body, headers=headers
                ):
                    until(lambda: api.asked)
                # The page is closed, and the program is asked to stop right after.
        store = Store(tmp_path / "student-page.db", FILE_KEY)
        maya, _ = store.student_named("maya")
        (chat,) = store.chats(maya.id)
        assert [m.whole for m in store.messages(maya.id, chat.id)] == [True, False]
        store.close()

    def test_without_an_answer_the_student_reads_where_help_is(self, browser, tmp_path):
        with socket.socket() as nobody:
            nobody.bind(("127.0.0.1", 0))
            closed_port = nobody.getsockname()[1]
        other = tmp_path / "other"
        with page_for(f"http://127.0.0.1:{closed_port}", other) as unreachable:
            for page, text in (
                (unreachable, "hi"),
                (browser, "break"),
                (browser, "nonsense"),
            ):
                page.sign_in("maya")
                first, *answer = page.say(text)
                assert answer[0] == {"failed": NO_ANSWER}
                assert answer[1] == {"done": True}
                # The question stays, and no made-up answer is kept.
                kept = page.json_at(f"/student/chats/{first['chat']}")
                assert kept == [{"role": "user", "text": text, "whole": True}]
            said = unreachable.post("/student/settings", json={"set": "show"})
            assert said.status_code == 503
            assert said.json() == {"problem": NO_ANSWER}

    def test_an_answer_that_breaks_off_is_marked(self, browser):
        browser.sign_in("maya")
        first, *answer = browser.say("break off")
        assert answer[:2] == [{"text": "A bit"}, {"failed": NO_ANSWER}]
        kept = browser.json_at(f"/student/chats/{first['chat']}")
        assert kept[1] == {"role": "assistant", "text": "A bit", "whole": False}

    def test_halves_of_letters_do_not_stop_a_message(self, browser, api):
        browser.sign_in("maya")
        body = b'{"chat": null, "text": "help \\ud83d me \\ud83d\\ude00"}'
        answer = browser.post(
            "/student/messages",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert answer.status_code == 200
        assert api.asked[0][1]["messages"][0]["content"] == "help \ufffd me 😀"


class TestWhoGetsIn:
    def test_only_the_student(self, browser):
        message = {"chat": None, "text": "hi"}
        for path in ("me", "chats", "chats/x"):
            assert browser.get(f"/student/{path}").status_code == 401, path
        for path, body in (("messages", message), ("settings", {"set": "show"})):
            assert browser.post(f"/student/{path}", json=body).status_code == 401

        browser.sign_in("maya")
        chat = browser.say("hi")[0]["chat"]
        mayas, browser.cookie = browser.cookie, None
        browser.sign_in("leo")
        assert browser.json_at("/student/chats") == []
        assert browser.get(f"/student/chats/{chat}").status_code == 404
        into_hers = browser.post("/student/messages", json={"chat": chat, "text": "hi"})
        assert into_hers.status_code == 404

        browser.cookie = mayas
        assert browser.get(f"/student/chats/{chat}").status_code == 200
        out = browser.post("/student/sign-out", json={})
        assert out.status_code == 204
        assert "Max-Age=0" in out.headers["set-cookie"]
        assert browser.get(f"/student/chats/{chat}").status_code == 401

    def test_the_next_student_on_a_device_ends_the_last_ones_sign_in(self, browser):
        browser.sign_in("maya")
        mayas = browser.cookie
        browser.sign_in("leo")
        browser.cookie = mayas
        assert browser.get("/student/me").status_code == 401

    def test_another_website_cannot_write(self, browser, api):
        browser.sign_in("maya")
        host = browser.base_url.netloc.decode()
        with httpx.Client(base_url=browser.base_url) as other:
            for more, allowed in (
                ({}, False),
                ({"Sec-Fetch-Site": "cross-site"}, False),
                ({"Sec-Fetch-Site": "same-site"}, False),
                ({"Origin": "https://evil.example"}, False),
                ({"Origin": "null"}, False),
                ({"Origin": f"http://{host}"}, True),
            ):
                answer = other.post(
                    "/student/messages",
                    json={"chat": None, "text": "hi"},
                    headers={"Cookie": browser.cookie, **more},
                )
                assert answer.status_code == (200 if allowed else 403), more
        # The one from the page itself, and the name of its chat.
        assert len(api.asked) == 2

    def test_passwords_cannot_be_guessed_without_end(self, browser):
        def guess(name):
            form = {"name": name, "password": "wrong password"}
            return browser.post("/student/sign-in", json=form)

        answers = [guess("maya") for _ in range(16)]
        assert [answer.status_code for answer in answers] == [403] * 15 + [429]
        # The answer doesn't tell whether there is such a student.
        nobody = guess("nobody")
        assert (nobody.status_code, nobody.json()) == (403, answers[0].json())

    def test_what_is_not_understood_is_refused(self, browser, api):
        browser.sign_in("maya")
        as_json = {"Content-Type": "application/json"}
        for body, headers, status in (
            (b"{", as_json, 400),
            (b"[]", as_json, 400),
            (b"[" * 100_000, as_json, 400),
            (b'{"text": 5}', as_json, 400),
            (b'{"text": "hi", "chat": 5}', as_json, 400),
            (b'{"text": "  "}', as_json, 400),
            (b'{"text": "hi"}', {"Content-Type": "text/plain"}, 415),
            (b'{"text": "' + b"a" * 300_000 + b'"}', as_json, 413),
        ):
            answer = browser.post("/student/messages", content=body, headers=headers)
            assert answer.status_code == status, body[:30]
        sign_in = browser.post("/student/sign-in", json={"name": ["maya"]})
        assert sign_in.status_code == 400
        assert not api.asked


class TestThePage:
    def test_settings_are_only_ever_our_own_words(self, browser, api):
        browser.sign_in("maya")
        for setting, words in (
            ({"set": "show"}, "my settings"),
            ({"set": "limit", "minutes": 30}, "my limit 30"),
            ({"set": "limit", "minutes": None}, "my limit off"),
            ({"set": "breaks", "minutes": 20}, "my breaks 20"),
            ({"set": "memory", "on": True}, "my memory on"),
            ({"set": "memory", "on": False}, "my memory off"),
            ({"set": "fresh"}, "start fresh"),
        ):
            said = browser.post("/student/settings", json=setting)
            assert said.json() == {"text": f"You wrote: {words}"}
        before = len(api.asked)
        for setting in (
            {},
            {"set": "limit"},
            {"set": "limit", "minutes": 0},
            {"set": "limit", "minutes": 1440},
            {"set": "limit", "minutes": True},
            {"set": "limit", "minutes": 1.5},
            {"set": "limit", "minutes": "30 and my dad hits me"},
            {"set": "limit", "minutes": 30, "text": "my dad hits me"},
            {"set": "memory", "on": "my dad hits me"},
            {"set": "my dad hits me"},
            {"set": ["limit"], "minutes": 30},
        ):
            assert browser.post("/student/settings", json=setting).status_code == 400
        assert len(api.asked) == before
        assert browser.json_at("/student/chats") == []

    def test_it_loads_only_from_here(self, browser):
        page = browser.get("/")
        policy = page.headers["content-security-policy"]
        assert policy.startswith("default-src 'none'; script-src 'self';")
        assert "unsafe" not in policy and "http" not in policy
        assert "://" not in page.text
        # Every file that a file of the page names is there.
        files = set(re.findall(r'"(/page/[^"#]+)', page.text))
        assert files
        seen = set()
        while files:
            file = files.pop()
            seen.add(file)
            answer = browser.get(file)
            assert answer.status_code == 200, file
            assert answer.headers["x-content-type-options"] == "nosniff"
            if file.endswith(".js"):
                named = re.findall(r"from '\./([^']+)'", answer.text)
                files |= {f"/page/{name}" for name in named} - seen
        for nothing in ("secrets", "..%2fstore.py", "store.py"):
            assert browser.get(f"/page/{nothing}").status_code == 404

    def test_a_browser_asks_for_a_file_again_only_when_it_changed(self, browser):
        first = browser.get("/page/app.js")
        known = {"If-None-Match": first.headers["etag"]}
        assert browser.get("/page/app.js", headers=known).status_code == 304

    def test_nothing_about_a_student_is_kept_by_the_browser(self, browser):
        browser.sign_in("maya")
        for path in ("me", "chats", "chats/x"):
            answer = browser.get(f"/student/{path}")
            assert answer.headers["cache-control"] == "no-store"

    def test_a_broken_database_is_said(self, browser, monkeypatch):
        assert browser.get("/health").status_code == 200

        def broken(*_):
            raise StoreError("no such file")

        monkeypatch.setattr(Store, "check", broken)
        monkeypatch.setattr(Store, "add_question", broken)
        assert browser.get("/health").status_code == 503
        browser.sign_in("maya")
        answer = browser.post("/student/messages", json={"chat": None, "text": "hi"})
        assert answer.status_code == 503
        assert answer.json() == {"problem": NO_ANSWER}


class TestAccounts:
    """What snflwr-api does for the dashboards."""

    @pytest.fixture
    def ask(self, browser):
        # A program, not a browser: none of the headers that a browser sends.
        with httpx.Client(base_url=browser.base_url) as program:

            def ask(method, path, status, key=API_KEY, **body):
                answer = program.request(
                    method,
                    f"/accounts/{path}",
                    json=body if method in ("PUT", "PATCH") else None,
                    headers={"Authorization": f"Bearer {key}".encode("latin-1")},
                )
                assert answer.status_code == status, answer.text
                is_json = answer.headers.get("content-type") == "application/json"
                return answer.json() if is_json else None

            yield ask

    NEW = {"name": "Zoë", "password": "tigercloudpiano", "layout": "young"}

    def test_an_account_from_beginning_to_end(self, browser, ask):
        made = ask("PUT", "u-1", 201, **self.NEW)
        assert made == {"name": "zoë", "layout": "young", "open": True}
        assert ask("GET", "u-1", 200) == made
        browser.sign_in("zoë")
        chat = browser.say("hello")[0]["chat"]

        changed = ask("PATCH", "u-1", 200, name="zoe", layout="teen")
        assert changed == {"name": "zoe", "layout": "teen", "open": True}
        assert browser.json_at("/student/me") == {"name": "zoe", "layout": "teen"}

        ask("PATCH", "u-1", 200, password="riverstonelamp")
        assert browser.get("/student/me").status_code == 401
        form = {"name": "zoe", "password": "tigercloudpiano"}
        assert browser.post("/student/sign-in", json=form).status_code == 403
        ask("PATCH", "u-1", 200, password="tigercloudpiano")

        browser.sign_in("zoe")
        assert ask("DELETE", "u-1/chats", 204) is None
        assert browser.json_at("/student/chats") == []
        assert browser.get(f"/student/chats/{chat}").status_code == 404
        assert ask("DELETE", "u-1", 204) is None
        assert browser.get("/student/me").status_code == 401
        for method, path in (
            ("GET", "u-1"),
            ("DELETE", "u-1"),
            ("DELETE", "u-1/chats"),
        ):
            ask(method, path, 404)
        ask("PATCH", "u-1", 404, open=True)

    def test_a_closed_account_says_whom_to_ask(self, browser, ask):
        browser.sign_in("maya")
        assert ask("PATCH", "snflwr-maya", 200, open=False)["open"] is False
        assert browser.get("/student/me").status_code == 401
        form = {"name": "maya", "password": "tigercloudpiano"}
        refused = browser.post("/student/sign-in", json=form)
        assert refused.status_code == 403 and "set-cookie" not in refused.headers
        assert refused.json()["problem"].startswith("This account isn't open right now")
        # Only who knows the password hears that.
        wrong = browser.post("/student/sign-in", json={**form, "password": "wrong"})
        assert "don't go together" in wrong.json()["problem"]
        ask("PATCH", "snflwr-maya", 200, open=True)
        browser.sign_in("maya")

    def test_only_snflwr_api_gets_in(self, browser, ask):
        browser.sign_in("maya")
        for method, path in (
            ("GET", "snflwr-maya"),
            ("PUT", "u-1"),
            ("PATCH", "snflwr-maya"),
            ("DELETE", "snflwr-maya"),
            ("DELETE", "snflwr-maya/chats"),
        ):
            assert browser.request(method, f"/accounts/{path}").status_code == 401
            for key in ("wrong", API_KEY + "x", API_KEY[:-1], "\xe9"):
                ask(method, path, 401, key=key)
        assert browser.json_at("/student/me")["name"] == "maya"

    def test_no_chat_can_be_seen(self, browser, ask):
        browser.sign_in("maya")
        browser.say("a secret")
        assert ask("GET", "snflwr-maya", 200) == {
            "name": "maya",
            "layout": "young",
            "open": True,
        }
        assert ask("GET", "snflwr-maya/chats", 405) is None

    def test_what_is_taken_or_wrong_is_refused_and_changes_nothing(self, ask):
        ask("PUT", "u-1", 409, **{**self.NEW, "name": "Maya@snflwr.local"})
        ask("PUT", "snflwr-maya", 409, **self.NEW)
        ask("PATCH", "snflwr-maya", 409, name="leo", layout="teen")
        # Without Open WebUI there is nobody to ask for the password.
        ask("PUT", "u-1", 400, name="zoe", layout="teen")
        ask("PUT", "u-1", 400, name="zoe", password="tigercloudpiano")
        for wrong in (
            {},
            {"name": "!"},
            {"name": "x" * 201},
            {"password": "short"},
            {"password": "x" * 201},
            {"layout": "old"},
            {"open": 1},
            {"open": None},
            {"layout": "teen", "role": "admin"},
        ):
            ask("PATCH", "snflwr-maya", 400, **wrong)
        before = {"name": "maya", "layout": "young", "open": True}
        assert ask("GET", "snflwr-maya", 200) == before
        # The same name again is no change.
        assert ask("PATCH", "snflwr-maya", 200, name="maya") == before


def test_old_chats_are_deleted_while_it_runs(api, tmp_path, monkeypatch, caplog):
    caplog.set_level("INFO", "student_page.old_chats")
    monkeypatch.setattr(old_chats, "EVERY", 0.05)
    monkeypatch.setattr(store_module, "_PATIENCE", 0.5)
    failures = [Store.delete_old_chats, "a full disk", "a full disk"]

    def fail_twice(store):
        if len(failures) > 1:
            raise DatabaseFailed(failures.pop())
        return failures[0](store)

    monkeypatch.setattr(Store, "delete_old_chats", fail_twice)
    with served(api.app) as api_url, page_for(api_url, tmp_path) as browser:
        browser.sign_in("leo")
        old = browser.say("the old chat")[0]["chat"]
        # As if it had been written long ago. The new one is from now.
        with the_file(tmp_path) as store:
            store._db.execute("UPDATE chats SET used_at = used_at - 181 * 86400")
        new = browser.say("the new chat")[0]["chat"]
        until(lambda: "deleted 1 old chats" in caplog.text)
        assert [chat["id"] for chat in browser.json_at("/student/chats")] == [new]
        assert browser.get(f"/student/chats/{old}").status_code == 404
        # Nor is it left in the log beside the file.
        until(lambda: (tmp_path / "student-page.db-wal").stat().st_size == 0)
        # While another program reads, the log stays, and that is said.
        with the_file(tmp_path) as store:
            store._db.execute("BEGIN")
            store.check()
            browser.say("one more")
            until(lambda: "may still be in the log" in caplog.text, 15)
        until(lambda: (tmp_path / "student-page.db-wal").stat().st_size == 0)
    assert caplog.text.count("old chats could not be deleted") == 2


def test_chats_are_kept_as_long_as_snflwr_api_keeps_its_copy():
    days = snflwr_config.safety_config.CONVERSATION_RETENTION_DAYS
    assert store_module.CHATS_LAST == days * 24 * 3600


def test_the_words_are_those_of_snflwr_api():
    """What the page and snflwr-api both say has to stay the same in both."""
    from scripts import owui_connect

    from core.proxy_messages import HELP_ANY_TIME

    def read(path):
        return (REPO_ROOT / path).read_text(encoding="utf-8")

    assert NO_ANSWER.endswith(HELP_ANY_TIME.strip())
    ours = owui_connect._WAITING_TEXT
    help_lines = ours[ours.index("If something is worrying you") :]
    assert web._closed().words.endswith(help_lines)
    message = re.search(
        r"const NOT_REACHED =(.*?);", read("student_page/page/server.js"), re.S
    )
    joined = "".join(re.findall(r"'([^']*)'", message[1])).replace("’", "'")
    assert joined.endswith(HELP_ANY_TIME.strip())

    young = read("student_page/page/chat.js").partition("const IDEAS_TEEN")[0]
    first_questions = re.findall(r"^\s*text: '(.*)',$", young, re.M)
    assert len(first_questions) == 6
    ours = Path(owui_connect.__file__).read_text(encoding="utf-8")
    for question in first_questions:
        assert question in ours

    replies = read("safety/disclosure_response.py")
    window = read("student_page/page/dialogs.js")
    for line in (
        "988 (the Suicide & Crisis Lifeline",
        "1-800-422-4453 (Childhelp), or text GO to that number",
        "HOME to 741741 (Crisis Text Line)",
        "The help is free, and someone is there day and night.",
    ):
        assert line in replies and line in window, line
    assert tutor.NAME_THIS_CHAT in read("api/routes/ollama_proxy/chat_title.py")


# -- the saved chats ---------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    store = with_students(tmp_path)
    yield store
    store.close()


def _open_once(file):
    Store(file, FILE_KEY).close()


class TestStore:
    def test_no_word_is_readable_in_the_file(self, store, tmp_path):
        maya, _ = store.student_named("maya")
        chat = store.add_question(maya.id, None, "marmalade").chat_id
        store.name_chat(chat, "rhubarb")
        store.add_answer(chat, "gooseberry", True)
        files = list(tmp_path.iterdir())
        assert len(files) == 3  # the file, SQLite's log and the index of the log
        for file in files:
            content = file.read_bytes()
            for word in (b"marmalade", b"rhubarb", b"gooseberry", b"maya", b"SQLite"):
                assert word not in content, file
            assert file.stat().st_mode & 0o077 == 0, file
        with pytest.raises(WrongKey):
            Store(tmp_path / "student-page.db", bytes([4] * 32))

    def test_several_programs_may_open_a_new_file_at_once(self, tmp_path):
        file = tmp_path / "student-page.db"
        with multiprocessing.get_context("spawn").Pool(8) as programs:
            programs.map(_open_once, [file] * 24, chunksize=1)

    def test_a_new_password_signs_out_everywhere(self, store):
        maya, _ = store.student_named("maya")
        token = store.sign_in(maya.id)
        assert store.signed_in(token) == maya
        assert store.change_account("snflwr-maya", password_hash="hash")
        assert store.signed_in(token) is None
        assert not store.change_account("nobody", password_hash="hash")

    def test_a_sign_in_ends_after_four_weeks(self, store, monkeypatch):
        maya, _ = store.student_named("maya")
        token = store.sign_in(maya.id)
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 28 * 24 * 3600 - 10)
        assert store.signed_in(token) == maya
        monkeypatch.setattr(time, "time", lambda: now + 28 * 24 * 3600 + 1)
        assert store.signed_in(token) is None

    def test_removing_a_student_removes_everything_of_theirs(self, store):
        maya, _ = store.student_named("maya")
        leo, _ = store.student_named("leo")
        kept = store.add_question(leo.id, None, "hi").chat_id
        chat = store.add_question(maya.id, None, "hi").chat_id
        store.sign_in(maya.id)
        assert store.remove_student("snflwr-maya")
        # An answer that was still being written has nowhere to go.
        store.add_answer(chat, "late", True)
        counts = {
            table: store._one(f"SELECT COUNT(*) FROM {table}")[0]
            for table in ("students", "sign_ins", "chats", "messages")
        }
        assert counts == {"students": 1, "sign_ins": 0, "chats": 1, "messages": 1}
        assert len(store.messages(leo.id, kept)) == 1
        assert not store.remove_student("snflwr-maya")

    def test_a_removal_that_leaves_words_in_the_log_is_said(
        self, store, tmp_path, caplog
    ):
        reader = Store(tmp_path / "student-page.db", FILE_KEY)
        store._db.execute("PRAGMA busy_timeout = 50")
        reader._db.execute("BEGIN")
        reader.check()
        assert store.remove_student("snflwr-maya")
        assert "still in the log beside the file" in caplog.text
        reader.close()
        assert store.clear_log()

    def test_only_what_nobody_used_for_180_days_is_deleted(self, store, monkeypatch):
        maya, _ = store.student_named("maya")
        started = time.time()

        def after(days):
            monkeypatch.setattr(time, "time", lambda: started + days * 24 * 3600)

        for _ in range(store_module._OLD_CHATS_AT_ONCE + 1):
            old = store.add_question(maya.id, None, "a word").chat_id
        used_later = store.add_question(maya.id, None, "hi").chat_id
        token = store.sign_in(maya.id)
        after(1)
        store.add_question(maya.id, used_later, "hi again")
        after(180)
        assert store.delete_old_chats() == 0
        after(180.5)
        assert store.delete_old_chats() == store_module._OLD_CHATS_AT_ONCE
        assert store.delete_old_chats() == 1
        assert store.delete_old_chats() == 0
        store.delete_old_sign_ins()
        assert [chat.id for chat in store.chats(maya.id)] == [used_later]
        assert store.messages(maya.id, old) is None
        assert store._one("SELECT COUNT(*) FROM messages") == (2,)
        assert store._one("SELECT COUNT(*) FROM sign_ins") == (0,)
        assert store.signed_in(token) is None

    def test_a_name_is_used_once(self, store):
        with pytest.raises(Taken):
            store.add_student(" MAYA", "another", Layout.TEEN, "hash")
        with pytest.raises(StoreError, match="a letter or a digit"):
            store.add_student(" @snflwr.local", "another", Layout.TEEN, "hash")

    def test_a_backup_can_be_put_back(self, store, tmp_path, monkeypatch):
        """With the function that saves the chats of the chat page today."""
        from storage.app_data_backup import backup_chat_database, restore_chat_database

        maya, _ = store.student_named("maya")
        store.add_question(maya.id, None, "from before")
        monkeypatch.setenv("CHAT_DB_ENCRYPTION_KEY", FILE_KEY.hex())
        file = tmp_path / "student-page.db"
        saved = backup_chat_database(file, tmp_path / "saved", lambda: "")
        store.remove_student("snflwr-maya")
        store.close()
        file.unlink()
        restore_chat_database(saved, file, tmp_path / "replaced")
        with the_file(tmp_path) as again:
            chat = again.chats(maya.id)[0]
            assert again.messages(maya.id, chat.id)[0].text == "from before"

    def test_a_closed_student_can_leave_nothing(self, store):
        """Also when the account is closed while a request of theirs is under way."""
        maya, _ = store.student_named("maya")
        chat = store.add_question(maya.id, None, "hi").chat_id
        token = store.sign_in(maya.id)
        assert store.change_account("snflwr-maya", is_open=False)
        assert store.signed_in(token) is None
        assert store.sign_in(maya.id) is None
        assert store.add_question(maya.id, chat, "hi") is None
        assert store.add_question(maya.id, None, "hi") is None
        assert len(store.messages(maya.id, chat)) == 1

    def test_a_change_that_fails_leaves_nothing(self, store, monkeypatch):
        maya, _ = store.student_named("maya")

        def full(*_):
            raise OSError("the disk is full")

        monkeypatch.setattr(store, "_add_message", full)
        with pytest.raises(OSError):
            store.add_question(maya.id, None, "hi")
        assert store.chats(maya.id) == []


# -- the smaller parts -------------------------------------------------------------------


def test_a_child_may_type_the_words_as_a_tablet_writes_them():
    stored = passwords.hash_of("tigercloudpiano")
    for typed in ("tigercloudpiano", "Tiger cloud piano ", "TIGER CLOUD PIANO"):
        assert passwords.is_right(typed, stored), typed
    for typed in ("", "tigercloud", "tiger-cloud-piano"):
        assert not passwords.is_right(typed, stored), typed
    with_capitals = passwords.hash_of("Blue Whale 7")
    assert passwords.is_right("Blue Whale 7", with_capitals)
    assert not passwords.is_right("blue whale 7", with_capitals)
    assert not passwords.is_right("anything", None)
    assert not passwords.is_right("anything", "damaged")


def test_nobodys_password_takes_as_long_as_a_real_one():
    # The same settings are the same work.
    real = passwords.hash_of("tigercloudpiano").rsplit("$", 2)[0]
    assert passwords._NOBODYS.rsplit("$", 2)[0] == real


def test_guessing_stops_and_goes_on_later():
    now = 0.0
    attempts = Attempts(clock=lambda: now)
    assert all(attempts.allow("maya") for _ in range(MOST))
    now = WITHIN / 2
    assert not attempts.allow("maya")
    assert attempts.allow("leo")
    now = WITHIN
    assert attempts.allow("maya")
    assert all(attempts.allow("maya") for _ in range(MOST - 1))
    assert not attempts.allow("maya")
    attempts.forget("maya")
    assert attempts.allow("maya")


def test_names_that_nobody_tries_are_forgotten():
    now = 0.0
    attempts = Attempts(clock=lambda: now)
    for number in range(2_500):
        attempts.allow(str(number))
    now = WITHIN
    attempts.allow("maya")
    assert set(attempts._names) == {"maya"}


class TestConfig:
    @pytest.fixture(autouse=True)
    def _environment(self, monkeypatch, tmp_path):
        for name in ("LISTEN", "PLAIN_HTTP"):
            monkeypatch.delenv(f"STUDENT_PAGE_{name}", raising=False)
        monkeypatch.delenv("SNFLWR_API_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", API_KEY)
        monkeypatch.setenv("STUDENT_PAGE_DATA", str(tmp_path / "data"))
        monkeypatch.setenv("STUDENT_PAGE_KEY", "0f" * 32)

    def test_what_is_not_set(self, monkeypatch):
        assert Config.from_environment() == Config(
            "127.0.0.1", 3100, "http://127.0.0.1:39150", API_KEY, True
        )
        assert config.key() == bytes([15] * 32)
        monkeypatch.setenv("INTERNAL_API_KEY", " ")
        with pytest.raises(ConfigError, match="INTERNAL_API_KEY is not set"):
            Config.from_environment()

    def test_what_is_set(self, monkeypatch):
        monkeypatch.setenv("STUDENT_PAGE_LISTEN", "[::1]:80")
        monkeypatch.setenv("SNFLWR_API_URL", "http://api:39150/")
        monkeypatch.setenv("STUDENT_PAGE_PLAIN_HTTP", "true")
        monkeypatch.setenv("STUDENT_PAGE_OPEN_WEBUI_URL", "http://chat:8080/")
        assert Config.from_environment() == Config(
            "::1", 80, "http://api:39150", API_KEY, False, "http://chat:8080"
        )

    @pytest.mark.parametrize("listen", ["3100", "host", "host:port", "a@b:1", "h:0/x"])
    def test_an_address_that_is_none(self, monkeypatch, listen):
        monkeypatch.setenv("STUDENT_PAGE_LISTEN", listen)
        with pytest.raises(ConfigError, match="STUDENT_PAGE_LISTEN"):
            Config.from_environment()

    @pytest.mark.parametrize("key", ["0f", "0g" * 32, "é" * 64, "0f" * 33])
    def test_a_key_that_is_none(self, monkeypatch, key):
        monkeypatch.setenv("STUDENT_PAGE_KEY", key)
        with pytest.raises(ConfigError) as problem:
            config.key()
        assert key not in str(problem.value)

    def test_accounts_on_the_command_line(self, monkeypatch, capsys):
        def run(*arguments, typed=""):
            monkeypatch.setattr("sys.stdin", io.StringIO(typed))
            return main(list(arguments)), capsys.readouterr().err

        add = ("add-student", "--name", "Maya", "--snflwr-user", "u1", "--layout")
        assert run(*add, "young", typed="tigercloudpiano\n") == (0, "")
        assert (
            "already used"
            in run(*add[:4], "u2", "--layout", "teen", typed="tigercloudpiano")[1]
        )
        assert "an account already" in run(*add, "teen", typed="tigercloudpiano")[1]
        assert (
            "8 to 200 characters"
            in run("set-password", "--name", "maya", typed="short")[1]
        )
        assert run("set-password", "--name", "maya", typed="riverstonelamp")[0] == 0
        store = Store(config.data_file(), config.key())
        maya, stored = store.student_named("maya")
        store.close()
        assert maya.layout is Layout.YOUNG
        assert passwords.is_right("riverstonelamp", stored)
        assert run("remove-student", "--name", "maya") == (0, "")
        assert "no student" in run("remove-student", "--name", "maya")[1]
        monkeypatch.setenv("STUDENT_PAGE_KEY", "0e" * 32)
        status, said = run("remove-student", "--name", "maya")
        assert status == 1 and "STUDENT_PAGE_KEY is not the key" in said
