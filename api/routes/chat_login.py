"""Children's chat logins, for the parent dashboard and the admin page.

Making a login needs an administrator of the chat page (Open WebUI). A parent is
not one, so the work is done with the owner's sign-in. That is only right for
parents whom the owner added: where anyone can register, a child could register
as a parent and make a login of their own.

A password is returned once, to be written down or handed out. snflwr.ai neither
stores nor logs it.
"""

from typing import Optional

import requests  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, Response

from api.middleware.auth import (
    VerifyProfileAccess,
    audit_log,
    is_genuine_admin,
    require_admin,
)
from api.routes.admin import _common
from api.routes.profiles import check_profile_rate_limit
from config import system_config
from core import child_login
from core.authentication import AuthSession, auth_manager
from core.chat_page_access import ChatPageUnavailable
from core.coppa_gate import needs_consent
from core.profile_manager import ChildProfile, ProfileManager
from storage.db_adapters import DB_ERRORS
from utils.cache import forget_child_profile
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

router = APIRouter()
admin_router = APIRouter()

_NOT_ANSWERING = "The chat page is not answering. Wait a minute and try again."
_OLDEST_ACCOUNT = (
    "This is the oldest account of the chat page, which lets nobody else change it. "
    "An adult's account has to become the oldest first. "
    'docs/guides/ADMIN_BOOTSTRAP.md says how, under "A student has the oldest account".'
)


def _refuse(detail: str) -> HTTPException:
    """The dashboard shows ``detail`` to the parent, so it says what to do."""
    return HTTPException(status_code=409, detail=detail)


def _administrator_token(session: AuthSession, child_name: str) -> str:
    if not is_genuine_admin(session) and system_config.PARENT_REGISTRATION_ENABLED:
        raise _refuse(
            f"Ask the person who runs snflwr.ai to make {child_name}'s chat login. "
            "They can do it on the admin page, under Students."
        )
    token = _common._owui_admin_token()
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


