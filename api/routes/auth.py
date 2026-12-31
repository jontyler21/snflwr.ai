"""
Authentication API Routes
Parent/admin authentication
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

import requests  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api.middleware.auth import audit_log, get_current_session, is_genuine_admin
from api.middleware.csrf_protection import set_csrf_cookie
from api.middleware.login_throttle import login_rate_limit
from config import safety_config, system_config
from core import pause, policy_notice, release_notice
from core.authentication import (
    AccountLockedError,
    AuthenticationError,
    AuthSession,
    InvalidCredentialsError,
    auth_manager,
)
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from safety.disclosure_health import BEHIND_AFTER_S, disclosure_check_health
from safety.safety_contact import safety_contact
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
from utils import email_health
from utils.logger import get_logger
from utils.rate_limiter import rate_limiter

logger = get_logger(__name__)

router = APIRouter()


def check_auth_rate_limit(request: Request):
    """
    Rate limiting dependency for registration and password reset

    Limit: 5 requests per minute per IP, shared by these endpoints.
    Login has its own limits; see api/middleware/login_throttle.py.
    """
    # Get client IP
    client_ip = request.client.host if request.client else "unknown"

    # Check rate limit (5 requests per minute)
    allowed, info = rate_limiter.check_rate_limit(
        identifier=client_ip, max_requests=5, window_seconds=60, limit_type="auth"
    )

    if not allowed:
        logger.warning(f"Rate limit exceeded for IP {client_ip}: {info}")
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests. Retry after {info.get('retry_after', 60)} seconds.",
            headers={"Retry-After": str(info.get("retry_after", 60))},
        )

    return info


_CHAT_SIGN_IN = "OPENWEBUI_AUTH"  # in place of a password hash


def _chat_page_address(email: str) -> Optional[str]:
    """What to sign in to the chat page with, for the owner account that was made there.

    Open WebUI holds its password, so snflwr.ai has none to compare with. None for every
    other account. The account is found the same way as in ``authenticate_parent``, so the
    address that gets the alerts works as well as the one that the chat page knows.
    """
    identifier = email.strip()
    find = "SELECT username, password_hash FROM accounts WHERE"
    query = auth_manager.db.execute_query
    rows = (
        query(f"{find} username = ?", (identifier,))
        or query(
            f"{find} username = ? AND password_hash = ?",
            (identifier.lower(), _CHAT_SIGN_IN),
        )
        or query(
            f"{find} email_hash = ? AND is_active = TRUE",
            (get_email_crypto().hash_email(identifier.lower()),),
        )
    )
    if rows:
        if rows[0]["password_hash"] != _CHAT_SIGN_IN:
            return None
        username = rows[0]["username"] or ""
        return username if "@" in username else identifier
    # Until version 1.5.1 the address of the chat page was forgotten when the owner chose
    # another one for the alerts. Their next sign-in stores it.
    forgotten = query(
        f"{find} password_hash = ? AND is_active = TRUE AND username NOT LIKE ?",
        (_CHAT_SIGN_IN, "%@%"),
    )
    if forgotten:
        return identifier
    # Before the first account here, the owner can exist on the chat page alone. Their
    # first sign-in brings them over, on this page as on the admin page.
    return None if query("SELECT parent_id FROM accounts LIMIT 1") else identifier


def _authenticate(email: str, password: str):
    """Check a dashboard sign-in. Returns ``(success, session or error)``."""
    address = _chat_page_address(email)
    if address is None:
        return auth_manager.authenticate_parent(email, password)

    from api.routes.admin.auth import sign_in_owner

    try:
        session_data = sign_in_owner(address, password)
    except requests.RequestException as e:
        logger.error(f"Owner sign-in: the chat page did not answer: {e}")
        raise HTTPException(
            status_code=503,
            detail="The chat page is not answering, and it checks this password. "
            "Wait a minute and try again.",
        ) from e
    if session_data is None:
        return False, "Invalid username or password"
    return True, session_data


class LoginRequest(BaseModel):
    """Login request"""

    email: str
    password: str


class RegisterRequest(BaseModel):
    """Registration request"""

    email: str
    password: str
    verify_password: str


class VerifyEmailRequest(BaseModel):
    """Email verification request"""

    token: str


class ForgotPasswordRequest(BaseModel):
    """Forgot password request"""

    email: str


class ResetPasswordRequest(BaseModel):
    """Reset password request"""

    token: str
    new_password: str
    verify_password: str


class ChangeEmailRequest(BaseModel):
    """Change the account / notification email of the current parent"""

    new_email: str
    # Missing from a page that was opened before an update. That gets the same answer
    # as a wrong one, in words that the page can show.
    password: str = Field(default="", max_length=1024)


class ConfirmEmailRequest(BaseModel):
    """The code that was sent to the new address"""

    new_email: str
    code: str = Field(max_length=40)


class ChangePasswordRequest(BaseModel):
    """Change the current parent's password (requires the current password)"""

    current_password: str
    new_password: str
    verify_password: str


