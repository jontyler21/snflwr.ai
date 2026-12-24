"""Deleted children whose chats the chat page (Open WebUI) still has.

Deleting a child also deletes their account there, which can fail while it is not
running. core/chat_page_copy.py keeps the list and a scheduled job works on it. The
admin page shows that such a deletion is unfinished, and can try again at once.
"""

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.auth import require_admin
from core import chat_page_copy
from core.authentication import AuthSession
from storage.db_adapters import DB_ERRORS

from ._common import _delete_chat_accounts, _pkg, logger

router = APIRouter()


def _unfinished(db) -> dict:
    rows = chat_page_copy.unfinished_deletions(db)
    return {
        "unfinished": len(rows),
        "since": rows[0]["requested_at"] if rows else None,
        # The reason is the same for all of them when the chat page is down.
        "reason": next((r["last_error"] for r in rows if r["last_error"]), None),
    }


@router.get("/chat-deletions")
async def get_chat_deletions(session: AuthSession = Depends(require_admin)):
    """How many deleted children the chat page still has, and why."""
    try:
        return _unfinished(_pkg().DatabaseManager())
    except DB_ERRORS as e:
        logger.error(f"Database error reading unfinished chat deletions: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.post("/chat-deletions/retry")
async def retry_chat_deletions(session: AuthSession = Depends(require_admin)):
    """Try to finish them now."""
    try:
        db = _pkg().DatabaseManager()
        rows = chat_page_copy.unfinished_deletions(db)
        await _delete_chat_accounts(db, [row["owui_user_id"] for row in rows])
        result = _unfinished(db)
    except DB_ERRORS as e:
        logger.error(f"Database error finishing chat deletions: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    if rows:
        _pkg().audit_log("delete", "chat_page_accounts", f"count={len(rows)}", session)
    return result
