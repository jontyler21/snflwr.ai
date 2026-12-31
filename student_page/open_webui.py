"""Asks Open WebUI once whether a password is right.

A child who comes from Open WebUI keeps their password. Open WebUI gives nobody the hash of
it, but it still runs while an install changes over. So the first time that such a child
signs in here, Open WebUI is asked, and from then on the page has a hash of its own.
"""

import logging
from typing import Optional

import httpx

from student_page.passwords import as_handed_out

logger = logging.getLogger(__name__)

# The addresses of the logins that snflwr.ai makes (core/child_login.py).
_CHILDS_ADDRESS = "@snflwr.local"
_WRONG_PASSWORD = 400


class OpenWebUIError(Exception):
    """Nobody can say whether the password is right."""


class OpenWebUI:
    def __init__(self, url: Optional[str]) -> None:
        self.is_there = url is not None
        self._http = httpx.AsyncClient(
            base_url=url or "",
            timeout=httpx.Timeout(20.0, connect=5.0),
            # A child's password goes to Open WebUI and nowhere else.
            follow_redirects=False,
            trust_env=False,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def password_in(
        self, name: str, snflwr_user: str, typed: str
    ) -> Optional[str]:
        """The password that this student has in Open WebUI, if it is what they typed.

        It can be spelled a little differently, as in ``passwords.is_right``.
        """
        if not self.is_there:
            raise OpenWebUIError("STUDENT_PAGE_OPEN_WEBUI_URL is not set")
        email = name if "@" in name else name + _CHILDS_ADDRESS
        # The likely one first, because Open WebUI counts the tries.
        for password in dict.fromkeys((as_handed_out(typed), typed)):
            answer = await self._ask("signin", {"email": email, "password": password})
            if answer.status_code == _WRONG_PASSWORD:
                continue
            try:
                answer.raise_for_status()
                who, token = answer.json()["id"], answer.json()["token"]
            except (httpx.HTTPStatusError, ValueError, KeyError, TypeError) as problem:
                raise OpenWebUIError(
                    f"Open WebUI answered with status {answer.status_code}"
                ) from problem
            await self._sign_out(token)
            # The name can have gone to another child there.
            return password if who == snflwr_user else None
        return None

    async def _sign_out(self, token: str) -> None:
        """Nobody uses this sign-in."""
        try:
            await self._ask("signout", None, {"Authorization": f"Bearer {token}"})
        except OpenWebUIError as problem:
            logger.warning("a sign-in stays open in Open WebUI: %s", problem)

    async def _ask(
        self, what: str, body: Optional[dict], headers: Optional[dict] = None
    ) -> httpx.Response:
        self._http.cookies.clear()
        try:
            return await self._http.post(
                f"/api/v1/auths/{what}", json=body, headers=headers
            )
        except httpx.HTTPError as problem:
            raise OpenWebUIError(
                f"Open WebUI was not reached: {type(problem).__name__}"
            ) from problem