@router.post("/login")
def login(
    request: LoginRequest,
    response: Response,
    rate_limit_info: dict = Depends(login_rate_limit),
):
    """Parent/admin login"""
    try:
        success, result = _authenticate(request.email, request.password)

        if not success:
            raise HTTPException(status_code=401, detail=result)

        # result is a session dict with parent_id, session_token, expires_at
        session_data = result

        # Set CSRF token cookie for subsequent requests
        csrf_token = set_csrf_cookie(response)

        return {
            "session": session_data,
            "token": session_data["session_token"],
            "csrf_token": csrf_token,  # Return token for AJAX requests
        }

    except HTTPException:
        raise
    except AccountLockedError as e:
        logger.warning(f"Account locked during login: {e}")
        raise HTTPException(status_code=401, detail="Account temporarily locked")
    except InvalidCredentialsError as e:
        logger.info(f"Invalid credentials during login: {e}")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    except AuthenticationError as e:
        logger.warning(f"Authentication failed during login: {e}")
        raise HTTPException(status_code=401, detail="Authentication failed")
    except DB_ERRORS as e:
        logger.error(f"Database error during login: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during login: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/register")
def register(
    request: RegisterRequest,
    response: Response,
    rate_limit_info: dict = Depends(check_auth_rate_limit),
):
    """Register new parent account"""
    if not system_config.PARENT_REGISTRATION_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="New accounts are created by the administrator of this snflwr.ai.",
        )

    try:
        # Verify passwords match (auth_manager doesn't handle this)
        if request.password != request.verify_password:
            raise HTTPException(status_code=400, detail="Passwords do not match")

        success, result = auth_manager.create_parent_account(
            username=request.email,
            password=request.password,
            email=request.email,
        )

        if not success:
            raise HTTPException(status_code=400, detail=result)

        user_id = result

        # Generate and dispatch the verification email promised below (best-effort
        # so registration still succeeds when SMTP is disabled or mocked).
        try:
            tok_res = auth_manager.generate_verification_token(user_id)
            if (
                isinstance(tok_res, tuple)
                and len(tok_res) == 3
                and tok_res[0]
                and isinstance(tok_res[1], str)
                and tok_res[1]
            ):
                email_service.send_verification_email(
                    user_id=user_id,
                    user_email=request.email,
                    user_name=request.email.split("@")[0],
                    verification_token=tok_res[1],
                )
        except Exception as verify_err:
            logger.warning(f"Verification email dispatch skipped/failed: {verify_err}")

        # Set CSRF token cookie for new account
        csrf_token = set_csrf_cookie(response)

        return {
            "status": "success",
            "user_id": user_id,
            "csrf_token": csrf_token,
            "message": "Account created successfully! Please check your email to verify your account.",
        }

    except HTTPException:
        raise
    except AuthenticationError as e:
        logger.warning(f"Registration failed: {e}")
        raise HTTPException(status_code=400, detail="Registration failed")
    except DB_ERRORS as e:
        logger.error(f"Database error during registration: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during registration: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/logout")
