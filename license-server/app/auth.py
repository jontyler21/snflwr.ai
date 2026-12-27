import asyncio
import hashlib
import hmac
import logging
import secrets
import smtplib
import time

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field

from app import db, email, limits, store, tokens
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter()

# Reuse the signing key for session tokens (signed, stateless, expiring).
_priv = None
_pub = None

_HOUR = 3600
# A code has a million values. With these limits somebody who guesses without a pause for a
# whole day has a chance of about 1 in 4,000 for one address.
_CODES_PER_EMAIL = 5
_TRIES_PER_EMAIL = 10
_CODES_PER_NETWORK = 20
_TRIES_PER_NETWORK = 40


def _keys():
    global _priv, _pub
    if _priv is None:
        _priv = tokens.load_private_key(settings.SIGNING_KEY_PATH)
        _pub = _priv.public_key()
    return _priv, _pub


def _gen_code() -> str:
    return f"{secrets.randbelow(1000000):06d}"


def _digest(purpose: str, value: str) -> str:
    """A keyed hash. A plain one of six digits is undone by trying them all."""
    priv, _ = _keys()
    key = hashlib.sha256(b"snflwr sign-in\0" + priv.private_bytes_raw()).digest()
    return hmac.new(key, f"{purpose}\0{value}".encode(), hashlib.sha256).hexdigest()


def hash_code(address: str, code: str) -> str:
    return _digest("code", f"{address.strip().lower()}\0{code}")


def new_session_token(account_id: str) -> str:
    priv, _ = _keys()
    return tokens.encode_token(
        {"acct": account_id, "exp": int(time.time()) + settings.SESSION_TTL_SECONDS}, priv)


def read_session_token(token: str):
    _, pub = _keys()
    try:
        payload = tokens.verify_token(token, pub)
    except tokens.TokenError:
        return None
    if payload.get("exp", 0) < int(time.time()):
        return None
    return payload.get("acct")


_engine = db.make_engine(settings.DATABASE_URL)
_Session = db.make_session_factory(_engine)


class StartReq(BaseModel):
    email: EmailStr


class VerifyReq(BaseModel):
    email: EmailStr
    code: str = Field(max_length=32)


async def _count(what: str, request: Request, address: str, per_email: int, per_network: int):
    """Count this attempt, and refuse it when there were too many.

    The answer is the same for an address that has an account and for one that has none.
    """
    network = limits.network_of(request.client.host if request.client else "")
    async with _Session() as s:
        await limits.forget_old(s)
        by_network = await limits.seconds_to_wait(
            s, _digest(f"{what} network", network), per_network, _HOUR)
        # Whoever is over the first limit can't use up what is left for an address.
        wait = by_network or await limits.seconds_to_wait(
            s, _digest(f"{what} email", address.strip().lower()), per_email, _HOUR)
        await s.commit()
    if wait:
        raise HTTPException(
            status_code=429, detail="too many tries, wait a while",
            headers={"Retry-After": str(wait)})


@router.post("/auth/start")
async def auth_start(req: StartReq, request: Request):
    address = str(req.email)
    await _count("start", request, address, _CODES_PER_EMAIL, _CODES_PER_NETWORK)
    code = _gen_code()
    async with _Session() as s:
        await store.set_auth_code(
            s, address, hash_code(address, code),
            int(time.time()) + settings.CODE_TTL_SECONDS)
        await s.commit()
    try:
        # In a thread: a slow mail server must not stop everybody else's requests.
        await asyncio.to_thread(email.send_code, address, code)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("a sign-in code could not be sent: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="the code could not be sent") from exc
    return {"ok": True}


@router.post("/auth/verify")
async def auth_verify(req: VerifyReq, request: Request):
    address = str(req.email)
    await _count("verify", request, address, _TRIES_PER_EMAIL, _TRIES_PER_NETWORK)
    async with _Session() as s:
        right = await store.use_auth_code(
            s, address, hash_code(address, req.code.strip()), int(time.time()))
        await s.commit()
    if not right:
        raise HTTPException(status_code=401, detail="invalid or expired code")
    return {"session": new_session_token(store.account_id_for_email(address))}


def get_session_account(authorization: str = Header(default="")) -> str:
    token = authorization.removeprefix("Bearer ").strip()
    acct = read_session_token(token)
    if not acct:
        raise HTTPException(status_code=401, detail="invalid session")
    return acct
