"""Admin endpoints for checking application & dependency update status.

Exposes read-only / check-only endpoints (no arbitrary in-process pip installs
from HTTP requests, keeping production containers immutable and safe):
- ``GET  /api/admin/updates/status`` — cached (15m) release, lockfile sync, and package status
- ``POST /api/admin/updates/check``  — force a fresh check against PyPI, npm, and GitHub Releases
- ``GET  /api/admin/updates/notice`` — is a newer snflwr.ai out? Asks nobody (core/release_notice.py)
- ``PUT  /api/admin/updates/notice`` — switch the daily check on or off
"""

from __future__ import annotations

import asyncio
import importlib

from fastapi import APIRouter, Depends, HTTPException, Query

from core import release_notice
from core import updater as _updater_mod
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS

from ._common import AuthSession, BaseModel, logger, require_admin

router = APIRouter()

_UPGRADE_COMMANDS = {
    "check": "python scripts/update_packages.py --check",
    "apply": "python scripts/update_packages.py --apply --verify",
    "owui": "scripts/guarded_upgrade.sh owui",
    "ollama": "scripts/guarded_upgrade.sh ollama",
}


def _pkg():
    return importlib.import_module("api.routes.admin")


class UpdateCheckSwitch(BaseModel):
    on: bool


def _notice() -> dict:
    notice = release_notice.current(db_manager)
    return {
        "on": release_notice.is_on(db_manager),
        "may_be_switched": release_notice.may_be_switched(),
        "checked_at": release_notice.checked_at(db_manager),
        "newer": notice.as_dict() if notice else None,
    }


def _unavailable(error: Exception) -> HTTPException:
    logger.error("The update notice could not be read (%s)", type(error).__name__)
    return HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.get("/updates/notice")
def get_update_notice(session: AuthSession = Depends(require_admin)):
    """Is there a newer version, as far as the last daily check knows?"""
    try:
        return _notice()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.put("/updates/notice")
def switch_update_check(
    request: UpdateCheckSwitch, session: AuthSession = Depends(require_admin)
):
    """Switch the daily check on or off for this install."""
    if not release_notice.may_be_switched():
        raise HTTPException(
            status_code=409,
            detail="UPDATE_CHECK_ENABLED is false in the settings file.",
        )
    try:
        release_notice.switch(db_manager, request.on)
        _pkg().audit_log(
            "update", "system_updates", "on" if request.on else "off", session
        )
        return _notice()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.get("/updates/status")
async def get_updates_status(
    refresh: bool = Query(default=False),
    offline: bool = Query(default=False),
    session: AuthSession = Depends(require_admin),
):
    """Return current app version, lockfile sync state, and available package updates.

    With the daily check switched off, opening the page asks nobody either. Only the
    button does.
    """
    try:
        offline = offline or not await asyncio.to_thread(
            release_notice.is_on, db_manager
        )
        report = await asyncio.to_thread(
            _updater_mod.get_cached_update_report,
            force_refresh=refresh,
            check_network=not offline,
        )
        _pkg().audit_log("read", "system_updates", "status", session)
        return {**report, "commands": _UPGRADE_COMMANDS}
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception("Failed to check update status: %s", exc)
        raise HTTPException(
            status_code=500, detail="Could not retrieve update status"
        ) from exc


@router.post("/updates/check")
async def trigger_updates_check(
    session: AuthSession = Depends(require_admin),
):
    """Force a fresh check of GitHub Releases, PyPI, npm, and requirements.lock."""
    try:
        report = await asyncio.to_thread(
            _updater_mod.get_cached_update_report,
            force_refresh=True,
            check_network=True,
        )
        _pkg().audit_log("update", "system_updates", "check", session)
        return {**report, "commands": _UPGRADE_COMMANDS}
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.exception("Failed to refresh update status: %s", exc)
        raise HTTPException(
            status_code=500, detail="Could not refresh update status"
        ) from exc