def logout(session: AuthSession = Depends(get_current_session)):
    """
    Logout current session

    [LOCKED] SECURED: Requires authentication - users can only logout their own session
    """
    try:
        # Logout the authenticated session
        success = auth_manager.logout(session.session_token)
        if not success:
            raise HTTPException(status_code=400, detail="Logout failed")

        # Audit log
        audit_log("logout", "session", session.session_token, session)

        return {"status": "success"}

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error during logout: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during logout: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _newer_version(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if info.get("role") != "admin":
        return None
    notice = release_notice.current(db_manager)
    return notice.as_dict() if notice else None


@router.post("/policy-changes/{change_id}/read")
def confirm_policy_change(
    change_id: str, session: AuthSession = Depends(get_current_session)
):
    """The parent has read what changes in the privacy policy."""
    try:
        policy_notice.confirm(db_manager, session.user_id, change_id)
        return {"policy_changes": policy_notice.unread(db_manager, session.user_id)}
    except DB_ERRORS as e:
        logger.error("Reading a policy change failed (%s)", type(e).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.get("/account")
def get_account(session: AuthSession = Depends(get_current_session)):
    """
    Return the current parent's account details for the Settings view.

    Crucially this exposes the *stored* notification email (where safety alerts
    are delivered) rather than the login-session email, so a parent can always
    confirm the true alert destination after changing it.

    [LOCKED] SECURED: Returns only the authenticated session's own account.
    """
    try:
        info = auth_manager.get_user_info(session.user_id)
        if not info:
            raise HTTPException(status_code=404, detail="Account not found")

        contact_problem = safety_contact.problem()
        return {
            # An administrator's account runs the install (account_deletion.py).
            "role": info.get("role"),
            "can_delete": info.get("role") == "parent",
            # What the screen for deleting the account has to say.
            "at_a_school": system_config.is_school(),
            "kept_days_after_deletion": {
                "log": safety_config.AUDIT_LOG_RETENTION_DAYS,
                "log_files": safety_config.LOG_FILE_RETENTION_DAYS,
                "backups": system_config.BACKUP_RETENTION_DAYS,
            },
            "policy_url": (system_config.PRIVACY_POLICY_URL or "").strip() or None,
            "sign_in_email": info.get("username"),
            "notification_email": info.get("email"),
            "created_at": info.get("created_at"),
            # False on an install with no mail provider: neither safety alerts nor
            # the under-13 consent email can reach the parent.
            "email_ready": bool(email_service.enabled),
            "setup_command": system_config.SETUP_COMMAND,
            "links_open_only_here": system_config.links_open_only_here(),
            "links_open_only_at_home": system_config.links_open_only_at_home(),
            # /api/billing answers administrators only.
            "can_manage_billing": info.get("role") == "admin"
            and bool(system_config.LS_CUSTOMER_PORTAL_URL),
            # Paused for all students (core/pause.py).
            "tutor_paused": pause.is_on(db_manager),
            # Changes of the privacy policy that they have not confirmed to have read.
            "policy_changes": policy_notice.unread(db_manager, session.user_id),
            # A newer version, for whoever runs the install.
            "newer_version": _newer_version(info),
            # Why the mail server can't be used at the moment, else None. Never
            # depends on an alert (utils/email_health.py).
            "email_problem": email_health.problem() if email_service.enabled else None,
            # The model that reads every message for signs of harm has not answered for a
            # while. The same for every family, so it says nothing about a child.
            "safety_check_behind": disclosure_check_health.down_for() >= BEHIND_AFTER_S,
            # False when no adult would hear of a report that is held back from the
            # parent (safety/safety_contact.py). Says nothing about any report.
            "safety_contact_ready": contact_problem is None,
            "safety_contact_has_account": contact_problem == "has_account",
            "safety_contact_unconfirmed": contact_problem == "unconfirmed",
        }

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error fetching account: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error fetching account: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def limit_per_account(session: AuthSession, what: str, per_hour: int) -> None:
    """Counts for the account, because a school shares one address on the network."""
    allowed, info = rate_limiter.check_rate_limit(
        identifier=f"{what}:{session.user_id}",
        max_requests=per_hour,
        window_seconds=3600,
        limit_type="auth",
    )
    if not allowed:
        wait = info.get("retry_after") or 60
        raise HTTPException(
            status_code=429,
            detail=f"Too many tries. Try again in {max(1, round(wait / 60))} minutes.",
            headers={"Retry-After": str(wait)},
        )


def _confirm_own_password(session: AuthSession, password: str) -> None:
    """Refuse unless whoever holds this session also knows the account's password.

    An unattended dashboard is enough for the session. Raises on a database error.
    """
    limit_per_account(session, "own-password", per_hour=10)
    if password and auth_manager.is_password(session.user_id, password):
        return
    # An administrator can also sign in with their password from the chat page, and
    # the owner at home has only that one.
    if password and is_genuine_admin(session):
        from api.routes.admin.auth import is_chat_password

        try:
            if is_chat_password(session, password):
                return
        except (requests.RequestException, ValueError) as e:
            logger.error(f"Could not check a password with the chat page: {e}")
            raise HTTPException(
                status_code=503,
                detail="The chat page is not answering, and it checks this password. "
                "Wait a minute and try again.",
            ) from e
    # Not 401, which means to the dashboard that the session has ended.
    raise HTTPException(
        status_code=400, detail="That password is not right. Nothing was changed."
    )


_ADDRESS_REFUSED = "Could not update email. It may be invalid or already in use."


@router.post("/change-email")
def change_email(
    request: ChangeEmailRequest,
    session: AuthSession = Depends(get_current_session),
):
    """
    Send a code to the address that the current parent wants for the account.

    Safety alerts, consent requests and account notifications go to that address, so it
    changes only when the code is typed (``/change-email/confirm``). It is separate from
    the sign-in identity: changing it does not change the email you log in with.

    Links for a new password go there too, so this asks for the password. Otherwise an
    unattended dashboard would be enough to take over the account.

    [LOCKED] SECURED: Acts only on the authenticated session's own account, and only
    with its password.
    """
    try:
        if not email_service.enabled:
            raise HTTPException(
                status_code=503,
                detail="Email is not set up on this server, so a new address can't be "
                "confirmed. Ask whoever runs snflwr.ai to turn email on.",
            )
        _confirm_own_password(session, request.password)
        limit_per_account(session, "email-change", per_hour=5)

        new_email = request.new_email.strip()
        code = auth_manager.start_email_change(session.user_id, new_email)
        if code is None:
            raise HTTPException(status_code=400, detail=_ADDRESS_REFUSED)
        if not email_service.send_email_change_code(new_email, code):
            raise HTTPException(
                status_code=503,
                detail="The email with the code could not be sent. Check the address, "
                "or try again later.",
            )
        return {"status": "code_sent"}

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error during email change: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during email change: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/change-email/confirm")
def confirm_email_change(
    request: ConfirmEmailRequest,
    session: AuthSession = Depends(get_current_session),
):
    """
    Change the account's address, given the code that was sent there.

    [LOCKED] SECURED: Acts only on the authenticated session's own account.
    """
    try:
        limit_per_account(session, "email-change-code", per_hour=10)

        before = auth_manager.get_user_info(session.user_id) or {}
        new_email = request.new_email.strip().lower()
        if not auth_manager.finish_email_change(
            session.user_id, new_email, request.code
        ):
            raise HTTPException(
                status_code=400,
                detail="That code is wrong or older than an hour. Check it, or have a "
                "new one sent.",
            )

        audit_log("update", "account_email", session.user_id, session)
        old_email = before.get("email")
        if old_email and old_email.lower() != new_email:
            email_service.send_email_changed_notice(old_email)

        return {"status": "success", "email": new_email}

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error during email change: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during email change: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/change-password")
def change_password(
    request: ChangePasswordRequest,
    session: AuthSession = Depends(get_current_session),
):
    """
    Change the current parent's password.

    Requires the current password. On success the auth layer invalidates all
    of this account's sessions, so the client must sign in again (reauth=True).

    [LOCKED] SECURED: Acts only on the authenticated session's own account.
    """
    try:
        if request.new_password != request.verify_password:
            raise HTTPException(status_code=400, detail="Passwords do not match")

        # Shared with the change of address: both answer whether a guess was right.
        limit_per_account(session, "own-password", per_hour=10)
        success, error = auth_manager.change_password(
            session.user_id, request.current_password, request.new_password
        )

        if not success:
            # e.g. wrong current password, or new password too weak.
            raise HTTPException(
                status_code=400, detail=error or "Could not change password"
            )

        audit_log("update", "account_password", session.user_id, session)

        return {
            "status": "success",
            "reauth": True,
            "message": "Password changed. Please sign in again.",
        }

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error during password change: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during password change: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/validate/{session_id}")
def validate_session(
    session_id: str, current_session: AuthSession = Depends(get_current_session)
):
    """
    Validate session token.

    Requires authentication to prevent unauthenticated enumeration of session IDs
    and leaking of user data. Only the session owner or an admin can validate a session.
    """
    try:
        is_valid, session = auth_manager.validate_session(session_id)

        if not is_valid:
            raise HTTPException(status_code=401, detail="Invalid or expired session")

        # Only allow validating your own session (or a genuine admin — never the
        # internal relay key).
        if (
            not is_genuine_admin(current_session)
            and current_session.user_id != session.user_id
        ):
            raise HTTPException(
                status_code=403, detail="Not authorized to validate this session"
            )

        # Return limited session info — don't expose internal fields
        return {
            "valid": True,
            "session": {
                "session_id": session.session_token,
                "role": session.role,
                "expires_at": getattr(session, "expires_at", None),
            },
        }

    except HTTPException:
        raise
    except AuthenticationError as e:
        logger.warning(f"Session validation failed: {e}")
        raise HTTPException(status_code=401, detail="Session validation failed")
    except DB_ERRORS as e:
        logger.error(f"Database error during session validation: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during session validation: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/verify-email")
def verify_email(request: VerifyEmailRequest):
    """
    Verify email address with token

    This endpoint is called when a user clicks the verification link in their email.
    It marks the user's email as verified in the database.
    """
    try:
        success, user_id, error = auth_manager.verify_email_token(request.token)

        if not success:
            raise HTTPException(
                status_code=400, detail=error or "Invalid or expired verification token"
            )

        logger.info(f"Email verified successfully for user: {user_id}")

        return {
            "status": "success",
            "message": "Email verified successfully! You can now log in.",
        }

    except HTTPException:
        raise
    except AuthenticationError as e:
        logger.warning(f"Email verification failed: {e}")
        raise HTTPException(status_code=400, detail="Email verification failed")
    except DB_ERRORS as e:
        logger.error(f"Database error during email verification: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during email verification: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


# Two threads, so that a slow mail server can't use up the ones that answer requests.
_reset_mail = ThreadPoolExecutor(max_workers=2, thread_name_prefix="reset-mail")


def _send_reset_link(email: str) -> None:
    """Send a link for a new password, if this address belongs to an account."""
    try:
        success, token, error = auth_manager.generate_password_reset_token(email)
        if not success:
            logger.error(f"Password reset token generation failed: {error}")
        if not success or not token:
            return
        rows = auth_manager.db.execute_read(
            "SELECT parent_id, name FROM accounts WHERE email_hash = ?",
            (get_email_crypto().hash_email(email),),
        )
        if not rows:
            return
        sent, error = email_service.send_password_reset_email(
            user_id=rows[0]["parent_id"],
            user_email=email,
            user_name=rows[0]["name"] or "User",
            reset_token=token,
        )
        if not sent:
            logger.error(f"Failed to send password reset email: {error}")
    except DB_ERRORS as e:
        logger.error(f"Database error during password reset request: {e}")
    except Exception as e:  # Intentional catch-all: nothing else reports a lost thread
        logger.exception(f"Unexpected error during password reset request: {e}")


@router.post("/forgot-password")
def forgot_password(
    request: ForgotPasswordRequest,
    rate_limit_info: dict = Depends(check_auth_rate_limit),
):
    """
    Request password reset

    The answer is the same whether or not the address has an account, and so is the time
    it takes: the lookup and the email come after it. Not a BackgroundTask, because the
    next request on the same connection would wait for that and show the difference.
    """
    _reset_mail.submit(_send_reset_link, request.email)
    return {
        "status": "success",
        "message": "If an account exists with that email, a password reset link has been sent.",
    }


@router.post("/reset-password")
def reset_password(
    request: ResetPasswordRequest,
    rate_limit_info: dict = Depends(check_auth_rate_limit),
):
    """
    Reset password with token

    Validates the reset token and updates the user's password.
    Logs the user out of all sessions for security.
    """
    try:
        # Validate passwords match
        if request.new_password != request.verify_password:
            raise HTTPException(status_code=400, detail="Passwords do not match")

        # Reset password using token
        success, error = auth_manager.reset_password_with_token(
            token=request.token, new_password=request.new_password
        )

        if not success:
            raise HTTPException(
                status_code=400, detail=error or "Invalid or expired reset token"
            )

        logger.info("Password reset successfully")

        return {
            "status": "success",
            "message": "Password reset successfully. Please log in with your new password.",
        }

    except HTTPException:
        raise
    except AuthenticationError as e:
        logger.warning(f"Password reset failed: {e}")
        raise HTTPException(status_code=400, detail="Password reset failed")
    except DB_ERRORS as e:
        logger.error(f"Database error during password reset: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error during password reset: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
