"""What snflwr-api may do with the accounts of students.

The dashboards for parents and schools make and delete children's logins, so snflwr-api
needs a way to do that here. A program shows that it is snflwr-api with INTERNAL_API_KEY.
An account goes by the id under which snflwr-api knows the student::

    PUT    /accounts/{id}         make one: name, password, layout
    GET    /accounts/{id}         its name, its layout, and whether it is open
    PATCH  /accounts/{id}         change any of name, password, layout, open
    DELETE /accounts/{id}         delete it with all its chats
    DELETE /accounts/{id}/chats   delete its chats only

NOTHING HERE GIVES ANYBODY A CHAT, or says that there is one. A student may have written
about someone who uses a dashboard. What adults can read is decided by snflwr-api, from
its own copy.

A closed account is one of a child who may not chat now, such as one whose parent still
has to agree. Closing signs the child out on every device.
"""

import hmac
import logging
from typing import Any, Awaitable, Callable, Optional

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from student_page import passwords
from student_page.answers import InOrder
from student_page.incoming import Refused, json_of
from student_page.store import Account, Layout, Store, StoreError, Taken, new_name
from student_page.tutor import whole_letters

logger = logging.getLogger(__name__)

PATH = "/accounts/"

_KINDS: dict[str, type] = {"name": str, "password": str, "layout": str, "open": bool}


class Accounts:
    def __init__(
        self,
        store: Store,
        database: InOrder,
        hash_of: Callable[[str], Awaitable[str]],
        api_key: str,
    ) -> None:
        self._store = store
        self._database = database
        self._hash_of = hash_of
        self._proof = f"Bearer {api_key}".encode()
        one = PATH + "{id}"
        self.routes = [
            Route(one, self._look, methods=["GET"]),
            Route(one, self._make, methods=["PUT"]),
            Route(one, self._change, methods=["PATCH"]),
            Route(one, self._delete, methods=["DELETE"]),
            Route(f"{one}/chats", self._delete_chats, methods=["DELETE"]),
        ]

    def _whose(self, request: Request) -> str:
        """The account that is meant, if the request is from snflwr-api."""
        shown = request.headers.get("authorization", "").encode("latin-1")
        if not hmac.compare_digest(shown, self._proof):
            raise Refused(401, "This is for snflwr-api only.")
        return request.path_params["id"]

    async def _look(self, request: Request) -> Response:
        user = self._whose(request)
        return _described(await self._database(self._store.account, user))

    async def _make(self, request: Request) -> Response:
        user = self._whose(request)
        wanted = await _wanted(request)
        if wanted.keys() != {"name", "password", "layout"}:
            raise Refused(400, "A new account needs a name, a password and a layout.")
        password_hash = await self._hash_of(wanted["password"])
        await self._stored(
            self._store.add_student,
            wanted["name"],
            user,
            wanted["layout"],
            password_hash,
        )
        logger.info("made the account %s", ascii(user))
        return _described(await self._database(self._store.account, user), 201)

    async def _change(self, request: Request) -> Response:
        user = self._whose(request)
        wanted = await _wanted(request)
        password = wanted.get("password")
        found = await self._stored(
            self._store.change_account,
            user,
            name=wanted.get("name"),
            layout=wanted.get("layout"),
            password_hash=await self._hash_of(password) if password else None,
            is_open=wanted.get("open"),
        )
        if found:
            logger.info("changed the account %s: %s", ascii(user), ", ".join(wanted))
        return _described(await self._database(self._store.account, user))

    async def _delete(self, request: Request) -> Response:
        user = self._whose(request)
        found = await self._database(self._store.remove_student, user)
        return _deleted(found, "the account", user)

    async def _delete_chats(self, request: Request) -> Response:
        user = self._whose(request)
        found = await self._database(self._store.delete_chats_of, user)
        return _deleted(found, "all chats of", user)

    async def _stored(self, work: Callable[..., Any], *args: Any, **more: Any) -> Any:
        try:
            return await self._database(work, *args, **more)
        except Taken as problem:
            raise Refused(409, str(problem)) from problem


def _described(account: Optional[Account], status: int = 200) -> Response:
    if account is None:
        raise _not_here()
    return JSONResponse(
        {"name": account.name, "layout": account.layout, "open": account.is_open},
        status,
    )


def _deleted(found: bool, what: str, user: str) -> Response:
    if not found:
        raise _not_here()
    logger.info("deleted %s %s", what, ascii(user))
    return Response(status_code=204)


def _not_here() -> Refused:
    return Refused(404, "There is no such account.")


async def _wanted(request: Request) -> dict[str, Any]:
    """What to set. Anything unknown is refused, so that no change is lost unnoticed."""
    wanted = await json_of(request)
    if not wanted:
        raise Refused(400, "Nothing to change.")
    for what, value in wanted.items():
        if type(value) is not _KINDS.get(what):
            raise Refused(400, f"This can't be set: {ascii(what)}")
        if isinstance(value, str):
            wanted[what] = whole_letters(value)
    try:
        if "name" in wanted:
            wanted["name"] = new_name(wanted["name"])
        if "password" in wanted:
            passwords.check_new(wanted["password"])
        if "layout" in wanted:
            wanted["layout"] = Layout(wanted["layout"])
    except (StoreError, ValueError) as problem:
        raise Refused(400, str(problem)) from problem
    return wanted