def _set_password(user_id: str, password: str, token: str) -> None:
    response = requests.post(
        f"{_owui_url()}/api/v1/users/{user_id}/update",
        json={"password": password},
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    # A sign-in that is no longer good gets 401. This is only for the oldest account.
    if response.status_code == 403:
        raise _refuse(_OLDEST_ACCOUNT)
    response.raise_for_status()


def _ends_sign_ins(account: dict, password: str, token: str) -> bool:
    """Whether setting a password ends the child's sign-ins on the chat page.

    Open WebUI does that only when it has Redis, and without it answers the same.
    So sign in, set the password once more, and see whether that sign-in ended.
    """
    try:
        signed_in = requests.post(
            f"{_owui_url()}/api/v1/auths/signin",
            json={"email": account["email"], "password": password},
            timeout=10,
        )
        signed_in.raise_for_status()
        child = {"Authorization": f"Bearer {signed_in.json()['token']}"}
        _set_password(account["id"], password, token)
        after = requests.get(f"{_owui_url()}/api/v1/auths/", headers=child, timeout=10)
        return after.status_code == 401
    except (requests.RequestException, KeyError, ValueError) as e:
        # The new password is set. Only the promise about old sign-ins is lost.
        logger.warning(f"Could not check that old chat sign-ins ended: {type(e)}")
        return False


def _reset_password(account: dict, token: str, ends_sign_ins: Optional[bool]) -> tuple:
    """Returns the new password and whether every device was signed out.

    ``ends_sign_ins`` is the answer for another child, if it is known already.
    """
    if account.get("role") == "admin":
        raise _refuse(
            "This profile belongs to an administrator of the chat page. Change "
            "that password on the chat page, under Settings, Account."
        )
    password = child_login.new_password()
    _set_password(account["id"], password, token)
    if ends_sign_ins is None:
        ends_sign_ins = _ends_sign_ins(account, password, token)
    return password, ends_sign_ins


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
    forget_child_profile(profile_id)
    return email, password


def _issue_login(
    profile: ChildProfile,
    token: str,
    session: AuthSession,
    ends_sign_ins: Optional[bool] = None,
) -> dict:
    """Make the child's login, or give the one they have a new password.

    Not before consent: the chat page saves what a child writes, also when the tutor
    doesn't answer. core/closed_logins.py closes logins that exist already.
    """
    # Not from ``profile``, which can be two minutes old.
    row = auth_manager.db.execute_query(
        "SELECT owui_user_id, age, coppa_verified FROM child_profiles "
        "WHERE profile_id = ?",
        (profile.profile_id,),
    )[0]
    if needs_consent(row["age"], row["coppa_verified"]):
        raise _refuse(
            f"{profile.name} is under 13, so a parent has to confirm consent first. "
            "After that, the chat login can be made here."
        )
    old_id = row["owui_user_id"] or ""
    account = _chat_account(old_id, token) if old_id else {}
    signed_out = None
    if account:
        email = account["email"]
        password, signed_out = _reset_password(account, token, ends_sign_ins)
    else:
        email, password = _create_and_link(
            profile.profile_id, profile.name, old_id, token
        )
    audit_log(
        "update" if account else "create", "chat_login", profile.profile_id, session
    )
    return {
        "created": not account,
        "sign_in_name": email,
        "password": password,
        "signed_out": signed_out,
    }


@router.post("/{profile_id}/chat-login")
def issue_chat_login(
    profile_id: str,
    response: Response,
    session: AuthSession = Depends(VerifyProfileAccess),
    rate_limit_info: dict = Depends(check_profile_rate_limit),
):
    """Make the child's chat login, or give an existing one a new password.

    The password is returned once and stored nowhere in snflwr.ai. ``signed_out``
    says whether a new password also signed the child out on every device; it is
    null for a new login.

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
        return {
            **_issue_login(profile, token, session),
            **child_login.chat_addresses(),
        }
    except HTTPException:
        raise
    except (requests.RequestException, ChatPageUnavailable) as e:
        logger.error(f"Chat login: Open WebUI did not do as asked: {e}")
        raise HTTPException(status_code=503, detail=_NOT_ANSWERING)
    except DB_ERRORS as e:
        logger.error(f"Database error making a chat login: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")


@admin_router.post("/students/passwords")
def issue_new_passwords(
    request: _common.NewPasswordsRequest,
    response: Response,
    session: AuthSession = Depends(require_admin),
):
    """Give each of these students a new chat password of their own.

    A student without a login gets one. Whatever happens to one student, the answer
    lists the passwords that the others got, because they are saved nowhere else.
    Deactivated students are included: whoever knows a password can read the chats.
    """
    response.headers["Cache-Control"] = "no-store"
    try:
        token = _common._owui_admin_token()
    except (requests.RequestException, ChatPageUnavailable) as e:
        logger.error(f"New passwords: Open WebUI did not answer: {e}")
        raise HTTPException(status_code=503, detail=_NOT_ANSWERING) from e
    if not token:
        raise _refuse(
            "No password was changed, because you are not signed in to the chat page. "
            "Sign out, then sign in here with the email and password of the chat "
            "page's administrator."
        )

    profiles = ProfileManager(auth_manager.db)
    logins: list = []
    failed: list = []
    answering = True
    ends_sign_ins = None
    for profile_id in dict.fromkeys(request.profile_ids):
        student = {"profile_id": profile_id, "name": ""}
        try:
            profile = profiles.get_profile(profile_id)
            if not profile:
                raise HTTPException(status_code=404, detail="Student not found.")
            student["name"] = profile.name
            if not answering:
                raise HTTPException(status_code=503, detail=_NOT_ANSWERING)
            login = _issue_login(profile, token, session, ends_sign_ins)
        except HTTPException as e:
            failed.append({**student, "error": e.detail})
        except requests.RequestException as e:
            logger.error(f"New password for {profile_id}: Open WebUI failed: {e}")
            failed.append({**student, "error": _NOT_ANSWERING})
            # An error about one account says nothing about the next one.
            answering = isinstance(e, requests.HTTPError)
        except DB_ERRORS as e:
            logger.error(f"New password for {profile_id}: database error: {e}")
            failed.append({**student, "error": "The database is not answering."})
        else:
            if login["signed_out"] is not None:
                ends_sign_ins = login["signed_out"]
            logins.append({**student, "grade_level": profile.grade, **login})
    return {"logins": logins, "failed": failed, **child_login.chat_addresses()}
