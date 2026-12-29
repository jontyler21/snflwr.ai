"""
Parental Consent API Routes - COPPA Compliance

Implements verifiable parental consent workflow per COPPA regulations.

Flow:
1. Parent creates child profile (under 13)
2. System sends the direct notice and a link to the account's own email address
3. Parent clicks link → completes consent form
4. System sends a confirmation to the same address, saying how to withdraw
5. System logs consent → activates profile

Method: "email plus" (16 CFR 312.5(b)(2)(viii)). It is only available while a
child's information is used internally and not disclosed to others, and step 4 is
what makes it verifiable: without a delivered confirmation the profile stays closed.
"""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr

from api.middleware.auth import audit_log, get_current_session, is_genuine_admin
from api.routes.deletion_follow_up import (
    finish_chat_deletion,
    tell_operator_about_notes,
)
from config import system_config
from core import retention, voice_input
from core.age_verification import (
    AgeVerificationError,
    AgeVerificationManager,
    generate_consent_verification_token,
)
from core.authentication import AuthSession, auth_manager
from core.email_service import email_service
from core.profile_manager import field_crypto
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

router = APIRouter()

CONSENT_METHOD = "email_plus"

EMAIL_NOT_SET_UP = (
    "Email is not set up on the computer that runs snflwr.ai, so the consent email "
    "cannot be sent. Set up email there (on a home server, run "
    f"{system_config.SETUP_COMMAND} --setup-email), then try again."
)


def _require_email_set_up() -> None:
    """Email off is a setup step the parent has to do, not something to retry."""
    if not email_service.enabled:
        raise HTTPException(status_code=503, detail=EMAIL_NOT_SET_UP)


def _account_email(user_id: str) -> str:
    """The parent account's own address. Consent email goes nowhere else.

    Raises a 400 the parent can act on when there is none.
    """
    info = auth_manager.get_user_info(user_id) or {}
    for candidate in (info.get("email"), info.get("username")):
        if candidate and "@" in candidate:
            return candidate.strip()
    raise HTTPException(
        status_code=400,
        detail="Your account has no email address. Add one in Settings, then try again.",
    )


def _account_name(user_id: str) -> str:
    """Most accounts have none. An email then greets nobody in particular."""
    try:
        rows = auth_manager.db.execute_query(
            "SELECT name FROM accounts WHERE parent_id = ?", (user_id,)
        )
        return (rows[0]["name"] if rows else None) or ""
    except DB_ERRORS as name_err:
        logger.warning(f"Database error looking up parent name: {name_err}")
        return ""


