"""Children's logins and chats come over from Open WebUI, and nobody sees a chat."""

import json
import time

import httpx
import pytest
from scripts import chats_to_student_page as program
from student_page.config import Config
from student_page.store import Layout, Message, Store
from student_page.web import make_app

from core import child_login
from core.chats_to_student_page import StudentPage, messages_of, move_children
from tests.fake_chat_page import PAGE, FakeChatPage
from tests.test_chat_page_copy import OWNER, _account, _child
from tests.test_student_page import API_KEY, FILE_KEY, served

SECRET = "something about somebody at home"


class ChatPageWithWords(FakeChatPage):
    """The stand-in for Open WebUI, which also shows a chat to its owner."""

    def __init__(self, users):
        super().__init__(users)
        self.words = {}  # chat -> its title and messages
        self.passwords = {}  # account -> password
        self.tries = []  # what was tried to sign in
        self.sign_in_status = None  # an answer in place of the right one

    def email_of(self, user_id):
        if user_id == OWNER:
            return super().email_of(user_id)
        return f"{user_id}@{child_login.EMAIL_DOMAIN}"

    def write(self, owner, days_old, messages, archived=False, title="About it"):
        chat_id = self.add_chat(owner, days_old, archived=archived)
        self.words[chat_id] = (title, messages)
        return chat_id

    def answer(self, method, path, query, token, body):
        if path == "/api/v1/auths/signin":
            self.tries.append((body["email"], body["password"]))
            if self.sign_in_status:
                return self.sign_in_status, {"detail": "not now"}
            for user_id, password in self.passwords.items():
                if (self.email_of(user_id), password) == tuple(body.values()):
                    return 200, {"id": user_id, "token": f"jwt-{user_id}"}
            return 400, {"detail": "The email or password provided is incorrect."}
        chat_id = path.removeprefix("/api/v1/chats/")
        if method != "GET" or chat_id not in self.words:
            return super().answer(method, path, query, token, body)
        me = self._account_of(token)
        if self.users[me] not in ("user", "admin") or self.chats[chat_id].owner != me:
            return 401, {"detail": "not found"}
        title, messages = self.words[chat_id]
        return 200, {
            "id": chat_id,
            "title": title,
            "updated_at": self.chats[chat_id].used_at,
            "chat": {"history": messages},
        }


def _history(*messages):
    """A chat without other versions of an answer."""
    known, before = {}, None
    for number, (role, content) in enumerate(messages):
        name = f"m{number}"
        known[name] = {"role": role, "content": content, "parentId": before}
        before = name
    return {"messages": known, "currentId": before}


QUESTION = _history(("user", SECRET), ("assistant", "I'm glad that you told me."))


@pytest.fixture
def chat_page(monkeypatch):
    fake = ChatPageWithWords({OWNER: "admin"})
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def db(each_database, chat_page):
    _account(each_database, OWNER, "admin")
    _account(each_database, "ana", "parent")
    return each_database


@pytest.fixture
def page(tmp_path, chat_page):
    """The real student page, and a second look into its file."""
    store = Store(tmp_path / "student-page.db", FILE_KEY)
    look = Store(tmp_path / "student-page.db", FILE_KEY)
    settings = Config(
        "127.0.0.1", 0, "http://127.0.0.1:9", API_KEY, True, chat_page.url
    )
    with served(make_app(settings, store)) as url:
        yield url, look
    look.close()


def _move(db, url, key=API_KEY):
    with StudentPage(url, key) as student_page:
        return {moved.user_id: moved for moved in move_children(db, student_page)}


def _chats(look, name):
    student, _ = look.student_named(name)
    return {
        chat.id: (chat.title, chat.used_at, look.messages(student.id, chat.id))
        for chat in look.chats(student.id)
    }


