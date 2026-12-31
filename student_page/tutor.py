"""Asks snflwr-api, the only place that this program gets answers from.

It uses the interface that snflwr-api offers its chat page already: ``/api/chat`` in
Ollama's form, with headers that say which student writes and in which chat. The checks
for harm, the consent, the limits, the reports and the parent's copy all happen there.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncGenerator, AsyncIterator, Optional, Sequence

import httpx

from student_page.store import Message

# snflwr-api replaces this name by the tutor of the installation (it lets a student use
# no other model).
_MODEL = "snflwr.ai"
# How snflwr-api recognizes that a chat needs a name
# (api/routes/ollama_proxy/chat_title.py).
NAME_THIS_CHAT = "[snflwr.ai] Name this chat:"
_LETTERS_FOR_A_NAME = 300
_LONGEST_LINE = 1024 * 1024


class TutorError(Exception):
    """There is no answer. The message says why, and never what a student wrote."""


@dataclass(frozen=True)
class Writer:
    """Who writes, and where."""

    snflwr_user: str
    chat_id: str


class Tutor:
    def __init__(self, api_url: str, api_key: str) -> None:
        self._http = httpx.AsyncClient(
            base_url=api_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept-Encoding": "identity",
            },
            # snflwr-api gives up on its models before these 360 seconds.
            timeout=httpx.Timeout(360.0, connect=5.0, write=30.0),
            # A new connection for each message. One that was used before can be closed by
            # the other end just when a message goes out, and the message would be lost.
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=0),
            # The key goes to snflwr-api and nowhere else.
            follow_redirects=False,
            trust_env=False,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def ask(
        self, writer: Writer, messages: Sequence[Message], handed_over: asyncio.Event
    ) -> AsyncGenerator[str, None]:
        """Send the chat, whose last message is new, and give the answer as it arrives.

        ``handed_over`` is set when the whole message was given to the connection. From
        then on snflwr-api checks it, also when the student leaves.
        """
        said = [
            {"role": message.role, "content": message.text}
            for message in messages
            if message.text
        ]
        async with self._sent(writer, True, said, handed_over) as response:
            async for line in _lines(response):
                if words := _words_in(line):
                    yield words

    async def set(self, writer: Writer, words: str) -> str:
        """One of the student's own settings, in the words that snflwr-api knows for it."""
        return await self._whole_answer(writer, words)

    async def name_for(self, writer: Writer, message: str) -> str:
        """A name for a chat that begins with this message, without anything personal."""
        answer = await self._whole_answer(
            writer, NAME_THIS_CHAT + message[:_LETTERS_FOR_A_NAME]
        )
        try:
            title = json.loads(answer)["title"]
        except (ValueError, TypeError, KeyError) as problem:
            raise _unknown_form() from problem
        if not isinstance(title, str) or not title:
            raise _unknown_form()
        return whole_letters(title)

    async def _whole_answer(self, writer: Writer, words: str) -> str:
        said = [{"role": "user", "content": words}]
        async with self._sent(writer, False, said, None) as response:
            return _words_in(await response.aread())

    @asynccontextmanager
    async def _sent(
        self,
        writer: Writer,
        stream: bool,
        messages: list[dict],
        handed_over: Optional[asyncio.Event],
    ) -> AsyncIterator[httpx.Response]:
        body = json.dumps(
            {"model": _MODEL, "stream": stream, "messages": messages}
        ).encode()

        async def once() -> AsyncIterator[bytes]:
            yield body
            # httpx asks for more only when it has written this part.
            if handed_over is not None:
                handed_over.set()

        try:
            async with self._http.stream(
                "POST",
                "/api/chat",
                content=once(),
                headers={
                    "Content-Type": "application/json",
                    "Content-Length": str(len(body)),
                    # The names that snflwr-api reads, whichever chat page asks.
                    "X-OpenWebUI-User-Id": writer.snflwr_user,
                    "X-OpenWebUI-User-Role": "user",
                    "X-OpenWebUI-Chat-Id": writer.chat_id,
                },
            ) as response:
                if not response.is_success:
                    raise TutorError(
                        f"snflwr-api answered with status {response.status_code}"
                    )
                yield response
        except httpx.HTTPError as problem:
            raise TutorError(
                f"snflwr-api was not reached or broke off: {type(problem).__name__}"
            ) from problem


async def _lines(response: httpx.Response) -> AsyncIterator[bytes]:
    # Not aiter_lines(): it also splits at line ends that JSON allows inside a text.
    unread = b""
    async for part in response.aiter_bytes():
        *lines, unread = (unread + part).split(b"\n")
        for line in lines:
            yield line
        if len(unread) > _LONGEST_LINE:
            raise _unknown_form()
    yield unread


def _words_in(line: bytes) -> str:
    if not line.strip():
        return ""
    try:
        said = json.loads(line)
        if said.get("error") is not None:
            raise TutorError("snflwr-api answered with an error")
        words = said["message"].get("content", "")
    except (ValueError, KeyError, TypeError, AttributeError) as problem:
        raise _unknown_form() from problem
    if not isinstance(words, str):
        raise _unknown_form()
    return whole_letters(words)


def whole_letters(text: str) -> str:
    """The text without halves of a letter, which JSON allows but no file can keep."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _unknown_form() -> TutorError:
    return TutorError("snflwr-api answered in an unknown form")
