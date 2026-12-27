"""How snflwr.ai signs in to the chat page (Open WebUI) without anybody's password.

Deleting children's chats, closing a login until a parent consents and making logins
need an account of the chat page, and mostly nobody is signed in there at that moment.
Open WebUI has an official way to do this, its "OAuth token exchange": a program that
the operator trusts vouches for an account, and Open WebUI answers with a sign-in for it.
Here snflwr.ai is that program:

1. ``sign_in`` sends Open WebUI a GRANT: the account, signed, valid for two minutes.
2. Open WebUI asks snflwr.ai's API who the grant is for (api/routes/chat_page_access.py).
3. It signs that account in and answers with a token.

Open WebUI finds the account by its email address the first time, and then remembers the
id that snflwr.ai gave with it. The settings are OPENID_PROVIDER_URL and the lines next
to it in the compose files. ENABLE_OAUTH=false there hides Open WebUI's button for it, so
no person can sign in this way.

The API has to answer Open WebUI while ``sign_in`` waits, so ``sign_in`` must not run on
the API's event loop. It refuses to.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

import requests  # type: ignore[import-untyped]

from config import system_config
from core.authentication import NOT_A_CHILDS_ACCOUNT
from core.email_crypto import get_email_crypto
from utils.logger import get_logger

logger = get_logger(__name__)

_TIMEOUT_SECONDS = 30
# The sign-in page waits for this answer.
_ASK_SECONDS = 5
_GRANT_SECONDS = 120
# A sign-in is replaced this long before it ends, so none ends during a request.
_SPARE_SECONDS = 60
_EXCHANGE = "/api/v1/auths/oauth/oidc/token/exchange"


class ChatPageError(Exception):
    """The chat page did not do what was asked. The text is shown to administrators."""


class ChatPageUnavailable(ChatPageError):
    """The chat page cannot be reached or will not let us in, for any account."""


class SignIn(NamedTuple):
    token: str
    user_id: str
    email: str
    role: str
    ends_at: float

    def is_usable(self) -> bool:
        return time.time() < self.ends_at - _SPARE_SECONDS


# -- grants --------------------------------------------------------------------


def _signature(body: str) -> str:
    # Everything that deletes chats has one of these keys: the API and the containers of
    # the scheduled jobs. The label keeps a grant apart from all else they sign.
    secret = system_config.WEBUI_SECRET_KEY or system_config.JWT_SECRET_KEY
    if not secret:
        raise ChatPageUnavailable("WEBUI_SECRET_KEY is not set.")
    key = hmac.new(secret.encode(), b"snflwr.ai chat page grant", hashlib.sha256)
    return hmac.new(key.digest(), body.encode(), hashlib.sha256).hexdigest()


def make_grant(subject: str, email: str) -> str:
    claims = {"sub": subject, "email": email, "exp": int(time.time()) + _GRANT_SECONDS}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"{body}.{_signature(body)}"


def read_grant(grant: str) -> Optional[Dict[str, str]]:
    """Whom a grant is for, or None when it isn't ours or has run out."""
    body, _, signature = grant.partition(".")
    # As bytes, because compare_digest raises for text that isn't ASCII.
    if not hmac.compare_digest(signature.encode(), _signature(body).encode()):
        return None
    claims = json.loads(base64.urlsafe_b64decode(body))
    if claims["exp"] < time.time():
        return None
    return {"sub": claims["sub"], "email": claims["email"]}


# -- signing in ----------------------------------------------------------------


def sign_in(
    subject: str, email: str, http: Optional[requests.Session] = None
) -> Optional[SignIn]:
    """Sign in to the account that has this address, or None if there is none.

    Never call it for a child before an administrator was signed in: Open WebUI makes an
    account that is the only one its administrator.
    """
    _refuse_on_the_event_loop()
    try:
        response = (http or requests).post(
            system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/") + _EXCHANGE,
            json={"token": make_grant(subject, email)},
            timeout=_TIMEOUT_SECONDS,
        )
        answer = response.json()
    except requests.RequestException as exc:
        logger.warning("The chat page did not answer: %s", type(exc).__name__)
        raise ChatPageUnavailable("The chat page did not answer.") from exc
    except ValueError as exc:
        raise ChatPageUnavailable(
            f"The chat page answered with an error ({response.status_code})."
        ) from exc
    if response.status_code == 200:
        return SignIn(
            token=answer["token"],
            user_id=answer["id"],
            email=answer["email"],
            role=answer["role"],
            ends_at=answer.get("expires_at") or time.time() + 600,
        )
    detail = str(answer.get("detail") if isinstance(answer, dict) else answer)
    if response.status_code == 403 and "User not found" in detail:
        return None
    raise ChatPageUnavailable(
        f"The chat page does not let snflwr.ai in ({response.status_code}: {detail}). "
        "Check that its settings are those of this version's compose file, above all "
        "OPENID_PROVIDER_URL, and that it can reach snflwr.ai there."
    )


