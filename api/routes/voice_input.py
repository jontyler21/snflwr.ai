"""A parent decides whether a child may speak to the tutor (core/voice_input.py says why).

Under 13 it takes the same steps as the consent to the profile, "email plus" (16 CFR
312.5(b)(2)(viii)): an email with the notice and a link, a signature on the page behind the
link, and a second email that says how to take it back. From 13 on it is a switch.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request

from api.middleware.auth import audit_log, get_current_session
from api.routes.parental_consent import (
    CONSENT_METHOD,
    ConsentVerification,
    _account_email,
    _account_name,
    _account_of_link,
    _end_link,
    _keep_link,
    _require_email_set_up,
    _require_signature,
)
from config import system_config
from core import voice_input
from core.age_verification import (
    AgeVerificationManager,
    consent_token_hash,
    generate_consent_verification_token,
)
from core.authentication import AuthSession, auth_manager
from core.coppa_gate import AGE_OF_CONSENT, needs_consent
from core.email_service import email_service
from core.profile_manager import field_crypto
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

router = APIRouter()


def _child(profile_id: str, parent_id: str) -> Dict[str, Any]:
    """The child, when they are this parent's and may use the tutor at all."""
    rows = auth_manager.db.execute_query(
        "SELECT parent_id, age, name, encrypted_name, coppa_verified "
        "FROM child_profiles WHERE profile_id = ?",
        (profile_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Profile not found")
    row = rows[0]
    if row["parent_id"] != parent_id:
        logger.warning(
            "Access denied: %r asked about speaking for profile %r",
            sanitize_log_value(parent_id),
            sanitize_log_value(profile_id),
        )
        raise HTTPException(
            status_code=403,
            detail="Access denied: You can only do this for your own children",
        )
    return {
        "age": row["age"],
        "name": field_crypto.decrypt_name(row["encrypted_name"], row["name"])
        or "your child",
        "waits": needs_consent(row["age"], row["coppa_verified"]),
    }


def _refuse_while_waiting(child: Dict[str, Any]) -> None:
    if child["waits"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{child['name']}'s profile needs your consent first. You can allow "
                "speaking on the same page."
            ),
        )


def _database_down(error: Exception) -> HTTPException:
    logger.error("Database error about speaking to the tutor: %s", error)
    return HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.get("/notice")
def notice() -> Dict[str, List[str]]:
    """What a parent or a school agrees to. It is the same text as in the email."""
    return {"what_happens": voice_input.what_happens()}


@router.get("/children")
def who_may_speak(session: AuthSession = Depends(get_current_session)):
    """For which of this parent's children it is on, and whether it works already."""
    try:
        return {
            "allowed": voice_input.allowed_for(auth_manager.db, session.user_id),
            "program": voice_input.model_state(auth_manager.db),
        }
    except DB_ERRORS as error:
        raise _database_down(error) from error


@router.post("/children/{profile_id}/allow")
async def allow_speaking(
    profile_id: str, session: AuthSession = Depends(get_current_session)
):
    """Switch it on, or email the parent of a child under 13 for consent."""
    try:
        child = _child(profile_id, session.user_id)
        _refuse_while_waiting(child)
        if child["age"] >= AGE_OF_CONSENT:
            voice_input.allow(
                auth_manager.db,
                profile_id,
                by=session.user_id,
                method=voice_input.DASHBOARD,
            )
            audit_log("allow", voice_input.CONSENT_TYPE, profile_id, session)
            return {"status": "allowed"}

        address = _account_email(session.user_id)
        _require_email_set_up()
        token, _ = generate_consent_verification_token(session.user_id, profile_id)
        _keep_link(
            session.user_id,
            consent_token_hash(token, profile_id, voice_input.CONSENT_TYPE),
        )
        sent = await email_service.send_voice_consent_request(
            to_email=address,
            parent_name=_account_name(session.user_id),
            child_name=child["name"],
            consent_url=(
                f"{system_config.BASE_URL}/api/parental-consent/voice/verify"
                f"?token={token}&profile_id={profile_id}"
            ),
        )
        if not sent:
            raise HTTPException(
                status_code=503,
                detail="The email could not be sent. Please try again in a few minutes.",
            )
        audit_log("request", voice_input.CONSENT_TYPE, profile_id, session)
        return {"status": "email_sent"}
    except DB_ERRORS as error:
        raise _database_down(error) from error


@router.post("/children/{profile_id}/stop")
def stop_speaking(profile_id: str, session: AuthSession = Depends(get_current_session)):
    """Take it back. The next recording is refused already."""
    try:
        _child(profile_id, session.user_id)
        if voice_input.stop(auth_manager.db, profile_id):
            audit_log("withdraw", voice_input.CONSENT_TYPE, profile_id, session)
        return {"status": "off"}
    except DB_ERRORS as error:
        raise _database_down(error) from error


@router.get("/verify")
def consent_page():
    """The page that the email links to."""
    from api.routes.dashboard import render_action_page

    return render_action_page("voice-consent", "Speaking to the tutor")


@router.post("/verify")
async def verify_consent(
    verification: ConsentVerification, profile_id: str, request: Request
):
    """The parent signed the page. Whoever has the link is the one it was sent to."""
    try:
        link = consent_token_hash(
            verification.token, profile_id, voice_input.CONSENT_TYPE
        )
        parent_id = _account_of_link(link)
        _require_signature(verification)
        child = _child(profile_id, parent_id)
        _refuse_while_waiting(child)
        _require_email_set_up()

        # First, as for the profile: without this email the consent doesn't count, and the
        # link can be used again.
        signature = verification.electronic_signature.strip()
        confirmed = await email_service.send_voice_consent_confirmation(
            to_email=_account_email(parent_id),
            child_name=child["name"],
            signature=signature,
            consented_at=datetime.now(timezone.utc),
        )
        if not confirmed:
            raise HTTPException(
                status_code=503,
                detail=(
                    "We could not send your confirmation email, so nothing has changed "
                    "yet. Please try again in a few minutes."
                ),
            )
        AgeVerificationManager(auth_manager.db).log_parental_consent(
            profile_id=profile_id,
            parent_id=parent_id,
            consent_method=CONSENT_METHOD,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            electronic_signature=signature,
            verification_token=link,
            consent_type=voice_input.CONSENT_TYPE,
        )
        voice_input.allow(
            auth_manager.db,
            profile_id,
            by=parent_id,
            method=voice_input.EMAIL_PLUS,
        )
        _end_link(link)
    except DB_ERRORS as error:
        raise _database_down(error) from error
    return {
        "status": "success",
        "message": (
            f"{child['name']} can now speak to the tutor. If the chat is open, load the "
            "page again to see the microphone. We emailed you how to switch it off."
        ),
    }
