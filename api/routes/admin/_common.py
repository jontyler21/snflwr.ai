"""
Shared building blocks for the admin routes package.

This module holds the imports, Pydantic request/response models, module-level
rate limiter, shared OWUI helpers and the ``_to_dict`` utility used across the
admin route submodules.

IMPORTANT — patchability contract:
The test suite patches names on the ``api.routes.admin`` package namespace
(e.g. ``patch("api.routes.admin.DatabaseManager")``). For those patches to take
effect inside running handlers and helpers, runtime symbol lookups go through
the package module object (``_pkg``) rather than capturing the name at import
time. ``api/routes/admin/__init__.py`` re-exports every symbol the tests patch,
so ``_pkg.DatabaseManager`` etc. resolve to the (possibly patched) attribute.
"""

import asyncio
import importlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from api.middleware.auth import audit_log, require_admin
from api.middleware.csrf_protection import set_csrf_cookie
from config import system_config
from core import chat_page_copy, chat_page_token, child_login
from core.age_verification import AgeVerificationManager
from core.authentication import (
    NOT_A_CHILDS_ACCOUNT,
    AuthSession,
    auth_manager,
    hash_session_token,
)
from core.chat_admin import has_no_accounts
from core.contact_address import ADDRESS_NOT_ALLOWED_ADMIN, is_contact_address
from core.coppa_gate import AGE_OF_CONSENT
from core.email_crypto import get_email_crypto
from storage.database import DatabaseManager
from storage.db_adapters import DB_ERRORS
from storage.encryption import encryption_manager
from utils.logger import get_logger, sanitize_log_value
from utils.rate_limiter import RateLimiter

logger = get_logger(__name__)


def _pkg():
    """Return the ``api.routes.admin`` package module for call-time symbol lookup.

    Using the package namespace (rather than the locally-imported name) means
    ``unittest.mock.patch("api.routes.admin.X")`` is honored inside handlers.
    """
    return importlib.import_module("api.routes.admin")


def _get_owui_token(session: "AuthSession") -> str:
    """Retrieve the Open WebUI JWT for this admin session.

    Checks the in-memory/Redis session cache first (fast path), then falls back
    to the DB-persisted token (survives server restarts / uvicorn --reload).
    """
    cached = _pkg().auth_manager._get_session_from_cache(session.session_token)
    token = (cached or {}).get("owui_token", "")
    if token:
        return token

    # Cache miss (e.g., server restarted) — read from the DB.
    try:
        db = _pkg().DatabaseManager()
        rows = db.execute_query(
            "SELECT owui_token FROM accounts WHERE parent_id = ?",
            (session.user_id,),
        )
        if rows:
            return chat_page_token.from_storage(rows[0]["owui_token"])
        return ""
    except Exception as e:
        logger.warning(f"Failed to retrieve owui_token from DB: {e}")
        return ""


