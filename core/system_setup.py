"""Service helpers for first-run setup and internal Open WebUI profile resolution.

Extracted from ``api/routes/system.py`` so HTTP route handlers stay thin and
business logic (initial account creation, COPPA <13 deferral, auto-login, and
Open WebUI user-to-profile lookup) can be tested and reused directly.
"""

from __future__ import annotations

import hmac
import re
from typing import Any, Callable, Dict, Optional, Tuple

import requests  # type: ignore[import-untyped]

import config as _config
from core import authentication as _auth_mod
from core import chat_page_access
from core import profile_manager as _profile_manager_mod
from storage import database as _database_mod
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

_CHAT_PAGE_HAS_AN_OWNER = (
    "snflwr.ai has an owner already. Sign in with the email address and password that "
    "you use on the chat page."
)
_USER_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")


class SetupAlreadyCompletedError(Exception):
    """Raised when first-run setup is invoked after an account already exists."""


class SetupUnavailableError(Exception):
    """Raised when the database cannot be queried to verify setup state."""


class SetupValidationError(Exception):
    """Raised when first-run setup input fails validation or account creation."""


class SetupInternalError(Exception):
    """Raised on unexpected failures while creating the initial owner account."""


def verify_internal_api_token(authorization: Optional[str]) -> bool:
    """Validate an internal Bearer/raw token against ``config.INTERNAL_API_KEY``."""
    token = (
        authorization.split(" ", 1)[1]
        if authorization and " " in authorization
        else authorization
    )
    return bool(token and hmac.compare_digest(token, _config.INTERNAL_API_KEY))


def lookup_profile_for_owui_user(user_id: str) -> str:
    """Resolve the active child ``profile_id`` for an Open WebUI user."""
    if not _USER_ID_PATTERN.match(user_id):
        return "default_profile"

    try:
        db = _database_mod.db_manager
        profiles = db.execute_query(
            """
            SELECT profile_id FROM child_profiles
            WHERE owui_user_id = ? AND is_active = TRUE
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id,),
        )
        if not profiles:
            profiles = db.execute_query(
                """
                SELECT profile_id FROM child_profiles
                WHERE parent_id = ? AND is_active = TRUE
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (user_id,),
            )
        if profiles:
            row = profiles[0]
            pid = row["profile_id"] if isinstance(row, dict) else row[0]
            return str(pid)
        return f"no_profile_{user_id}"
    except DB_ERRORS as exc:
        logger.error(
            "Database error looking up profile for user %r: %s",
            sanitize_log_value(user_id),
            exc,
        )
        return f"no_profile_{user_id}"
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception(
            "Unexpected error looking up profile for user %r: %s",
            sanitize_log_value(user_id),
            exc,
        )
        return f"no_profile_{user_id}"


def check_system_initialized() -> bool:
    """Return True if at least one account exists in the database."""
    try:
        rows = _database_mod.db_manager.execute_query(
            "SELECT COUNT(*) as count FROM accounts"
        )
        return bool(rows and rows[0]["count"] > 0)
    except DB_ERRORS as exc:
        logger.error("Database error checking setup status: %s", exc)
        return False
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception("Unexpected error checking setup status: %s", exc)
        return False


def setup_needed() -> bool:
    """Whether the login page should offer the first-run wizard.

    Not when the chat page has an owner already. That account is the owner here too, and
    the first sign-in with it brings it over.
    """
    return (
        _config.system_config.WEB_SETUP_ENABLED
        and not check_system_initialized()
        and not chat_page_access.owner_exists()
    )


def ensure_setup_allowed() -> None:
    """Ensure setup is on and the system has zero accounts before running it."""
    if not _config.system_config.WEB_SETUP_ENABLED:
        raise SetupAlreadyCompletedError(
            "Web setup is turned off on this installation. "
            "Sign in with the administrator account."
        )
    try:
        rows = _database_mod.db_manager.execute_query(
            "SELECT COUNT(*) as count FROM accounts"
        )
    except DB_ERRORS as exc:
        logger.error("Database error in setup guard: %s", exc)
        raise SetupUnavailableError(
            "Cannot verify system state. Please try again in a moment."
        ) from exc
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception("Unexpected error in setup guard: %s", exc)
        raise SetupUnavailableError(
            "Cannot verify system state. Please try again in a moment."
        ) from exc

    if rows and rows[0]["count"] > 0:
        raise SetupAlreadyCompletedError(
            "Setup has already been completed. Please log in instead."
        )


