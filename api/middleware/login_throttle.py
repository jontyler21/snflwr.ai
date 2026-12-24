"""Sign-in throttling that a whole school behind one address can live with.

A school, library or housing block usually reaches us from a single public address,
so counting every sign-in per address locks out a class that starts together. Two
separate limits keep password guessing expensive instead:

* per account: every attempt counts, wherever it comes from. This stops guessing
  against one person. (AuthenticationManager also locks an existing account for 30
  minutes after five consecutive failures.)
* per source: only failed attempts count. This stops one source trying a few common
  passwords against many accounts, and costs nothing to people who sign in normally.
"""

from __future__ import annotations

import hashlib
import ipaddress
from typing import Iterator

from fastapi import Depends, HTTPException, Request

from utils.logger import get_logger
from utils.rate_limiter import rate_limiter

logger = get_logger(__name__)

ACCOUNT_ATTEMPTS = 5
ACCOUNT_WINDOW_SECONDS = 60

# The old rule let one source guess 5 times a minute, or 75 in 15 minutes. This is
# close to that, but leaves room for a school's worth of honest typing mistakes.
SOURCE_FAILURES = 100
SOURCE_WINDOW_SECONDS = 15 * 60


def _source_key(request: Request) -> str:
    """The visitor's address; for IPv6 their /64, which one subscriber controls."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return f"source:{host}"
    if address.version == 6:
        return f"source:{ipaddress.ip_network((address, 64), strict=False)}"
    return f"source:{address}"


async def _account_key(request: Request) -> str:
    """The account being signed in to, hashed so no email reaches Redis or the logs.

    FastAPI has already read and cached the body. It rejects a malformed one with a
    422 before the handler runs, so here it only has to be survivable.
    """
    try:
        body = await request.json()
    except ValueError:
        body = None
    email = body.get("email") if isinstance(body, dict) else None
    normalized = str(email or "").strip().lower()
    return f"account:{hashlib.sha256(normalized.encode()).hexdigest()}"


def _refuse(info: dict, message: str) -> HTTPException:
    retry_after = info.get("retry_after") or ACCOUNT_WINDOW_SECONDS
    return HTTPException(
        status_code=429,
        detail=f"{message} Try again in {retry_after} seconds.",
        headers={"Retry-After": str(retry_after)},
    )


def login_rate_limit(
    request: Request, account_key: str = Depends(_account_key)
) -> Iterator[dict]:
    """Dependency for login routes. Counts a 401 from the route as a failed sign-in."""
    source_key = _source_key(request)

    allowed, info = rate_limiter.check_rate_limit(
        identifier=source_key,
        max_requests=SOURCE_FAILURES,
        window_seconds=SOURCE_WINDOW_SECONDS,
        limit_type="login",
        consume=False,
    )
    if not allowed:
        logger.warning("Login refused: too many failures from %s", source_key)
        raise _refuse(info, "Too many failed sign-ins from this network.")

    allowed, info = rate_limiter.check_rate_limit(
        identifier=account_key,
        max_requests=ACCOUNT_ATTEMPTS,
        window_seconds=ACCOUNT_WINDOW_SECONDS,
        limit_type="login",
    )
    if not allowed:
        logger.warning("Login refused: too many attempts on one account")
        raise _refuse(info, "Too many sign-in attempts for this account.")

    try:
        yield info
    except HTTPException as exc:
        if exc.status_code == 401:
            rate_limiter.check_rate_limit(
                identifier=source_key,
                max_requests=SOURCE_FAILURES,
                window_seconds=SOURCE_WINDOW_SECONDS,
                limit_type="login",
            )
        raise
