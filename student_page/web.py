"""What the page asks this program for."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any, AsyncIterator, Callable, Optional, TypeVar

from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from student_page import accounts, passwords
from student_page.answers import (
    NO_ANSWER,
    Answers,
    InOrder,
    NoSuchChat,
    Page,
    StillAnswering,
)
from student_page.assets import Assets
from student_page.attempts import Attempts
from student_page.config import Config
from student_page.incoming import Refused, json_of, not_understood
from student_page.old_chats import delete_again_and_again
from student_page.open_webui import OpenWebUI, OpenWebUIError
from student_page.store import (
    SIGN_IN_LASTS,
    DatabaseFailed,
    Store,
    StoreError,
    Student,
    sign_in_name,
)
from student_page.tutor import Tutor, TutorError, Writer, whole_letters

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Checking a password takes 19 MB of memory and a processor for a moment. Each thread
# keeps that memory for the next one, so their number decides how much the program needs.
_PASSWORDS_AT_ONCE = 4

_FOR_EVERY_ANSWER = {
    # Only this program's own files run, and nothing connects anywhere else.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "font-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
}


def _sign_in_first() -> Refused:
    return Refused(401, "Please sign in first.")


def _wrong_password() -> Refused:
    return Refused(
        403,
        "That name and password don't go together. Check both and try again, or ask the "
        "grown-up who gave them to you.",
    )


def _closed() -> Refused:
    # The end is the same as in scripts/owui_connect.py. A child may have come to tell
    # something, so the help is named here too.
    return Refused(
        403,
        "This account isn't open right now. You didn't do anything wrong. A parent or "
        "your school has to say yes before you can chat here, and sometimes we have to "
        "ask them again. Ask your parent to finish the consent step on their snflwr.ai "
        "page. At school, ask your teacher. Then sign in again.\n\n"
        "If something is worrying you or you don't feel safe, tell a grown-up you trust. "
        "You can call or text 988 at any time, day or night. If someone is hurting you, "
        "it isn't your fault, and you can call 1-800-422-4453 (Childhelp). If you are in "
        "danger right now, call 911.",
    )


def make_app(config: Config, store: Store) -> ASGIApp:
    """The whole program. It closes the store when it stops."""
    site = _Site(config, store)
    app = Starlette(
        routes=[
            Route("/", site.assets.page),
            Route("/page/{file}", site.assets.file),
            Route("/health", site.health),
            Route("/student/me", site.me),
            Route("/student/sign-in", site.sign_in, methods=["POST"]),
            Route("/student/sign-out", site.sign_out, methods=["POST"]),
            Route("/student/chats", site.chats),
            Route("/student/chats/{id}", site.chat),
            Route("/student/messages", site.message, methods=["POST"]),
            Route("/student/settings", site.settings, methods=["POST"]),
            *site.accounts.routes,
        ],
        exception_handlers={
            Refused: _refused,
            NoSuchChat: _no_such_chat,
            StillAnswering: _still_answering,
            ClientDisconnect: _nobody_there,
            StoreError: _broken,
            DatabaseFailed: _broken,
            # A fault in this program. The server also writes it to its log.
            Exception: _no_answer,
        },
        lifespan=site.running,
    )
    return _Protected(app)


class _Protected:
    """What holds for every request and every answer."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        from_snflwr_api = scope["path"].startswith(accounts.PATH)
        about_a_student = from_snflwr_api or scope["path"].startswith("/student/")

        async def send_protected(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(_FOR_EVERY_ANSWER)
                if about_a_student:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        # Another website can't write in a student's name. snflwr-api shows a key instead,
        # which no browser has.
        if (
            scope["method"] in ("GET", "HEAD")
            or from_snflwr_api
            or _is_from_our_page(Headers(scope=scope))
        ):
            await self._app(scope, receive, send_protected)
        else:
            await Response(status_code=403)(scope, receive, send_protected)


def _is_from_our_page(headers: Headers) -> bool:
    site = headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    # Browsers from before 2023 on an iPad don't send it.
    _, scheme_ends, origin = headers.get("origin", "").partition("://")
    return bool(scheme_ends and origin) and origin == headers.get("host")


async def _refused(request: Request, refused: Exception) -> Response:
    assert isinstance(refused, Refused)  # nosec B101 - registered for this class only
    return JSONResponse({"problem": refused.words}, refused.status)


async def _no_such_chat(request: Request, problem: Exception) -> Response:
    return JSONResponse({"problem": "This chat isn't here any more."}, 404)


async def _still_answering(request: Request, problem: Exception) -> Response:
    words = "I'm still answering your last message in this chat."
    return JSONResponse({"problem": words}, 409)


async def _nobody_there(request: Request, problem: Exception) -> Response:
    return Response(status_code=400)


async def _broken(request: Request, problem: Exception) -> Response:
    logger.error("the saved chats can't be used", exc_info=problem)
    return await _no_answer(request, problem)


async def _no_answer(request: Request, problem: Exception) -> Response:
    return JSONResponse({"problem": NO_ANSWER}, 503)


class _AnswerResponse(StreamingResponse):
    """An answer while it arrives. It tells the page's end when nobody reads any more."""

    def __init__(self, page: Page) -> None:
        super().__init__(page.lines(), media_type="application/x-ndjson")
        self._page = page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._page.left.set()


class _Site:
    def __init__(self, config: Config, store: Store) -> None:
        self.assets = Assets()
        self._store = store
        self._database = InOrder()
        self._passwords = ThreadPoolExecutor(
            _PASSWORDS_AT_ONCE, thread_name_prefix="password"
        )
        self._attempts = Attempts()
        self._tutor = Tutor(config.api_url, config.api_key)
        self._open_webui = OpenWebUI(config.open_webui_url)
        self.accounts = accounts.Accounts(
            store,
            self._database,
            self._hash_of,
            config.api_key,
            can_ask_open_webui=self._open_webui.is_there,
        )
        self._answers = Answers(store, self._database, self._tutor)
        self._secure = config.secure_cookies
        # Browsers take a name with this beginning only over HTTPS and from this host.
        self._cookie = "__Host-snflwr-student" if self._secure else "snflwr-student"

    @asynccontextmanager
    async def running(self, app: Starlette) -> AsyncIterator[None]:
        deleting = asyncio.create_task(
            delete_again_and_again(self._store, self._database)
        )
        try:
            yield
        finally:
            deleting.cancel()
            await self._answers.finish()
            await self._tutor.close()
            await self._open_webui.close()
            self._passwords.shutdown()
            self._database.close()
            self._store.close()

    async def _with_passwords(self, work: Callable[..., T], *args: Any) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._passwords, work, *args)

    async def _hash_of(self, password: str) -> str:
        return await self._with_passwords(passwords.hash_of, password)

    async def _is_right_in_open_webui(self, student: Student, password: str) -> bool:
        """For a student who hasn't signed in here yet. From now on the page knows it."""
        try:
            right = await self._open_webui.password_in(
                student.name, student.snflwr_user, password
            )
        except OpenWebUIError as problem:
            logger.error("a password can't be checked: %s", problem)
            raise Refused(
                503,
                "I can't check passwords right now. Please try again in a moment.",
            ) from problem
        if right is None:
            return False
        await self._database(
            self._store.change_account,
            student.snflwr_user,
            password_hash=await self._hash_of(right),
        )
        return True

    async def health(self, request: Request) -> Response:
        await self._database(self._store.check)
        return Response()

    # -- signing in ----------------------------------------------------------------------

    def _set_cookie(self, response: Response, token: str, seconds: int) -> None:
        response.set_cookie(
            self._cookie,
            token,
            max_age=seconds,
            path="/",
            secure=self._secure,
            httponly=True,
            samesite="strict",
        )

    async def _student(self, request: Request) -> Student:
        """The student who is signed in. Everything about chats begins with this."""
        token = request.cookies.get(self._cookie)
        if not token:
            raise _sign_in_first()
        student = await self._database(self._store.signed_in, token)
        if student is None:
            raise _sign_in_first()
        return student

    async def sign_in(self, request: Request) -> Response:
        form = await json_of(request)
        name, password = form.get("name"), form.get("password")
        if not isinstance(name, str) or not isinstance(password, str):
            raise not_understood()
        name, password = sign_in_name(whole_letters(name)), whole_letters(password)
        if max(len(name), len(password)) > passwords.LONGEST:
            raise _wrong_password()
        if not self._attempts.allow(name):
            raise Refused(
                429,
                "That was a lot of tries. Wait three minutes and try again, or ask a "
                "grown-up for a new password.",
            )
        found = await self._database(self._store.student_named, name)
        student, stored = found or (None, None)
        if student and stored is None:
            right = await self._is_right_in_open_webui(student, password)
        else:
            right = await self._with_passwords(passwords.is_right, password, stored)
        if student is None or not right:
            raise _wrong_password()
        self._attempts.forget(name)
        # Whoever was signed in on this device before is signed out.
        if before := request.cookies.get(self._cookie):
            await self._database(self._store.sign_out, before)
        token = await self._database(self._store.sign_in, student.id)
        if token is None:
            raise _closed()
        response = JSONResponse(_about(student))
        self._set_cookie(response, token, SIGN_IN_LASTS)
        return response

    async def sign_out(self, request: Request) -> Response:
        if token := request.cookies.get(self._cookie):
            await self._database(self._store.sign_out, token)
        response = Response(status_code=204)
        self._set_cookie(response, "", 0)
        return response

    async def me(self, request: Request) -> Response:
        return JSONResponse(_about(await self._student(request)))

    # -- chats ---------------------------------------------------------------------------

    async def chats(self, request: Request) -> Response:
        student = await self._student(request)
        chats = await self._database(self._store.chats, student.id)
        return JSONResponse([asdict(chat) for chat in chats])

    async def chat(self, request: Request) -> Response:
        student = await self._student(request)
        messages = await self._database(
            self._store.messages, student.id, request.path_params["id"]
        )
        if messages is None:
            raise NoSuchChat
        return JSONResponse([asdict(message) for message in messages])

    async def message(self, request: Request) -> Response:
        # Read before anything else: when the page is closed, the server drops what it has
        # not handed over yet, and the message would not be heard.
        new = await json_of(request)
        student = await self._student(request)
        chat_id, text = new.get("chat"), new.get("text")
        if not isinstance(text, str) or not isinstance(chat_id, (str, type(None))):
            raise not_understood()
        text = whole_letters(text).strip()
        if not text:
            raise Refused(400, "Write something first.")
        if chat_id is not None:
            chat_id = whole_letters(chat_id)
        return _AnswerResponse(await self._answers.ask(student, chat_id, text))

    async def settings(self, request: Request) -> Response:
        words = setting_in_words(await json_of(request))
        student = await self._student(request)
        if words is None:
            raise Refused(400, "That setting doesn't exist.")
        try:
            said = await self._tutor.set(
                Writer(student.snflwr_user, chat_id="settings"), words
            )
        except TutorError as problem:
            logger.error("a setting was not changed: %s", problem)
            return JSONResponse({"problem": NO_ANSWER}, 503)
        return JSONResponse({"text": said})


def _about(student: Student) -> dict[str, str]:
    return {"name": student.name, "layout": student.layout}


def setting_in_words(setting: dict[str, Any]) -> Optional[str]:
    """The words that snflwr-api takes for a command, or None for anything unknown.

    They can't hold anything that a student typed, because snflwr-api answers a command
    without checking it for harm. It keeps these settings and allows nothing looser than
    the parent's or the school's (core/student_settings.py).
    """
    match setting:
        case {"set": "show", **rest} if not rest:
            return "my settings"
        case {"set": "fresh", **rest} if not rest:
            return "start fresh"
        case {"set": "memory", "on": bool(on), **rest} if not rest:
            return f"my memory {'on' if on else 'off'}"
        case {
            "set": "limit" | "breaks" as what,
            "minutes": minutes,
            **rest,
        } if not rest:
            if minutes is None:
                return f"my {what} off"
            if type(minutes) is int and 1 <= minutes <= 1439:
                return f"my {what} {minutes}"
    return None
