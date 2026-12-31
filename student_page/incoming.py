"""Reading a request, and refusing one."""

import json
from typing import Any

from starlette.exceptions import HTTPException
from starlette.requests import Request

# Far more than a student types. snflwr-api says when a message is too long for it.
_LARGEST_REQUEST = 256 * 1024


class Refused(Exception):
    """Something that can't be done. The words are shown to whoever asked."""

    def __init__(self, status: int, words: str) -> None:
        super().__init__(words)
        self.status = status
        self.words = words


def not_understood() -> Refused:
    return Refused(400, "That didn't work. Load the page again and try once more.")


async def json_of(request: Request, at_most: int = _LARGEST_REQUEST) -> dict[str, Any]:
    if request.headers.get("content-type", "").partition(";")[0] != "application/json":
        raise HTTPException(415)
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > at_most:
            raise HTTPException(413)
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict):
        raise not_understood()
    return value
