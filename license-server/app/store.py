import hashlib
import hmac

from sqlalchemy import delete, select, update

from app import models

# A typing mistake doesn't cost the family a new email.
TRIES_PER_CODE = 5


def account_id_for_email(email: str) -> str:
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    return "acct_" + digest[:24]


async def get_account_by_email(s, email: str):
    return (await s.execute(
        select(models.Account).where(models.Account.email == email.strip().lower())
    )).scalar_one_or_none()


async def get_subscription(s, account_id: str):
    return (await s.execute(
        select(models.Subscription).where(models.Subscription.account_id == account_id)
    )).scalar_one_or_none()


async def upsert_subscription(s, *, email, ls_subscription_id, plan, status,
                              current_period_end, now, event_ts=None):
    """Apply a subscription state change.

    event_ts (the provider event's own monotonic timestamp) guards against
    stale/out-of-order webhook deliveries: if it is OLDER than the last event
    already applied to this subscription, the event is ignored (the account row
    is still ensured to exist). A re-delivered event with the same ts re-applies
    the same state (idempotent). event_ts=None disables the guard (always apply)
    for non-webhook callers.
    """
    email = email.strip().lower()
    account = await get_account_by_email(s, email)
    if account is None:
        account = models.Account(
            account_id=account_id_for_email(email), email=email, created_at=now)
        s.add(account)
    sub = await get_subscription(s, account.account_id)
    if (
        sub is not None
        and event_ts is not None
        and sub.last_event_ts
        and event_ts < sub.last_event_ts
    ):
        # Stale / out-of-order delivery — a newer event already won. Ignore.
        return account
    if sub is None:
        sub = models.Subscription(account_id=account.account_id)
        s.add(sub)
    sub.ls_subscription_id = ls_subscription_id
    sub.plan = plan
    sub.status = status
    sub.current_period_end = current_period_end
    sub.updated_at = now
    if event_ts is not None:
        sub.last_event_ts = event_ts
    return account


async def set_auth_code(s, email: str, code_hash: str, expires_at: int) -> None:
    """Remember the newest code for this address. An older one stops working."""
    email = email.strip().lower()
    await s.execute(delete(models.SignInCode).where(models.SignInCode.email == email))
    s.add(models.SignInCode(email=email, code_hash=code_hash, expires_at=expires_at, tries=0))


async def use_auth_code(s, email: str, code_hash: str, now: int) -> bool:
    """Is this the code for the address? A right one works once, a wrong one counts.

    The try is counted before the comparison and in one statement, so that many guesses at
    the same moment don't share one try.
    """
    email = email.strip().lower()
    code = models.SignInCode
    expected = (await s.execute(
        update(code)
        .where(code.email == email, code.expires_at >= now, code.tries < TRIES_PER_CODE)
        .values(tries=code.tries + 1)
        .returning(code.code_hash)
    )).scalar_one_or_none()
    if expected is None or not hmac.compare_digest(expected, code_hash):
        return False
    # Only one of two requests with the right code finds it still there.
    used = await s.execute(
        delete(code).where(code.email == email, code.code_hash == code_hash))
    return used.rowcount == 1
