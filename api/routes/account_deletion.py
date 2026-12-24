"""A parent deletes their own account, with everything about the children in it.

The rules are those of "Delete All Data" (api/routes/parental_consent.py), for all the
children at once. As there, neither the answer nor the email may show that a report was
held back from the parent (safety/safety_contact.py): both say the same to everybody.
"""

import asyncio
from typing import List, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_session
from api.routes.auth import limit_per_account
from api.routes.deletion_follow_up import (
    email_within,
    finish_chat_deletion,
    tell_operator_about_notes,
)
from core import chat_page_copy, child_deletion
from core.authentication import AuthSession, auth_manager
from core.email_service import email_service
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()

ADMINISTRATORS_STAY = (
    "An administrator's account can't be deleted here, because snflwr.ai can't be run "
    "without it. You can still delete everything about a child: use Delete All Data on "
    "the Children page."
)
CHILD_RUNS_THE_CHAT_PAGE = (
    "Nothing was deleted, because one of the children is an administrator of the chat "
    "page. Ask whoever runs snflwr.ai to change that first, then try again."
)

# The chat page is asked before anything is deleted. If it hangs, that must not keep a
# parent from deleting the account.
_CHAT_PAGE_SECONDS = 10.0
# The parent is looking at a spinner while the email is sent.
_EMAIL_SECONDS = 20.0


class DeleteAccountRequest(BaseModel):
    """The password, so that an open dashboard is not enough to delete a family."""

    password: str = Field(max_length=1024)


def _family(parent_id: str) -> Tuple[str, List[str]]:
    """The account's role, and the children's accounts on the chat page."""
    db = auth_manager.db
    accounts = db.execute_query(
        "SELECT role FROM accounts WHERE parent_id = ?", (parent_id,)
    )
    children = db.execute_query(
        "SELECT owui_user_id FROM child_profiles WHERE parent_id = ? "
        "AND owui_user_id IS NOT NULL AND owui_user_id <> parent_id",
        (parent_id,),
    )
    role = accounts[0]["role"] if accounts else ""
    return role, [child["owui_user_id"] for child in children]


async def _refuse_if_a_child_runs_the_chat_page(chat_accounts: List[str]) -> None:
    """The chat page may keep an administrator's account, also a child's."""
    if not chat_accounts:
        return
    try:
        found = await asyncio.wait_for(
            asyncio.to_thread(
                chat_page_copy.has_administrator, auth_manager.db, chat_accounts
            ),
            timeout=_CHAT_PAGE_SECONDS,
        )
    except (chat_page_copy.ChatPageError, asyncio.TimeoutError) as exc:
        # Its copy is deleted later. Until then the child can't become an administrator
        # of snflwr.ai (NOT_A_CHILDS_ACCOUNT in core/authentication.py).
        logger.warning("Could not check the chat page before a deletion: %s", exc)
        return
    if found:
        raise HTTPException(status_code=409, detail=CHILD_RUNS_THE_CHAT_PAGE)


def _delete(parent_id: str) -> child_deletion.Deletion:
    deletion = child_deletion.delete_families(
        auth_manager.db,
        [parent_id],
        audit=child_deletion.AuditEntry(
            event_type="account_deleted_by_parent",
            user_id=parent_id,
            user_type="parent",
            reason="Account deleted in the parent dashboard",
        ),
    )
    auth_manager.forget_sessions(parent_id)
    return deletion


@router.post("/delete-account")
async def delete_own_account(
    request: DeleteAccountRequest,
    session: AuthSession = Depends(get_current_session),
):
    """
    Delete the current parent's account and all its children, for good.

    [LOCKED] SECURED: Acts only on the authenticated session's own account, and only
    with its password.
    """
    parent_id = session.user_id
    try:
        limit_per_account(session, "account-deletion", per_hour=10)

        # Read again: the session calls everybody a parent when it can't look it up.
        role, chat_accounts = await asyncio.to_thread(_family, parent_id)
        if role != "parent":
            raise HTTPException(status_code=409, detail=ADMINISTRATORS_STAY)
        if not await asyncio.to_thread(
            auth_manager.is_password, parent_id, request.password
        ):
            # Not 401, which means to the dashboard that the session has ended.
            raise HTTPException(
                status_code=400,
                detail="That password is not right. Nothing was deleted.",
            )
        await _refuse_if_a_child_runs_the_chat_page(chat_accounts)

        address = (auth_manager.get_user_info(parent_id) or {}).get("email")
        deletion = await asyncio.to_thread(_delete, parent_id)
        logger.warning("A parent deleted their own account: %s", parent_id)
    except HTTPException:
        raise
    except child_deletion.NotDeleted as e:
        logger.warning("A family changed while it was being deleted: %s", e)
        raise HTTPException(
            status_code=409,
            detail="Nothing was deleted, because something in the account changed at "
            "the same moment. Try again.",
        ) from e
    except DB_ERRORS as e:
        logger.error(f"Database error deleting a parent's own account: {e}")
        raise HTTPException(
            status_code=503,
            detail="Nothing was deleted, because the database did not answer. Try "
            "again in a minute.",
        ) from e

    # The account is gone. Nothing from here on may answer that the deletion failed.
    chats_removed = await finish_chat_deletion(auth_manager.db, deletion.chat_accounts)
    if not deletion.notes_removed:
        await tell_operator_about_notes()
    email_sent = bool(address) and await email_within(
        _EMAIL_SECONDS,
        email_service.send_account_deleted,
        address,
        chats_removed=chats_removed,
        notes_removed=deletion.notes_removed,
    )
    return {
        "status": "success",
        "chat_account_removed": chats_removed,
        "notes_removed": deletion.notes_removed,
        "email_sent": email_sent,
    }
