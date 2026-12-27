"""Root, favicon, internal profile lookup and first-run setup endpoints.

Extracted verbatim from ``api/server.py`` (behavior-preserving refactor) and
slimmed to delegate business logic to :mod:`core.system_setup`.
Registered on the app with no prefix, so the paths are unchanged:

    GET  /
    GET  /favicon.ico
    GET  /api/internal/profile-for-user/{user_id}
    GET  /api/system/setup-status
    POST /api/system/setup

Making the first account is rate limited by ``check_setup_rate_limit``. That
function (and its ``_setup_rate_limiter``) live in ``api.lifecycle`` and are
re-exported from ``api.server`` (still importable as
``api.server.check_setup_rate_limit``). Tests patch the limiter at its home
module: ``patch("api.lifecycle._setup_rate_limiter")``. To avoid an import
cycle at module load (``api.server`` imports this module to register the
router), the dependency is resolved lazily at request time via
:func:`_check_setup_rate_limit`.
"""

from datetime import datetime, timezone
from pathlib import Path as _Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from api import __version__
from api.middleware.csrf_protection import set_csrf_cookie
from api.routes.admin.auth import sign_in_owner
from config import system_config
from core.system_setup import (
    SetupAlreadyCompletedError,
    SetupInternalError,
    SetupUnavailableError,
    SetupValidationError,
    check_system_initialized,
    execute_first_run_setup,
    lookup_profile_for_owui_user,
    setup_needed,
    verify_internal_api_token,
)

router = APIRouter()


def _check_setup_rate_limit(request: Request):
    """Lazy proxy to ``check_setup_rate_limit`` (re-exported by ``api.server``).

    Deferring the import to call-time avoids a circular import (api.server
    imports this module) while still invoking the rate limiter that lives in
    ``api.lifecycle`` — so ``patch("api.lifecycle._setup_rate_limiter")``
    continues to take effect.
    """
    from api.server import (
        check_setup_rate_limit,
    )  # pylint: disable=import-outside-toplevel

    return check_setup_rate_limit(request)


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Serve the snflwr.ai favicon."""
    return FileResponse(
        str(_Path(__file__).parent.parent / "static" / "admin" / "icon.png"),
        media_type="image/png",
    )


@router.get("/api/internal/profile-for-user/{user_id}")
async def get_profile_for_user(user_id: str, authorization: str = Header(None)):
    """
    Internal endpoint: look up the active child profile for an Open WebUI user.

    Called by the Snflwr middleware running inside the Open WebUI container.
    Requires the internal API key for authentication.

    Returns {"profile_id": "..."} or {"profile_id": "no_profile_<user_id>"}.
    """
    if not verify_internal_api_token(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return {"profile_id": lookup_profile_for_owui_user(user_id)}


@router.get("/")
async def root():
    """Root endpoint"""
    return {
        "name": "snflwr.ai API",
        "version": __version__,
        "status": "running",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/api/system/setup-status")
def setup_status():
    """
    Check if the system has been set up (has at least one admin account).

    Not rate limited: the sign-in page asks at each opening, a school shares one
    address, and the answer is the same for everybody. Making the first account is.
    Used by the frontend to redirect to the setup wizard on first run.
    This endpoint requires no authentication.
    """
    return {
        "initialized": check_system_initialized(),
        "needs_setup": setup_needed(),
        "registration_open": system_config.PARENT_REGISTRATION_ENABLED,
    }


class SetupRequest(BaseModel):
    """Web setup wizard request — creates the first parent account and optional child profile."""

    email: str
    password: str
    verify_password: str
    child_name: Optional[str] = None
    child_age: Optional[int] = None
    child_grade_level: Optional[str] = None
    child_tier: str = "standard"
    child_model_role: str = "student"


@router.post("/api/system/setup")
def run_setup(
    request: SetupRequest,
    response: Response,
    _rate=Depends(_check_setup_rate_limit),
):
    """
    First-time web setup wizard.

    Creates the owner, on the chat page too, and (optionally) the first child profile.
    This endpoint only works when the system has zero accounts — it refuses to
    run once any account exists, preventing abuse.
    """
    try:
        payload = execute_first_run_setup(
            email=request.email,
            password=request.password,
            verify_password=request.verify_password,
            child_name=request.child_name,
            child_age=request.child_age,
            child_grade_level=request.child_grade_level,
            sign_in_owner=sign_in_owner,
        )
    except SetupAlreadyCompletedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SetupValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SetupUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SetupInternalError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    csrf_token = set_csrf_cookie(response) if payload.get("token") else None
    payload["csrf_token"] = csrf_token
    return payload
