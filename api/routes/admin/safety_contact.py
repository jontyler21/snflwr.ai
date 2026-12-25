"""Whether the adult outside the families can be reached (safety/contact_confirmation.py).

The operator types the code that this adult got by email. Nothing here says whether a
child ever reported anything.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import require_admin
from config import system_config
from core.authentication import AuthSession
from safety.contact_confirmation import contact_confirmation
from safety.safety_contact import safety_contact, tutor_may_open
from storage.db_adapters import DB_ERRORS
from utils import email_health

from ._common import _pkg, logger

router = APIRouter()


class ConfirmContactRequest(BaseModel):
    code: str = Field(min_length=1, max_length=40)


def _state() -> dict:
    return {
        # None when this adult would be told.
        "problem": safety_contact.problem(),
        "address": safety_contact.address(),
        "sent_at": contact_confirmation.sent_at(),
        "tutor_open": tutor_may_open(),
        # Why no email goes out at the moment, else None.
        "email_problem": email_health.problem() if system_config.SMTP_ENABLED else None,
    }


def _unavailable(e: Exception) -> HTTPException:
    logger.error(f"Database error with the safety contact: {e}")
    return HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.get("/safety-contact")
def get_safety_contact(session: AuthSession = Depends(require_admin)):
    """Who is named, and what still stands in the way of telling them."""
    try:
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.post("/safety-contact/confirm")
def confirm_safety_contact(
    request: ConfirmContactRequest, session: AuthSession = Depends(require_admin)
):
    """Take the code that was emailed to the adult."""
    try:
        if not contact_confirmation.confirm(request.code):
            raise HTTPException(
                status_code=400,
                detail="That is not the code we sent. Check it with the person you named.",
            )
        _pkg().audit_log("confirm", "safety_contact", "address", session)
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.post("/safety-contact/send-again")
def send_safety_contact_code_again(session: AuthSession = Depends(require_admin)):
    """Email the same code once more."""
    try:
        if safety_contact.problem() != "unconfirmed":
            raise HTTPException(
                status_code=409, detail="There is nobody who still has to confirm."
            )
        if not contact_confirmation.send_again():
            raise HTTPException(
                status_code=429, detail="We just sent it. Wait a minute and try again."
            )
        _pkg().audit_log("send", "safety_contact_code", "address", session)
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e
