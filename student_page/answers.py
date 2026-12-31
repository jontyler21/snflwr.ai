"""One message of a student, from the page to snflwr-api and back.

WHAT A STUDENT SENT IS ALWAYS HEARD. The work goes on in a task of its own, so closing
the page can't stop a message on its way to the checks. Only when snflwr-api has it does
the end of the page's request reach snflwr-api too, which then decides what of its work
is still needed (api/routes/ollama_proxy/presence.py).

The page gets one JSON object a line::

    {"chat":"5f…"}         which chat this is, first
    {"text":"Let's look"}  the next words
    {"failed":"…"}         in place of the rest, when there is no answer
    {"done":true}          the answer is complete, and the chat is free for more
    {"title":"Fractions"}  the name of a new chat, which can take a while
"""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from typing import AsyncIterator, Callable, Optional, ParamSpec, TypeVar

from student_page.store import Store, Student, Turn
from student_page.tutor import Tutor, TutorError, Writer

logger = logging.getLogger(__name__)

P = ParamSpec("P")
T = TypeVar("T")

# What a message handed to the connection needs at most to reach snflwr-api.
ON_ITS_WAY = 1.0
# How long a message waits for the one before it in the same chat. Enough for one that the
# student stopped, so that "Stop" and a new question work.
_NEXT_IN_LINE = ON_ITS_WAY + 4.0
# A page that takes nothing for so long is gone. The answer is saved all the same.
_PAGE_STANDS_STILL = 30.0
_LINES_THAT_WAIT = 64

# Said when snflwr-api can't be reached. Nobody has read the message then, so this ends
# with the sentence that snflwr-api adds in such cases (HELP_ANY_TIME in
# core/proxy_messages.py).
NO_ANSWER = (
    "I can't answer right now. Please send your question again in a moment. "
    "If something is worrying you or you don't feel safe, tell a grown-up you trust, "
    "or call or text 988 any time."
)


class NoSuchChat(Exception):
    pass


class StillAnswering(Exception):
    pass


class InOrder:
    """Runs work on the database one after the other, away from the event loop."""

    def __init__(self) -> None:
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="database")

    async def __call__(
        self, work: Callable[P, T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._thread, lambda: work(*args, **kwargs))

    def close(self) -> None:
        self._thread.shutdown()


class Page:
    """The page that waits for an answer, for as long as it is there."""

    def __init__(self) -> None:
        self.left = asyncio.Event()
        self._lines: asyncio.Queue[Optional[bytes]] = asyncio.Queue(_LINES_THAT_WAIT)

    async def tell(self, **line: object) -> None:
        await self._put(json.dumps(line, ensure_ascii=False).encode() + b"\n")

    async def end(self) -> None:
        await self._put(None)

    async def _put(self, line: Optional[bytes]) -> None:
        if self.left.is_set():
            return
        try:
            async with asyncio.timeout(_PAGE_STANDS_STILL):
                await self._lines.put(line)
        except TimeoutError:
            self.left.set()

    async def lines(self) -> AsyncIterator[bytes]:
        while (line := await self._lines.get()) is not None:
            yield line


class Answers:
    def __init__(self, store: Store, database: InOrder, tutor: Tutor) -> None:
        self._store = store
        self._database = database
        self._tutor = tutor
        # Chats in which the tutor is writing, each with what is set when it is free.
        self._busy: dict[str, asyncio.Event] = {}
        self._running: set[asyncio.Task] = set()

    async def ask(self, student: Student, chat_id: Optional[str], text: str) -> Page:
        """Take a message, and give the page on which the answer appears.

        Raises NoSuchChat or StillAnswering when the message can't be taken.
        """
        taken: asyncio.Future[Page] = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(self._take(student, chat_id, text, taken))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        return await asyncio.shield(taken)

    async def finish(self) -> None:
        """Wait until each message that was sent is checked, answered and saved."""
        while self._running:
            await asyncio.wait(set(self._running))

    async def _take(
        self,
        student: Student,
        chat_id: Optional[str],
        text: str,
        taken: "asyncio.Future[Page]",
    ) -> None:
        page = Page()
        free = asyncio.Event()
        turn: Optional[Turn] = None
        try:
            if chat_id is not None:
                await self._claim(chat_id, free)
            try:
                turn = await self._database(
                    self._store.add_question, student.id, chat_id, text
                )
                if turn is None:
                    raise NoSuchChat
                self._busy[turn.chat_id] = free
                taken.set_result(page)
                await self._answer(student, turn, page)
            finally:
                self._free(turn.chat_id if turn else chat_id, free)
            # The chat is free before the page hears that the answer is complete.
            await page.tell(done=True)
            if turn.is_new:
                await self._name(student, turn, page)
        except Exception as problem:
            if not taken.done():
                taken.set_exception(problem)
                return
            logger.exception("the work on an answer broke off")
        finally:
            await page.end()

    async def _claim(self, chat_id: str, free: asyncio.Event) -> None:
        try:
            async with asyncio.timeout(_NEXT_IN_LINE):
                while (before := self._busy.get(chat_id)) is not None:
                    await before.wait()
        except TimeoutError:
            raise StillAnswering from None
        self._busy[chat_id] = free

    def _free(self, chat_id: Optional[str], free: asyncio.Event) -> None:
        if chat_id is not None and self._busy.get(chat_id) is free:
            del self._busy[chat_id]
        free.set()

    async def _answer(self, student: Student, turn: Turn, page: Page) -> None:
        await page.tell(chat=turn.chat_id)
        writer = _writer(student, turn)
        words: list[str] = []
        handed_over = asyncio.Event()
        arriving = asyncio.create_task(
            self._pass_on(writer, turn, handed_over, words, page)
        )
        leaving = asyncio.create_task(_left(page, handed_over))
        await asyncio.wait({arriving, leaving}, return_when=asyncio.FIRST_COMPLETED)
        leaving.cancel()
        stopped = arriving.cancel()
        await asyncio.wait({arriving, leaving})

        problem = None if arriving.cancelled() else arriving.exception()
        whole = not stopped and problem is None and bool(words)
        if not stopped and not whole:
            if problem is None or isinstance(problem, TutorError):
                logger.error("no answer: %s", problem or "snflwr-api sent nothing")
            else:
                logger.error("no answer", exc_info=problem)
            await page.tell(failed=NO_ANSWER)
        if words:
            await self._database(
                self._store.add_answer, turn.chat_id, "".join(words), whole
            )

    async def _pass_on(
        self,
        writer: Writer,
        turn: Turn,
        handed_over: asyncio.Event,
        words: list[str],
        page: Page,
    ) -> None:
        async with aclosing(
            self._tutor.ask(writer, turn.messages, handed_over)
        ) as answer:
            async for some in answer:
                words.append(some)
                await page.tell(text=some)

    async def _name(self, student: Student, turn: Turn, page: Page) -> None:
        try:
            title = await self._tutor.name_for(
                _writer(student, turn), turn.messages[-1].text
            )
        except TutorError as problem:
            logger.warning('a chat keeps the name "New chat": %s', problem)
            return
        await page.tell(title=title)
        await self._database(self._store.name_chat, turn.chat_id, title)


def _writer(student: Student, turn: Turn) -> Writer:
    return Writer(student.snflwr_user, turn.chat_id)


async def _left(page: Page, handed_over: asyncio.Event) -> None:
    """Ends when the page is closed or the student pressed Stop, but not before
    snflwr-api has the message. If it never gets out, the answer ends by itself."""
    await page.left.wait()
    await handed_over.wait()
    await asyncio.sleep(ON_ITS_WAY)
