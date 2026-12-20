"""Admin endpoints for checking application & dependency update status.

Exposes read-only / check-only endpoints (no arbitrary in-process pip installs
from HTTP requests, keeping production containers immutable and safe):
- ``GET  /api/admin/updates/status`` — cached (15m) release, lockfile sync, and package status
- ``POST /api/admin/updates/check``  — force a fresh check against PyPI, npm, and GitHub Releases
"""

from __future__ import annotations

import asyncio
import importlib

from fastapi import APIRouter, Depends, HTTPException, Query

from core import updater as _updater_mod

from ._common import AuthSession, logger, require_admin

router = APIRouter()

_UPGRADE_COMMANDS = {
    "check": "python scripts/update_packages.py --check",
    "apply": "python scripts/update_packages.py --apply --verify",
    "owui": "scripts/guarded_upgrade.sh owui",
    "ollama": "scripts/guarded_upgrade.sh ollama",
}


def _pkg():
    return importlib.import_module("api.routes.admin")


@router.get("/updates/status")
async def get_updates_status(
    refresh: bool = Query(default=False),
    offline: bool = Query(default=False),
    session: AuthSession = Depends(require_admin),
):
    """Return current app version, lockfile sync state, and available package updates."""
    try:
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