def test_logins_and_chats_come_over_and_a_second_run_changes_nothing(
    db, chat_page, page
):
    url, look = page
    _child(db, chat_page, "maya")
    _child(db, chat_page, "leo")
    db.execute_write("UPDATE child_profiles SET age = 14 WHERE profile_id = 'leo'")
    _child(db, chat_page, OWNER, linked_to=OWNER)  # an adult, not a child
    kept = chat_page.write("maya", 179, QUESTION, title="Fractions")
    put_away = chat_page.write("maya", 3, QUESTION, archived=True)
    chat_page.write("maya", 181, QUESTION)
    chat_page.write("maya", 1, {"messages": {}, "currentId": None})
    many = [chat_page.write("leo", 2, QUESTION) for _ in range(PAGE + 1)]

    moved = _move(db, url)
    assert set(moved) == {"maya", "leo"}
    assert not any(one.problem for one in moved.values())
    maya = _chats(look, "maya")
    assert set(maya) == {kept, put_away}
    title, used_at, messages = maya[kept]
    assert (title, used_at) == ("Fractions", chat_page.chats[kept].used_at)
    assert messages == [
        Message("user", SECRET, True),
        Message("assistant", "I'm glad that you told me.", True),
    ]
    assert set(_chats(look, "leo")) == set(many)
    assert look.account("maya").layout is Layout.YOUNG
    assert look.account("leo").layout is Layout.TEEN
    assert look.account(OWNER) is None
    later = chat_page.write("maya", 0, QUESTION)
    again = _move(db, url)
    assert again["maya"].problem is None
    assert set(_chats(look, "maya")) == {kept, put_away, later}
    # Open WebUI keeps everything, and no sign-in stays open there.
    assert len(chat_page.chats) == 5 + PAGE + 1
    assert set(chat_page.signed_out) >= {"maya", "leo"}


def test_a_child_who_waits_for_consent_stays_out(db, chat_page, page):
    url, look = page
    _child(db, chat_page, "maya")
    chat = chat_page.write("maya", 1, QUESTION)
    chat_page.users["maya"] = "pending"
    assert _move(db, url)["maya"].problem is None
    assert not look.account("maya").is_open
    assert set(_chats(look, "maya")) == {chat}
    assert chat_page.users["maya"] == "pending"


def test_what_goes_wrong_with_one_child_is_said_and_the_others_go_on(
    db, chat_page, page
):
    url, look = page
    for name in ("ada", "ben", "cleo", "dan"):
        _child(db, chat_page, name)
        chat_page.write(name, 1, QUESTION)
    del chat_page.users["ada"]
    chat_page.write(
        "ben", 1, {"messages": {"m": {"content": SECRET}}, "currentId": "m"}
    )
    chat_page.users["cleo"] = "admin"
    moved = _move(db, url)
    assert "no such account" in moved["ada"].problem
    assert "unexpected answer" in moved["ben"].problem
    assert "administrator" in moved["cleo"].problem
    assert moved["dan"].problem is None and len(_chats(look, "dan")) == 1
    # The one with the fault has the login, and gets the rest with the next run.
    assert look.account("ben")


def test_a_name_that_somebody_else_has_is_not_taken_away(db, chat_page, page):
    url, look = page
    look.add_student("maya", "another-child", Layout.TEEN, "hash")
    _child(db, chat_page, "maya")
    chat_page.write("maya", 1, QUESTION)
    moved = _move(db, url)["maya"]
    assert "already used" in moved.problem
    assert _chats(look, "maya") == {}


@pytest.fixture
def run(db, monkeypatch, capsys):
    monkeypatch.setattr(program, "DatabaseManager", lambda: db)
    monkeypatch.setenv("INTERNAL_API_KEY", API_KEY)

    def run(url):
        monkeypatch.setenv("STUDENT_PAGE_URL", url)
        status = program.main()
        return status, *capsys.readouterr()

    return run


def test_the_program_says_no_word_about_chats(chat_page, db, page, run, caplog):
    url, _ = page
    _child(db, chat_page, "maya")
    for _ in range(7):
        chat_page.write("maya", 1, QUESTION, title=SECRET)
    assert run(url) == (0, "maya\n", "")
    assert SECRET not in caplog.text

    # Something in the chat that can't be read is no reason to tell what it says.
    broken = {
        "messages": {"m": {"role": "user", "content": SECRET}},
        "currentId": ["m"],
    }
    chat_page.write("maya", 1, broken)
    status, said, problems = run(url)
    assert status == 1 and "NOT COMPLETE: maya" in problems
    assert SECRET not in said + problems + caplog.text


def test_the_program_says_what_it_cannot_reach(chat_page, db, page, run, monkeypatch):
    url, _ = page
    _child(db, chat_page, "maya")
    assert "Set STUDENT_PAGE_URL" in run("")[2]
    status, _, problems = run("http://127.0.0.1:9")
    assert status == 1 and "The student page did not answer" in problems
    chat_page.stop()
    status, _, problems = run(url)
    assert status == 1 and "Stopped: The chat page did not answer" in problems
    monkeypatch.setenv("INTERNAL_API_KEY", "wrong")
    chat_page.start(chat_page.port)
    assert "INTERNAL_API_KEY the same" in run(url)[2]


def _sign_in(url, name, password):
    return httpx.post(
        f"{url}/student/sign-in",
        json={"name": name, "password": password},
        headers={"Sec-Fetch-Site": "same-origin"},
    )


