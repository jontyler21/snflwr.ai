"""The support report, for an administrator to read, change and send themselves."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core import support_report
from storage.database import db_manager

from ._common import AuthSession, _pkg, require_admin

router = APIRouter()


@router.get("/support-report")
def get_support_report(session: AuthSession = Depends(require_admin)):
    """The text of the report. It is sent nowhere (core/support_report.py)."""
    _pkg().audit_log("read", "support_report", "all", session)
    return {"text": support_report.text(db_manager)}