def _owui_admin_token(session: "AuthSession") -> str:
    """An Open WebUI administrator token that works now, or "" if there is none.

    A parent has no administrator token, and the owner's own session has none
    either when they signed in with a snflwr.ai password. The token that Open
    WebUI gave an administrator at their last admin sign-in is used instead,
    but never a child's.
    The caller decides whether this session may have such work done for it.

    Raises ``requests.RequestException`` when Open WebUI does not answer.
    """
    import requests as http_client  # type: ignore[import-untyped]

    rows = (
        _pkg()
        .DatabaseManager()
        .execute_query(
            "SELECT owui_token FROM accounts WHERE role = 'admin' AND is_active = TRUE "
            "AND owui_token IS NOT NULL AND owui_token != '' AND "
            f"{NOT_A_CHILDS_ACCOUNT.format(account='accounts.parent_id')} "
            "ORDER BY last_login DESC"
        )
    )
    own = _pkg()._get_owui_token(session)
    stored = [chat_page_token.from_storage(_to_dict(row)["owui_token"]) for row in rows]
    for token in dict.fromkeys(t for t in [own, *stored] if t):
        resp = http_client.get(
            f"{system_config.OPEN_WEBUI_INTERNAL_URL.rstrip('/')}/api/v1/auths/",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        if resp.status_code == 200 and resp.json().get("role") == "admin":
            return token
    return ""


def _require_chat_administrator(session: "AuthSession") -> str:
    """The token to add children with. Refuses until an adult runs the chat page,
    because the first account made there becomes its administrator."""
    import requests as http_client  # type: ignore[import-untyped]

    try:
        token = _pkg()._owui_admin_token(session)
        if token:
            return token
        unclaimed = has_no_accounts(system_config.OPEN_WEBUI_INTERNAL_URL)
    except http_client.RequestException as e:
        logger.error(f"Open WebUI did not answer, so no child was added: {e}")
        raise HTTPException(
            status_code=503,
            detail="The chat page is not answering, so nobody was added. Wait a "
            "minute and try again.",
        ) from e
    if unclaimed:
        detail = (
            "Nobody was added, because the chat page has no administrator yet. At "
            "a school, run scripts/bootstrap_admin.py with your email and password. "
            "At home, run ./deploy.sh. Then sign in here again."
        )
    else:
        detail = (
            "Nobody was added, because you are not signed in to the chat page. Sign "
            "out, then sign in here with the email and password of the chat page's "
            "administrator."
        )
    raise HTTPException(status_code=409, detail=detail)


def _refuse_to_leave_chat_logins(
    db, session: "AuthSession", profile_ids: List[str]
) -> None:
    """Call before deleting these children. Raises a 409 if a login would stay.

    One of them may be an administrator of the chat page. Open WebUI can refuse to
    delete that account, and without the profile nothing would show any more that it
    is a child's.
    """
    import requests as http_client  # type: ignore[import-untyped]

    rows = (
        db.execute_query(
            "SELECT owui_user_id FROM child_profiles WHERE owui_user_id IS NOT NULL "
            f"AND owui_user_id <> parent_id AND profile_id IN ({','.join('?' * len(profile_ids))})",
            tuple(profile_ids),
        )
        if profile_ids
        else []
    )
    linked = {_to_dict(row)["owui_user_id"] for row in rows}
    if not linked:
        return
    try:
        token = _pkg()._owui_admin_token(session)
        users = []
        if token:
            resp = http_client.get(
                f"{system_config.OPEN_WEBUI_INTERNAL_URL.rstrip('/')}/api/v1/users/all",
                headers={"Authorization": f"Bearer {token}"},
                timeout=10,
            )
            resp.raise_for_status()
            users = resp.json()["users"]
    except (http_client.RequestException, ValueError, KeyError, TypeError) as e:
        # Deleting a child's data must not wait for the chat page.
        logger.warning(f"Could not check the chat page before a deletion: {e}")
        return
    if not token:
        raise HTTPException(
            status_code=409,
            detail="Nothing was deleted, because you are not signed in to the chat "
            "page and the student's login there would stay. Sign out, then sign in "
            "here with the email and password of the chat page's administrator.",
        )
    if any(u["id"] in linked and u["role"] == "admin" for u in users):
        raise HTTPException(
            status_code=409,
            detail="Nothing was deleted, because a student is an administrator of "
            'the chat page. First follow "If a student became an administrator" in '
            "docs/guides/ADMIN_BOOTSTRAP.md.",
        )


def _owui_find_user_by_email(open_webui_url: str, owui_token: str, email: str):
    """Look up an existing OWU user by email. Returns (user_dict, error) tuple."""
    import requests as http_client  # type: ignore[import-untyped]

    from utils.logger import get_logger as _get_logger

    _log = _get_logger(__name__)
    headers = {"Authorization": f"Bearer {owui_token}"}
    try:
        resp = http_client.get(
            f"{open_webui_url}/api/v1/users/all",
            headers=headers,
            timeout=10,
        )
        if resp.status_code == 200:
            users = resp.json()
            for u in users if isinstance(users, list) else users.get("users", []):
                if u.get("email", "").lower() == email.lower():
                    return u, None
            return None, "User not found"
        return None, f"OWU users list error ({resp.status_code})"
    except Exception:
        _log.exception("Unexpected error looking up OWU user by email")
        return None, "An internal error occurred"


def _owui_activate_user(
    open_webui_url: str, owui_token: str, user: dict, password: Optional[str] = None
):
    """Set an existing OWU user's role to 'user' (activates pending accounts).

    With ``password``, the account gets that password as well.
    """
    import requests as http_client  # type: ignore[import-untyped]

    headers = {"Authorization": f"Bearer {owui_token}"}
    user_id = user.get("id", "")
    changes = {
        "role": "user",
        "name": user.get("name", ""),
        "email": user.get("email", ""),
        "profile_image_url": user.get("profile_image_url", "/user.png"),
    }
    if password:
        changes["password"] = password
    try:
        resp = http_client.post(
            f"{open_webui_url}/api/v1/users/{user_id}/update",
            json=changes,
            headers=headers,
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def _owui_delete_user(open_webui_url: str, owui_token: str, owui_user_id: str) -> bool:
    """Delete an OWU user account. Best-effort — errors are logged, not raised.

    Returns True only when Open WebUI confirmed the deletion, so callers that
    MUST finish a deletion (COPPA consent revocation) can escalate otherwise."""
    import requests as http_client  # type: ignore[import-untyped]

    from utils.logger import get_logger as _get_logger

    _log = _get_logger(__name__)
    if not owui_user_id or not owui_token:
        return False
    headers = {"Authorization": f"Bearer {owui_token}"}
    try:
        resp = http_client.delete(
            f"{open_webui_url}/api/v1/users/{owui_user_id}",
            headers=headers,
            timeout=10,
        )
        if resp.status_code not in (200, 204):
            _log.warning(
                f"OWU delete user {owui_user_id!r} returned {resp.status_code}"
            )
            return False
        return True
    except Exception as e:
        _log.warning(f"OWU delete user {owui_user_id!r} failed: {e}")
        return False


# How long a request waits for the chat page. It must not hang while the chat page is
# down, or while an account holds years of chats.
_CHAT_DELETION_SECONDS = 10.0


async def _delete_chat_accounts(db, owui_user_ids: List[str]) -> bool:
    """Delete accounts of the chat page that core.chat_page_copy has written down.

    Returns whether all are gone. The rest is finished by the scheduled job, and the
    admin page shows it until then.
    """
    if not owui_user_ids:
        return True
    work = asyncio.create_task(
        asyncio.to_thread(chat_page_copy.finish_deletions, db, owui_user_ids)
    )
    try:
        return not await asyncio.wait_for(
            asyncio.shield(work), timeout=_CHAT_DELETION_SECONDS
        )
    except asyncio.TimeoutError:
        work.add_done_callback(_log_late_failure)
    except DB_ERRORS as e:
        logger.error(f"Could not follow up on deleted chat accounts: {e}")
    return False


def _log_late_failure(work: "asyncio.Task") -> None:
    if not work.cancelled() and work.exception():
        logger.error(f"Deleting chat accounts failed: {work.exception()}")


def _whose_login(owui_user_id: str) -> Optional[str]:
    """Why this chat account cannot become a new student's, or None if it can."""
    db = _pkg().DatabaseManager()
    if db.execute_query(
        "SELECT 1 FROM child_profiles WHERE owui_user_id = ?", (owui_user_id,)
    ):
        return (
            "This email already belongs to a student here. To give them a new "
            "password, use New Passwords on the Students page"
        )
    if db.execute_query("SELECT 1 FROM accounts WHERE parent_id = ?", (owui_user_id,)):
        return "This email belongs to an adult's account, so it cannot be a student's"
    return None


def _owui_create_user(
    open_webui_url: str,
    owui_token: str,
    name: str,
    email: str,
    password: str,
    adopt_existing: bool = True,
):
    """Create an ordinary Open WebUI user via the admin endpoint.

    Never through sign-up, which makes the first account the administrator.

    If the email is already registered and nobody here uses that account (e.g. it is
    left over from a failed attempt), the account is activated with the new password.
    With ``adopt_existing=False`` the error is ``child_login.NAME_TAKEN`` instead.
    Returns (owui_user_id, error_detail) tuple.
    """
    if not owui_token:
        return None, "Not signed in to Open WebUI as its administrator"
    if is_contact_address(email):
        return None, ADDRESS_NOT_ALLOWED_ADMIN

    import requests as http_client  # type: ignore[import-untyped]

    from utils.logger import get_logger as _get_logger

    _log = _get_logger(__name__)

    headers = {"Authorization": f"Bearer {owui_token}"}

    try:
        resp = http_client.post(
            f"{open_webui_url}/api/v1/auths/add",
            json={"name": name, "email": email, "password": password, "role": "user"},
            headers=headers,
            timeout=10,
        )
        _log.info(f"OWU create user response: {resp.status_code}")
        if resp.status_code == 200:
            user = resp.json()
            if user.get("role") == "user":
                return user.get("id"), None
            # Whatever the reason, a child must not keep it.
            _log.error(
                f"OWU gave new user {user.get('id')!r} the role {user.get('role')!r}"
            )
            removed = _pkg()._owui_delete_user(
                open_webui_url, owui_token, user.get("id")
            ) or _pkg()._owui_activate_user(open_webui_url, owui_token, user)
            error = (
                "The chat page did not make this an ordinary user, so nobody was added"
            )
            if not removed:
                error += f". REMOVE {email} there now, under Admin Panel, Users"
            return None, error

        # If email already exists, find and activate the existing account.
        if resp.status_code == 400:
            try:
                detail = resp.json().get("detail", "")
            except Exception:
                detail = ""
            if (
                "already" in detail.lower()
                or "registered" in detail.lower()
                or "taken" in detail.lower()
            ):
                if not adopt_existing:
                    return None, child_login.NAME_TAKEN
                _log.info(
                    f"OWU email {sanitize_log_value(email)!r} already exists — activating existing account"
                )
                existing, err = _pkg()._owui_find_user_by_email(
                    open_webui_url, owui_token, email
                )
                if existing and existing.get("role") == "admin":
                    return None, (
                        "This email belongs to an administrator of the chat page, "
                        "so it cannot be a student's"
                    )
                if existing:
                    in_use = _whose_login(existing.get("id", ""))
                    if in_use:
                        return None, in_use
                    if _pkg()._owui_activate_user(
                        open_webui_url, owui_token, existing, password
                    ):
                        return existing.get("id"), None
                    return None, "The login already on the chat page was not activated"
                return (
                    None,
                    f"Email already registered in Open WebUI and could not retrieve user: {err}",
                )

        detail = "Unknown error"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        _log.warning(f"OWU create user failed: {resp.status_code} {detail}")
        return None, f"Open WebUI error ({resp.status_code}): {detail}"
    except http_client.exceptions.ConnectionError:
        return None, "Open WebUI unreachable"
    except http_client.exceptions.Timeout:
        return None, "Open WebUI signup timed out"


# Allowed columns for dynamic UPDATE queries (defense in depth).
# Only these column names may appear in SET clauses built at runtime.
_ACCOUNT_UPDATE_COLUMNS = frozenset(
    {
        "name",
        "email_hash",
        "encrypted_email",
        "email_verified",
        "is_active",
    }
)
_PROFILE_UPDATE_COLUMNS = frozenset(
    {
        "name",
        "encrypted_name",
        "name_hash",
        "age",
        "grade_level",
        "grade",
        "daily_time_limit_minutes",
        "is_active",
    }
)


def _to_dict(row):
    """Convert sqlite3.Row or dict-like row to a plain dict for safe .get() access"""
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except (TypeError, ValueError):
        return {k: row[k] for k in row.keys()}


# ============================================================================
# Pydantic request / response models
# ============================================================================


class AdminSyncRequest(BaseModel):
    """Request to sync admin from Open WebUI"""

    admin_id: str  # Open WebUI user ID
    email: str  # Email from Open WebUI (already validated)


class AdminResponse(BaseModel):
    """Admin information response"""

    admin_id: str
    email: str
    role: str
    created_at: str
    is_active: bool


class AdminLoginRequest(BaseModel):
    """Admin login request — proxied through Open WebUI auth"""

    email: str
    password: str


class UpdateAccountRequest(BaseModel):
    """Request to update a parent account"""

    name: Optional[str] = None
    email: Optional[str] = None
    is_active: Optional[bool] = None


class UpdateProfileAdminRequest(BaseModel):
    """Admin-level request to update a child profile"""

    name: Optional[str] = None
    age: Optional[int] = None
    grade_level: Optional[str] = None
    daily_time_limit_minutes: Optional[int] = None
    is_active: Optional[bool] = None


class CreateAccountRequest(BaseModel):
    """Request to create a parent account from admin dashboard"""

    name: str
    email: str
    password: str


class CreateProfileRequest(BaseModel):
    """Request to create a child profile from admin dashboard"""

    parent_id: str
    name: str
    age: int
    grade_level: str
    daily_time_limit_minutes: Optional[int] = 120
    email: Optional[str] = None  # For Open WebUI login
    password: Optional[str] = None  # For Open WebUI login


class StudentImportRecord(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    age: int = Field(..., ge=5, le=18)
    grade_level: str = Field(..., min_length=1, max_length=20)


class BulkImportRequest(BaseModel):
    # Refuses the single password for everybody that older versions asked for.
    model_config = ConfigDict(extra="forbid")

    students: List[StudentImportRecord] = Field(..., min_length=1, max_length=500)
    # For students under 13 the school consents in place of the parents. The record has to
    # show which school did, and who said so.
    accept_institutional_coppa: bool = False
    school_name: Optional[str] = Field(None, max_length=200)
    consent_given_by: Optional[str] = Field(None, max_length=200)

    @field_validator("school_name", "consent_given_by")
    @classmethod
    def _one_line(cls, value: Optional[str]) -> Optional[str]:
        return " ".join(value.split()) or None if value else None

    @model_validator(mode="after")
    def _consent_names_the_school(self) -> "BulkImportRequest":
        if (
            self.accept_institutional_coppa
            and any(s.age < AGE_OF_CONSENT for s in self.students)
            and not (self.school_name and self.consent_given_by)
        ):
            raise ValueError(
                "To consent for students under 13, give school_name and "
                "consent_given_by (the full name and job title of whoever consents "
                "for the school)"
            )
        return self


class SchoolConsentRenewal(BaseModel):
    """The school consents again, after the notice to parents changed."""

    model_config = ConfigDict(extra="forbid")

    accept_institutional_coppa: Literal[True]
    school_name: str = Field(..., max_length=200)
    consent_given_by: str = Field(..., max_length=200)

    @field_validator("school_name", "consent_given_by")
    @classmethod
    def _one_line(cls, value: str) -> str:
        line = " ".join(value.split())
        if not line:
            raise ValueError("must not be empty")
        return line


class NewPasswordsRequest(BaseModel):
    profile_ids: List[str] = Field(..., min_length=1, max_length=500)


class FalsePositiveReview(BaseModel):
    reviewed_by: str