def test_a_child_keeps_the_password(db, chat_page, page):
    url, look = page
    for name in ("maya", "leo"):
        _child(db, chat_page, name)
    chat_page.passwords = {"maya": "tigercloudpiano", "leo": "My own Word"}
    _move(db, url)
    assert _sign_in(url, "maya", "riverstonelamp").status_code == 403
    assert look.student_named("maya")[1] is None
    # As a tablet writes it.
    assert _sign_in(url, "maya", "Tigercloudpiano ").status_code == 200
    assert _sign_in(url, "leo", "my own word").status_code == 403
    assert _sign_in(url, "leo", "My own Word").status_code == 200
    assert {"maya", "leo"} <= set(chat_page.signed_out)

    # From now on the page knows them itself, as exactly as Open WebUI did.
    chat_page.stop()
    assert _sign_in(url, "maya", "tigercloudpiano").status_code == 200
    assert _sign_in(url, "maya", "riverstonelamp").status_code == 403
    assert _sign_in(url, "leo", "My own Word").status_code == 200
    assert _sign_in(url, "leo", "my own word").status_code == 403


def test_without_an_answer_from_open_webui_nobody_gets_in(db, chat_page, page):
    url, look = page
    _child(db, chat_page, "maya")
    _child(db, chat_page, "leo")
    chat_page.passwords = {"maya": "tigercloudpiano"}
    _move(db, url)
    chat_page.sign_in_status = 429
    refused = _sign_in(url, "maya", "tigercloudpiano")
    assert refused.status_code == 503 and "set-cookie" not in refused.headers
    chat_page.sign_in_status = None
    # The name belongs to somebody else over there by now.
    look.change_account("maya", name="maya2")
    look.change_account("leo", name="maya")
    assert _sign_in(url, "maya", "tigercloudpiano").status_code == 403
    chat_page.stop()
    refused = _sign_in(url, "maya", "tigercloudpiano")
    assert refused.status_code == 503
    assert "check passwords right now" in refused.json()["problem"]
    assert look.student_named("maya")[1] is None


def test_only_what_the_child_sees_of_a_chat():
    history = {
        "currentId": "d",
        "messages": {
            "a": {"role": "user", "content": " first ", "parentId": None},
            "b": {"role": "assistant", "content": "old answer", "parentId": "a"},
            "c": {
                "role": "assistant",
                "content": "stopped",
                "parentId": "a",
                "done": False,
            },
            "s": {"role": "system", "content": "not seen", "parentId": "c"},
            "e": {"role": "assistant", "content": "", "parentId": "s"},
            "d": {
                "role": "user",
                "content": [{"type": "text", "text": "see"}, {"type": "image_url"}],
                "parentId": "e",
            },
        },
    }
    assert messages_of({"history": history}) == [
        {"role": "user", "text": "first", "whole": True},
        {"role": "assistant", "text": "stopped", "whole": False},
        {"role": "user", "text": "see", "whole": True},
    ]
    # A chain that leads back to itself ends all the same.
    history["messages"]["a"]["parentId"] = "d"
    assert len(messages_of({"history": history})) == 3
    assert messages_of({}) == []


def test_a_chat_that_the_page_cannot_keep_is_refused(page):
    url, look = page
    look.add_student("maya", "u-1", Layout.YOUNG, "hash")
    look.add_student("leo", "u-2", Layout.TEEN, "hash")
    good = {
        "title": "\ud800 A title",
        "used_at": int(time.time()),
        "messages": [{"role": "user", "text": "hi", "whole": True}],
    }

    def put(path, chat, key=API_KEY):
        return httpx.put(
            f"{url}/accounts/{path}",
            content=json.dumps(chat),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
        ).status_code

    assert put("u-1/chats/c-1", good, key="wrong") == 401
    for wrong in (
        {**good, "messages": []},
        {**good, "messages": [{"role": "system", "text": "hi", "whole": True}]},
        {**good, "messages": [{"role": "user", "text": "", "whole": True}]},
        {**good, "used_at": int(time.time() * 1000)},
        {"title": "x"},
    ):
        assert put("u-1/chats/c-1", wrong) == 400
    assert put("u-1/chats/not%20an%20id", good) == 400
    assert put("nobody/chats/c-1", good) == 404
    assert put("u-1/chats/c-1", good) == 201
    assert put("u-1/chats/c-1", good) == 200
    assert put("u-2/chats/c-1", good) == 409
    assert _chats(look, "leo") == {}
