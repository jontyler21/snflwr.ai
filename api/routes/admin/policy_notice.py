"""Tell parents that the privacy policy changes (core/policy_notice.py)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import Field

from config import system_config
from core import policy_notice
from core.email_service import email_service
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS

from ._common import AuthSession, BaseModel, _pkg, logger, require_admin

router = APIRouter()


class PolicyChange(BaseModel):
    what: str = Field(min_length=1, max_length=policy_notice.LONGEST)
    takes_effect: date


def _state() -> dict:
    today = datetime.now(timezone.utc).date()
    return {
        "changes": policy_notice.announced(db_manager),
        **policy_notice.reach(db_manager),
        "email_on": bool(email_service.enabled),
        "policy_url": (system_config.PRIVACY_POLICY_URL or "").strip() or None,
        "longest": policy_notice.LONGEST,
        "suggested_day": (today + timedelta(days=policy_notice.DAYS_AHEAD)).isoformat(),
    }


def _unavailable(error: Exception) -> HTTPException:
    logger.error("Notices about the policy failed (%s)", type(error).__name__)
    return HTTPException(status_code=503, detail="Service temporarily unavailable")


def _send() -> None:
    """After the answer. The daily job tells whoever this one can't reach."""
    try:
        policy_notice.send_emails(db_manager)
    except (*DB_ERRORS, RuntimeError) as e:
        logger.error("Not every notice was sent (%s)", type(e).__name__)


@router.get("/policy-changes")
def get_policy_changes(session: AuthSession = Depends(require_admin)):
    """What was announced, to how many, and who would be told now."""
    try:
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.post("/policy-changes")
def announce_policy_change(
    request: PolicyChange,
    background: BackgroundTasks,
    session: AuthSession = Depends(require_admin),
):
    """Show it on every parent's dashboard and email them."""
    what = request.what.strip()
    if not what:
        raise HTTPException(status_code=400, detail="Write what changes.")
    # Parents have to be told before it takes effect.
    if request.takes_effect <= datetime.now(timezone.utc).date():
        raise HTTPException(status_code=400, detail="Choose a day after today.")
    try:
        change_id = policy_notice.announce(db_manager, what, request.takes_effect)
        _pkg().audit_log("create", "policy_change", change_id, session)
        background.add_task(_send)
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e


@router.delete("/policy-changes/{change_id}")
def take_back_policy_change(
    change_id: str, session: AuthSession = Depends(require_admin)
):
    """Take it off the dashboards. Emails that went out can't be taken back."""
    if change_id in {change.change_id for change in policy_notice.SHIPPED}:
        # It would come back the next day.
        raise HTTPException(
            status_code=409, detail="This notice came with a version of snflwr.ai."
        )
    try:
        if not policy_notice.take_back(db_manager, change_id):
            raise HTTPException(status_code=404, detail="This notice is gone already.")
        _pkg().audit_log("delete", "policy_change", change_id, session)
        return _state()
    except DB_ERRORS as e:
        raise _unavailable(e) from e
