"""How often somebody may ask for a sign-in code or try one.

The counts are in the database, so that they hold for every copy of the server and across
restarts. A key says nothing about whom it belongs to: this service keeps a billing email
and a subscription status, and no list of who tried to sign in from where.
"""

import ipaddress
import time

from sqlalchemy import delete, text

from app import models

# One statement, so that two requests at the same moment both count. SQLite and
# PostgreSQL understand it alike.
_COUNT = text(
    """
    INSERT INTO attempts (key, count, ends_at) VALUES (:key, 1, :ends_at)
    ON CONFLICT (key) DO UPDATE SET
        count = CASE WHEN attempts.ends_at <= :now THEN 1 ELSE attempts.count + 1 END,
        ends_at = CASE WHEN attempts.ends_at <= :now
                       THEN :ends_at ELSE attempts.ends_at END
    RETURNING count, ends_at
    """
)


def network_of(address: str) -> str:
    """The address, or for IPv6 the network that one household gets as a whole."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address or "unknown"
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


async def seconds_to_wait(s, key: str, most: int, window: int) -> int:
    """Count one attempt. 0 when it is within the limit, otherwise when to come back."""
    now = int(time.time())
    count, ends_at = (
        await s.execute(_COUNT, {"key": key, "now": now, "ends_at": now + window})
    ).one()
    return 0 if count <= most else max(1, ends_at - now)


async def forget_old(s) -> None:
    """Remove what no longer counts, and codes that have run out."""
    now = int(time.time())
    await s.execute(delete(models.Attempts).where(models.Attempts.ends_at <= now))
    await s.execute(delete(models.SignInCode).where(models.SignInCode.expires_at < now))