def _keep_link(user_id: str, token_hash: str) -> str:
    """Store an emailed link, for 7 days. Returns when it ends."""
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=7)).isoformat()
    auth_manager.db.execute_write(
        """
        INSERT INTO auth_tokens
        (token_id, user_id, token_type, token_hash, created_at, expires_at, is_valid)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            secrets.token_urlsafe(16),
            user_id,
            "email_verification",
            token_hash,
            now.isoformat(),
            expires_at,
            True,
        ),
    )
    return expires_at


def _account_of_link(token_hash: str) -> str:
    """The account that an emailed link was sent to, while the link can be used."""
    token_rows = auth_manager.db.execute_query(
        """
        SELECT user_id, expires_at, is_valid, used_at
        FROM auth_tokens
        WHERE token_hash = ? AND token_type = 'email_verification'
        """,
        (token_hash,),
    )
    if not token_rows:
        raise HTTPException(
            status_code=400, detail="Invalid or expired verification token"
        )
    row = token_rows[0]
    if not row["is_valid"] and row["used_at"] is None:
        # A new address or password ends the links that were sent before it.
        raise HTTPException(
            status_code=400,
            detail=(
                "This link no longer works. Send a new consent email from the "
                "Children page of your dashboard."
            ),
        )
    if not row["is_valid"]:
        # 409, so that the page can say that there is nothing left to do.
        raise HTTPException(
            status_code=409,
            detail=(
                "This link has been used already, so there is nothing left to do here. "
                "The Children page of your dashboard shows whether consent is needed."
            ),
        )
    if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Verification token has expired")
    return str(row["user_id"])


def _end_link(token_hash: str) -> None:
    auth_manager.db.execute_write(
        "UPDATE auth_tokens SET is_valid = FALSE, used_at = ? WHERE token_hash = ?",
        (datetime.now(timezone.utc).isoformat(), token_hash),
    )


def _require_signature(verification: "ConsentVerification") -> None:
    if not verification.accept_terms:
        raise HTTPException(
            status_code=400, detail="Please check the box to confirm your consent"
        )
    if len((verification.electronic_signature or "").strip()) < 2:
        raise HTTPException(
            status_code=400,
            detail="Electronic signature (your full name) is required",
        )


class ConsentRequest(BaseModel):
    """Request to initiate parental consent process"""

    profile_id: str
    parent_email: EmailStr
    # Older dashboards send these. The email uses what is stored in the profile.
    child_name: Optional[str] = None
    child_age: Optional[int] = None


class ConsentVerification(BaseModel):
    """Verify parental consent via token"""

    token: str
    electronic_signature: str  # Parent's full name typed
    accept_terms: bool
    # The box of its own on the consent page: speaking instead of typing.
    allow_voice: bool = False


class ConsentRevocation(BaseModel):
    """Revoke previously given consent"""

    profile_id: str
    reason: Optional[str] = None


@router.post("/request")
async def request_parental_consent(
    request: Request,
    request_data: ConsentRequest,
    auth_session: AuthSession = Depends(get_current_session),
):
    """
    Initiate parental consent process for under-13 child

    Sends verification email to parent with consent form link

    [LOCKED] SECURED: Parents can only request consent for their own children
    """
    try:
        # Verify this is the child's parent
        profile_rows = auth_manager.db.execute_query(
            """
            SELECT parent_id, age, name, encrypted_name, parental_consent_given
            FROM child_profiles WHERE profile_id = ?
            """,
            (request_data.profile_id,),
        )

        if not profile_rows:
            raise HTTPException(status_code=404, detail="Profile not found")

        row = profile_rows[0]
        parent_id = row["parent_id"] if isinstance(row, dict) else row[0]
        child_age = row["age"] if isinstance(row, dict) else row[1]
        stored_name = (
            (row.get("encrypted_name"), row.get("name"))
            if isinstance(row, dict)
            else (row[3], row[2])
        )
        consented_before = bool(
            row.get("parental_consent_given") if isinstance(row, dict) else row[4]
        )

        if parent_id != auth_session.user_id:
            logger.warning(
                f"Access denied: {sanitize_log_value(auth_session.user_id)!r} tried to request consent for profile {sanitize_log_value(request_data.profile_id)!r}"
            )
            raise HTTPException(
                status_code=403,
                detail="Access denied: You can only request consent for your own children",
            )

        # Verify child is under 13
        if child_age >= 13:
            raise HTTPException(
                status_code=400,
                detail=f"Parental consent not required for children age {child_age}",
            )

        # Anyone signed in could otherwise approve their own profile from their own
        # inbox, so the address must be the one on the account.
        account_email = _account_email(auth_session.user_id)
        if request_data.parent_email.strip().casefold() != account_email.casefold():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Consent email can only be sent to the address on your account. "
                    "To use a different one, change it in Settings first."
                ),
            )

        _require_email_set_up()

        token, token_hash = generate_consent_verification_token(
            parent_id=auth_session.user_id, profile_id=request_data.profile_id
        )
        expires_at = _keep_link(auth_session.user_id, token_hash)

        # Send verification email
        consent_url = f"{system_config.BASE_URL}/api/parental-consent/verify?token={token}&profile_id={request_data.profile_id}"

        parent_name = _account_name(auth_session.user_id)

        # The email says when the profile goes without consent, so this comes first.
        retention.consent_requested(auth_manager.db, request_data.profile_id)
        email_sent = await email_service.send_parental_consent_request(
            to_email=account_email,
            parent_name=parent_name,
            child_name=field_crypto.decrypt_name(*stored_name) or "your child",
            child_age=child_age,
            consent_url=consent_url,
            consented_before=consented_before,
        )

        if not email_sent:
            retention.consent_email_failed(auth_manager.db, request_data.profile_id)
            raise HTTPException(
                status_code=500,
                detail="Failed to send verification email. Please try again.",
            )

        # Audit log
        audit_log("request", "parental_consent", request_data.profile_id, auth_session)

        logger.info(
            f"Parental consent requested for profile {sanitize_log_value(request_data.profile_id)!r}"
        )

        return {
            "status": "success",
            "message": "Verification email sent to the registered parent email address",
            "expires_at": expires_at,
        }

    except HTTPException:
        raise
    except AgeVerificationError as e:
        logger.warning(f"Age verification failed during consent request: {e}")
        raise HTTPException(status_code=400, detail="Age verification failed")
    except DB_ERRORS as e:
        logger.error(f"Database error requesting parental consent: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error requesting parental consent: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/verify")
async def serve_parental_consent_page():
    """Serve the COPPA parental consent confirmation page linked from emails.

    Without this GET handler, clicking the verification URL sent by
    POST /api/parental-consent/request returned HTTP 405 Method Not Allowed.
    """
    from api.routes.dashboard import render_action_page

    return render_action_page("coppa-consent", "Parental Consent")


@router.post("/verify")
async def verify_parental_consent(
    verification: ConsentVerification, profile_id: str, request: Request
):
    """
    Verify parental consent via email token

    This endpoint is called when parent clicks the link in verification email
    and completes the consent form

    [UNLOCKED] PUBLIC: Accessible via token (no auth required)
    """
    try:
        age_manager = AgeVerificationManager(auth_manager.db)

        # Verify token exists and is valid. The hash is bound to this profile_id
        # (finding C2): only a consent token issued for THIS child matches, and
        # account email-verification tokens (hashed without a profile_id) can
        # never satisfy this lookup.
        from core.age_verification import consent_token_hash

        token_hash = consent_token_hash(verification.token, profile_id)

        user_id = _account_of_link(token_hash)

        _require_signature(verification)

        # Verify the profile belongs to the parent associated with this token
        profile_rows = auth_manager.db.execute_query(
            """
            SELECT parent_id, age, name, encrypted_name, parental_consent_given
            FROM child_profiles WHERE profile_id = ?
            """,
            (profile_id,),
        )
        if not profile_rows:
            raise HTTPException(status_code=404, detail="Profile not found")
        _prow = profile_rows[0]
        if isinstance(_prow, dict):
            profile_parent = _prow["parent_id"]
            profile_age = _prow.get("age")
            stored_name = (_prow.get("encrypted_name"), _prow.get("name"))
            consented_before = bool(_prow.get("parental_consent_given"))
        else:
            profile_parent, profile_age = _prow[0], _prow[1]
            stored_name = (_prow[3], _prow[2])
            consented_before = bool(_prow[4])

        # Re-check the under-13 gate at verify time (finding C2): /request checks
        # it, but /verify must not be reachable out-of-band for a 13+ profile.
        if profile_age is not None and profile_age >= 13:
            raise HTTPException(
                status_code=400,
                detail="Parental consent is only applicable to children under 13",
            )

        if profile_parent != user_id:
            logger.warning(
                "Consent verification: token user_id %r does not own profile %r (owner: %r)",
                sanitize_log_value(user_id),
                sanitize_log_value(profile_id),
                sanitize_log_value(profile_parent),
            )
            raise HTTPException(
                status_code=403, detail="Token does not match profile owner"
            )

        # Get client IP and user agent for audit trail
        client_ip = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")

        _require_email_set_up()

        # Confirm to the parent BEFORE anything is recorded. If this cannot be
        # delivered, consent is not verifiable: the profile stays closed and the
        # link stays valid, so the parent can simply submit the form again.
        confirmed = await email_service.send_parental_consent_confirmation(
            to_email=_account_email(user_id),
            child_name=field_crypto.decrypt_name(*stored_name) or "your child",
            signature=verification.electronic_signature.strip(),
            consented_at=datetime.now(timezone.utc),
            voice=verification.allow_voice,
        )
        if not confirmed:
            raise HTTPException(
                status_code=503,
                detail=(
                    "We could not send your confirmation email, so consent is not "
                    "complete yet. Please try again in a few minutes."
                ),
            )

        # Log parental consent
        consent_id = age_manager.log_parental_consent(
            profile_id=profile_id,
            parent_id=user_id,
            consent_method=CONSENT_METHOD,
            ip_address=client_ip,
            user_agent=user_agent,
            electronic_signature=verification.electronic_signature,
            verification_token=token_hash,
            renewal=consented_before,
        )

        # Update profile consent status
        consent_date = datetime.now(timezone.utc).isoformat()
        activated = age_manager.update_profile_consent_status(
            profile_id=profile_id,
            consent_given=True,
            consent_date=consent_date,
            consent_method=CONSENT_METHOD,
        )
        if not activated:
            raise HTTPException(
                status_code=503, detail="Service temporarily unavailable"
            )

        if verification.allow_voice:
            age_manager.log_parental_consent(
                profile_id=profile_id,
                parent_id=user_id,
                consent_method=CONSENT_METHOD,
                ip_address=client_ip,
                user_agent=user_agent,
                electronic_signature=verification.electronic_signature,
                verification_token=token_hash,
                consent_type=voice_input.CONSENT_TYPE,
            )
            voice_input.allow(
                auth_manager.db, profile_id, by=user_id, method=voice_input.EMAIL_PLUS
            )

        _end_link(token_hash)

        logger.info(
            f"Parental consent verified for profile {sanitize_log_value(profile_id)!r}, consent_id: {sanitize_log_value(consent_id)!r}"
        )

        return {
            "status": "success",
            "message": (
                "Your consent is confirmed and the profile is active. We emailed you a "
                "confirmation that explains how to withdraw it. If your child has no "
                "chat login yet, make one on the Children page of your dashboard. One "
                "that they have already opens within a minute."
            ),
            "consent_id": consent_id,
            "profile_id": profile_id,
            "verified_at": consent_date,
        }

    except HTTPException:
        raise
    except AgeVerificationError as e:
        logger.warning(f"Age verification failed during consent verification: {e}")
        raise HTTPException(status_code=400, detail="Age verification failed")
    except DB_ERRORS as e:
        logger.error(f"Database error verifying parental consent: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error verifying parental consent: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/revoke")
async def revoke_parental_consent(
    revocation: ConsentRevocation,
    auth_session: AuthSession = Depends(get_current_session),
):
    """
    Revoke previously given parental consent

    Per 16 CFR § 312.6(a)(4), this permanently deletes the child profile and
    all associated data (conversations, messages, safety incidents, learning
    analytics, prior consent records). The deletion is atomic and audited.

    [LOCKED] SECURED: Parents can only revoke consent for their own children
    """
    try:
        age_manager = AgeVerificationManager(auth_manager.db)

        # Verify parent owns this profile
        profile_rows = auth_manager.db.execute_query(
            "SELECT parent_id FROM child_profiles WHERE profile_id = ?",
            (revocation.profile_id,),
        )

        if not profile_rows:
            raise HTTPException(status_code=404, detail="Profile not found")

        row = profile_rows[0]
        parent_id = row["parent_id"] if isinstance(row, dict) else row[0]

        if parent_id != auth_session.user_id:
            raise HTTPException(
                status_code=403,
                detail="Access denied: You can only revoke consent for your own children",
            )

        # The reason that came with the request is not kept: it can name the child,
        # and the audit log outlives this deletion.
        deletion = age_manager.revoke_parental_consent(
            profile_id=revocation.profile_id,
            parent_id=auth_session.user_id,
        )

        if deletion is None:
            # Distinguish 'nothing to revoke' from server error: the profile
            # row either never existed or was already deleted.
            still_exists = auth_manager.db.execute_query(
                "SELECT 1 FROM child_profiles WHERE profile_id = ?",
                (revocation.profile_id,),
            )
            if not still_exists:
                raise HTTPException(
                    status_code=404,
                    detail="Profile not found or already revoked",
                )
            raise HTTPException(status_code=500, detail="Failed to revoke consent")

        # Audit log
        audit_log("revoke", "parental_consent", revocation.profile_id, auth_session)

        # Open WebUI keeps its OWN copy of the child's chats, which the database
        # cannot reach. §312.6(a)(4) deletion is incomplete until that is gone too.
        chats_removed = await finish_chat_deletion(
            auth_manager.db, deletion.chat_accounts
        )
        if not deletion.notes_removed:
            await tell_operator_about_notes()

        logger.warning(
            f"Parental consent revoked for profile {sanitize_log_value(revocation.profile_id)!r}"
        )

        message = (
            "Parental consent revoked. The child profile and all "
            "associated data have been permanently deleted."
        )
        if not (chats_removed and deletion.notes_removed):
            message = "Parental consent revoked. The child profile is deleted."
        if not chats_removed:
            message += (
                " The chat page still has a copy of the chats, which will be deleted "
                "as soon as it can be reached."
            )
        if not deletion.notes_removed:
            message += (
                " Some study notes could not be deleted yet. This is tried again "
                "every day."
            )
        return {
            "status": "success",
            "message": message,
            "profile_id": revocation.profile_id,
            "chat_account_removed": chats_removed,
            "notes_removed": deletion.notes_removed,
        }

    except HTTPException:
        raise
    except AgeVerificationError as e:
        logger.warning(f"Age verification failed during consent revocation: {e}")
        raise HTTPException(status_code=400, detail="Age verification failed")
    except DB_ERRORS as e:
        logger.error(f"Database error revoking parental consent: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error revoking parental consent: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/status/{profile_id}")
async def get_consent_status(
    profile_id: str, auth_session: AuthSession = Depends(get_current_session)
):
    """
    Get current parental consent status for a profile

    [LOCKED] SECURED: Parents can only view status for their own children
    """
    try:
        age_manager = AgeVerificationManager(auth_manager.db)

        # Verify parent owns this profile
        profile_rows = auth_manager.db.execute_query(
            "SELECT parent_id FROM child_profiles WHERE profile_id = ?", (profile_id,)
        )

        if not profile_rows:
            raise HTTPException(status_code=404, detail="Profile not found")

        row = profile_rows[0]
        parent_id = row["parent_id"] if isinstance(row, dict) else row[0]

        if parent_id != auth_session.user_id and not is_genuine_admin(auth_session):
            raise HTTPException(
                status_code=403,
                detail="Access denied: You can only view consent status for your own children",
            )

        # Get consent status
        consent_status = age_manager.get_consent_status(profile_id)

        if "error" in consent_status:
            raise HTTPException(status_code=404, detail=consent_status["error"])

        # Get consent log history
        consent_history = auth_manager.db.execute_query(
            """
            SELECT consent_id, consent_type, consent_method, consent_date,
                   electronic_signature, is_active
            FROM parental_consent_log
            WHERE profile_id = ?
            ORDER BY consent_date DESC
            LIMIT 10
            """,
            (profile_id,),
        )

        return {
            "status": "success",
            "consent_status": consent_status,
            "consent_history": [
                {
                    "consent_id": (
                        row["consent_id"] if isinstance(row, dict) else row[0]
                    ),
                    "consent_type": (
                        row["consent_type"] if isinstance(row, dict) else row[1]
                    ),
                    "consent_method": (
                        row["consent_method"] if isinstance(row, dict) else row[2]
                    ),
                    "consent_date": (
                        row["consent_date"] if isinstance(row, dict) else row[3]
                    ),
                    "electronic_signature": (
                        row["electronic_signature"] if isinstance(row, dict) else row[4]
                    ),
                    "is_active": bool(
                        row["is_active"] if isinstance(row, dict) else row[5]
                    ),
                }
                for row in consent_history
            ],
        }

    except HTTPException:
        raise
    except AgeVerificationError as e:
        logger.warning(f"Age verification failed during consent status check: {e}")
        raise HTTPException(status_code=400, detail="Age verification failed")
    except DB_ERRORS as e:
        logger.error(f"Database error retrieving consent status: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error retrieving consent status: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