def sign_out(who: SignIn, http: Optional[requests.Session] = None) -> None:
    """End a sign-in that is no longer needed. It would end by itself."""
    try:
        (http or requests).post(
            system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/") + "/api/v1/auths/signout",
            headers={"Authorization": f"Bearer {who.token}"},
            timeout=_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.debug("A sign-in at the chat page was not ended: %s", type(exc).__name__)


def owner_exists() -> Optional[bool]:
    """Whether the chat page has its first account, which owns it. None: no answer.

    Until somebody makes that account, whoever opens the chat page can.
    """
    try:
        response = requests.get(
            system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/") + "/api/config",
            timeout=_ASK_SECONDS,
        )
        response.raise_for_status()
        return not response.json().get("onboarding")
    except (requests.RequestException, ValueError, AttributeError) as exc:
        logger.info("The chat page did not say if it has an owner: %s", exc)
        return None


def create_owner(email: str, password: str) -> None:
    """Make the first account of the chat page, which becomes its administrator.

    Raises ``ChatPageError`` with the chat page's own reason when it refuses.
    """
    try:
        response = requests.post(
            system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/") + "/api/v1/auths/signup",
            json={"name": email.split("@")[0], "email": email, "password": password},
            timeout=_TIMEOUT_SECONDS,
        )
        answer = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("The chat page did not answer: %s", type(exc).__name__)
        raise ChatPageUnavailable("The chat page did not answer.") from exc
    if not isinstance(answer, dict) or response.status_code >= 500:
        raise ChatPageUnavailable(
            f"The chat page answered with an error ({response.status_code})."
        )
    if response.status_code != 200:
        raise ChatPageError(str(answer.get("detail") or "The chat page refused."))
    if answer.get("role") != "admin":
        raise ChatPageError("Somebody else made the first account on the chat page.")


def _addresses(account: Any) -> List[str]:
    """What this adult may sign in to the chat page with, the likely one first.

    Alerts can go to another address, which they chose on the dashboard. The user name is
    the one that the chat page last had for them.
    """
    username = account["username"] or ""
    sealed = account["encrypted_email"]
    alerts_go_to = get_email_crypto().decrypt_email(sealed) if sealed else ""
    found = [username] if "@" in username else []
    if alerts_go_to and alerts_go_to.lower() != username.lower():
        found.append(alerts_go_to)
    return found


def addresses_of(db: Any, account_id: str) -> List[str]:
    """What this adult may sign in to the chat page with, the likely one first."""
    rows = db.execute_query(
        "SELECT username, encrypted_email FROM accounts WHERE parent_id = ?",
        (account_id,),
    )
    return _addresses(rows[0]) if rows else []


def _administrators(db: Any) -> Iterator[Tuple[str, str]]:
    """Adults who run snflwr.ai, the last to sign in first."""
    rows = db.execute_query(
        "SELECT parent_id, username, encrypted_email FROM accounts "
        "WHERE role = 'admin' AND is_active = TRUE AND encrypted_email IS NOT NULL "
        f"AND {NOT_A_CHILDS_ACCOUNT.format(account='accounts.parent_id')} "
        "ORDER BY last_login DESC"
    )
    for row in rows:
        for email in _addresses(row):
            yield row["parent_id"], email


def sign_in_administrator(
    db: Any, http: Optional[requests.Session] = None
) -> Optional[SignIn]:
    """Sign in as an administrator of the chat page, or None if we know of none.

    That is an administrator of snflwr.ai who is one there too.
    """
    for account_id, email in _administrators(db):
        found = sign_in(account_id, email, http)
        if found and found.role == "admin":
            return found
        if found:
            sign_out(found, http)
    return None


def _refuse_on_the_event_loop() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(
        "sign_in waits for an answer from this same program. Call it in a thread, with "
        "asyncio.to_thread."
    )
