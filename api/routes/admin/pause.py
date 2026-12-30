"""Pause the tutor for all students (core/pause.py). Safety checks and alerts go on."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from core import pause
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS

from ._common import AuthSession, BaseModel, _pkg, logger, require_admin

router = APIRouter()


class PauseSwitch(BaseModel):
    paused: bool


def _unavailable(error: Exception) -> HTTPException:
    logger.error("The pause could not be read or set (%s)", type(error).__name__)
    return HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.get("/pause")
def get_pause(session: AuthSession = Depends(require_admin)):
    """Since when the tutor is paused, or None."""
    try:
        return {"since": pause.since(db_manager)}
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.put("/pause")
def switch_pause(request: PauseSwitch, session: AuthSession = Depends(require_admin)):
    """Pause the tutor for all students, or open it again."""
    try:
        if request.paused:
            pause.start(db_manager)
        else:
            pause.end(db_manager)
        _pkg().audit_log(
            "update", "tutor", "paused" if request.paused else "opened", session
        )
        return {"since": pause.since(db_manager)}
    except DB_ERRORS as e:
        raise _unavailable(e) from e