def _create_optional_child_profile(
    user_id: str,
    child_name: Optional[str],
    child_age: Optional[int],
    child_grade_level: Optional[str],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Create initial child profile if >=13, or defer for COPPA consent if <13."""
    if not (child_name and child_age is not None):
        return None, False

    if child_age < 13:
        logger.info(
            "Setup: child age %r requires parental consent workflow; profile creation deferred.",
            sanitize_log_value(child_age),
        )
        return None, True

    try:
        profile_mgr = _profile_manager_mod.ProfileManager(_auth_mod.auth_manager.db)
        profile = profile_mgr.create_profile(
            parent_id=user_id,
            name=child_name,
            age=child_age,
            grade=child_grade_level or "5",
        )
        return (profile.to_dict() if profile else None), False
    except DB_ERRORS as exc:
        logger.warning("Setup: child profile creation DB error (non-fatal): %s", exc)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("Setup: child profile creation failed (non-fatal): %s", exc)
    return None, False


def _create_chat_page_owner(
    email: str,
    password: str,
    sign_in_owner: Callable[[str, str], Optional[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Make the owner on the chat page and sign them in here, which brings them over.

    Returns their session, or None when the chat page doesn't answer: then they get an
    account here alone, and the chat page keeps waiting for its owner.
    """
    owned = chat_page_access.owner_exists()
    if owned is None:
        return None
    if owned:
        raise SetupAlreadyCompletedError(_CHAT_PAGE_HAS_AN_OWNER)

    problem = _auth_mod.auth_manager.problem_with_new_account(email, password, email)
    if problem:
        raise SetupValidationError(problem)
    try:
        chat_page_access.create_owner(email, password)
    except chat_page_access.ChatPageUnavailable as exc:
        raise SetupUnavailableError(
            "The chat page did not answer. Please try again in a moment."
        ) from exc
    except chat_page_access.ChatPageError as exc:
        # Somebody else may have finished in the meantime.
        if chat_page_access.owner_exists():
            raise SetupAlreadyCompletedError(_CHAT_PAGE_HAS_AN_OWNER) from exc
        raise SetupValidationError(str(exc)) from exc

    try:
        session = sign_in_owner(email, password)
    except requests.RequestException as exc:
        logger.warning("Setup: the owner was not signed in: %s", type(exc).__name__)
        session = None
    if not session:
        raise SetupUnavailableError(
            "Your account is ready, but signing in did not work. "
            "Please reload this page and sign in."
        )
    return session


def _attempt_auto_login(
    email: str, password: str
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Best-effort auto-login immediately after first-run owner creation."""
    try:
        login_success, login_result = _auth_mod.auth_manager.authenticate_parent(
            email, password
        )
        session_data = login_result if login_success else None
        token = (
            login_result.get("session_token")
            if login_success and isinstance(login_result, dict)
            else None
        )
        return session_data, token
    except DB_ERRORS as exc:
        logger.warning("Setup: auto-login DB error (non-fatal): %s", exc)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("Setup: auto-login failed (non-fatal): %s", exc)
    return None, None


def _create_local_owner(email: str, password: str) -> str:
    """Make the owner here alone. Returns the account's id."""
    try:
        success, result = _auth_mod.auth_manager.create_parent_account(
            username=email,
            password=password,
            email=email,
            role="admin",
            only_as_first=True,
        )
    except DB_ERRORS as exc:
        logger.error("Database error during setup account creation: %s", exc)
        raise SetupUnavailableError("Service temporarily unavailable") from exc
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception("Unexpected error during setup account creation: %s", exc)
        raise SetupInternalError("Failed to create account. Please try again.") from exc

    if not success:
        # Somebody else may have finished in the meantime.
        ensure_setup_allowed()
        raise SetupValidationError(str(result))

    return str(result)


def execute_first_run_setup(
    *,
    email: str,
    password: str,
    verify_password: str,
    child_name: Optional[str] = None,
    child_age: Optional[int] = None,
    child_grade_level: Optional[str] = None,
    sign_in_owner: Callable[[str, str], Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Execute the initial owner setup workflow and return the response payload.

    The owner is one account for the chat page and the dashboards. ``sign_in_owner``
    signs in with it here (api/routes/admin/auth.py).
    """
    ensure_setup_allowed()

    if password != verify_password:
        raise SetupValidationError("Passwords do not match")

    session_data = _create_chat_page_owner(email, password, sign_in_owner)
    if session_data:
        user_id = session_data["parent_id"]
        token = session_data["session_token"]
    else:
        user_id = _create_local_owner(email, password)
        session_data, token = _attempt_auto_login(email, password)

    child_profile, coppa_consent_required = _create_optional_child_profile(
        user_id=user_id,
        child_name=child_name,
        child_age=child_age,
        child_grade_level=child_grade_level,
    )

    message = "Welcome to snflwr.ai! Your account is ready."
    if coppa_consent_required:
        message += (
            " Your child is under 13, so a parental consent verification is required "
            "before their profile can be created (COPPA compliance). "
            "Please complete the consent workflow from your dashboard."
        )

    return {
        "status": "success",
        "user_id": user_id,
        "session": session_data,
        "token": token,
        "child_profile": child_profile,
        "coppa_consent_required": coppa_consent_required,
        "message": message,
    }
