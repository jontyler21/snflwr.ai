"""The chat login of one child, for the parent dashboard and the admin page.

Making a login needs an administrator of the chat page (Open WebUI). A parent is
not one, so the work is done with the owner's sign-in. That is only right for
parents whom the owner added: where anyone can register, a child could register
as a parent and make a login of their own.
"""

import requests  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, Response

from api.middleware.auth import VerifyProfileAccess, audit_log, is_genuine_admin
from api.routes.admin import _common
from api.routes.profiles import check_profile_rate_limit
from config import system_config
from core import child_login
from core.authentication import AuthSession, auth_manager
from core.profile_manager import ProfileManager
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

router = APIRouter()


def _refuse(detail: str) -> HTTPException:
    """The dashboard shows ``detail`` to the parent, so it says what to do."""
    return HTTPException(status_code=409, detail=detail)


def _administrator_token(session: AuthSession, child_name: str) -> str:
    if not is_genuine_admin(session) and system_config.PARENT_REGISTRATION_ENABLED:
        raise _refuse(
            f"Ask the person who runs snflwr.ai to make {child_name}'s chat login. "
            "They can do it on the admin page, under Students."
        )
    token = _common._owui_admin_token(session)
    if not token:
        raise _refuse(
            "The person who runs snflwr.ai has to sign in to the admin page once: "
            f"{system_config.BASE_URL.rstrip('/')}/admin. After that, make "
            f"{child_name}'s chat login here."
        )
    return token


def _chat_account(user_id: str, token: str) -> dict:
    """The child's account on the chat page, or {} when it is no longer there."""
    response = requests.get(
        f"{_owui_url()}/api/v1/users/{user_id}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    if response.status_code in (400, 404):
        return {}
    response.raise_for_status()
    return response.json()


def _owui_url() -> str:
    return system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")


def _reset_password(account: dict, token: str) -> str:
    if account.get("role") == "admin":
        raise _refuse(
            "This profile belongs to an administrator of the chat page. Change "
            "that password on the chat page, under Settings, Account."
        )
    password = child_login.new_password()
    requests.post(
        f"{_owui_url()}/api/v1/users/{account['id']}/update",
        json={"password": password},
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    ).raise_for_status()
    return password


def _create_and_link(profile_id: str, name: str, old_id: str, token: str) -> tuple:
    user_id, email, password, error = child_login.create_login(
        lambda email, password: _common._owui_create_user(
            _owui_url(), token, name, email, password, adopt_existing=False
        ),
        name,
    )
    if not user_id:
        logger.error(f"Chat login was not created: {sanitize_log_value(error)}")
        raise HTTPException(
            status_code=503,
            detail="The chat page did not accept the new login. Wait a minute and "
            "try again.",
        )
    linked = 0
    try:
        # Only if nobody linked another account meanwhile: a login that no
        # profile knows about could not chat and would never be deleted.
        linked = auth_manager.db.execute_write(
            "UPDATE child_profiles SET owui_user_id = ? "
            "WHERE profile_id = ? AND COALESCE(owui_user_id, '') = ?",
            (user_id, profile_id, old_id),
        )
    finally:
        if not linked:
            _common._owui_delete_user(_owui_url(), token, user_id)
    if not linked:
        raise _refuse(f"{name}'s chat login was changed just now. Try again.")
    return email, password


@router.post("/{profile_id}/chat-login")
def issue_chat_login(
    profile_id: str,
    response: Response,
    session: AuthSession = Depends(VerifyProfileAccess),
    rate_limit_info: dict = Depends(check_profile_rate_limit),
):
    """Make the child's chat login, or give an existing one a new password.

    The password is returned once and stored nowhere in snflwr.ai. A new password
    signs the child out on every device.

    [LOCKED] SECURED: Parents only for their own children, admins for anyone
    """
    response.headers["Cache-Control"] = "no-store"
    try:
        profile = ProfileManager(auth_manager.db).get_profile(profile_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")
        if not profile.is_active:
            raise _refuse(f"Reactivate {profile.name}'s profile first.")

        token = _administrator_token(session, profile.name)
        row = auth_manager.db.execute_query(
            "SELECT owui_user_id FROM child_profiles WHERE profile_id = ?",
            (profile_id,),
        )[0]
        old_id = row["owui_user_id"] or ""
        account = _chat_account(old_id, token) if old_id else {}
        if account:
            email, password = account["email"], _reset_password(account, token)
        else:
            email, password = _create_and_link(profile_id, profile.name, old_id, token)

        audit_log("update" if account else "create", "chat_login", profile_id, session)
        return {
            "created": not account,
            "sign_in_name": email,
            "password": password,
            **child_login.chat_addresses(),
        }
    except HTTPException:
        raise
    except requests.RequestException as e:
        logger.error(f"Chat login: Open WebUI did not do as asked: {e}")
        raise HTTPException(
            status_code=503,
            detail="The chat page is not answering. Wait a minute and try again.",
        )
    except DB_ERRORS as e:
        logger.error(f"Database error making a chat login: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
