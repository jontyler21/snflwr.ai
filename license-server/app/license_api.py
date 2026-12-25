import time
from fastapi import APIRouter, Depends, HTTPException
from app.config import settings
from app import store, db, tokens, auth

router = APIRouter()

_engine = db.make_engine(settings.DATABASE_URL)
_Session = db.make_session_factory(_engine)

_ENTITLED = {"active", "trialing", "past_due"}


def _is_entitled(sub, now: float) -> bool:
    """A canceled subscription stays paid until its period ends."""
    if sub is None:
        return False
    return sub.status in _ENTITLED or (
        sub.status == "canceled" and sub.current_period_end > now)


def issue_license_token(account_id, plan, status, now, *, trial: bool,
                        current_period_end: int = 0) -> str:
    priv, _ = auth._keys()
    life = 10 * 86400 if trial else 30 * 86400
    exp = int(now) + life
    # A token must never out-live the paid-through date. Trials have no
    # period_end. For healthy renewing subs, current_period_end always sits
    # past now+life so the clamp is a no-op; for canceled/expiring subs it
    # bounds access to period_end (+ client-side grace), per billing spec §6.
    if not trial and current_period_end:
        exp = min(exp, int(current_period_end))
    return tokens.encode_token({
        "sub": account_id, "plan": plan,
        "status": "trialing" if trial else status,
        "iat": int(now), "exp": exp,
        "grace_days": 14, "device_id": None,
    }, priv)


@router.post("/license/refresh")
async def refresh(account_id: str = Depends(auth.get_session_account)):
    async with _Session() as s:
        sub = await store.get_subscription(s, account_id)
    now = time.time()
    if not _is_entitled(sub, now):
        raise HTTPException(status_code=402, detail="no active subscription")
    trial = sub.status == "trialing"
    token = issue_license_token(account_id, sub.plan, sub.status, now,
                               trial=trial, current_period_end=sub.current_period_end)
    return {"token": token, "session": auth.new_session_token(account_id)}


@router.get("/license/status")
async def status(account_id: str = Depends(auth.get_session_account)):
    async with _Session() as s:
        sub = await store.get_subscription(s, account_id)
    if sub is None:
        return {"status": "none", "current_period_end": 0, "plan": None}
    return {"status": sub.status, "current_period_end": sub.current_period_end, "plan": sub.plan}
