"""Admin dashboard routes for parent accounts and overview stats."""

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.auth import require_admin
from core.authentication import AuthSession
from core.contact_address import ADDRESS_NOT_ALLOWED_ADMIN, is_contact_address
from storage.db_adapters import DB_ERRORS
from utils.logger import sanitize_log_value

from ._common import (
    _ACCOUNT_UPDATE_COLUMNS,
    CreateAccountRequest,
    UpdateAccountRequest,
    _pkg,
    _to_dict,
    _token_to_delete_children,
    logger,
)

router = APIRouter()

# The person who set up a home install has the admin role and children too.
_IS_PARENT = (
    "(role = 'parent' OR EXISTS (SELECT 1 FROM child_profiles "
    "WHERE child_profiles.parent_id = accounts.parent_id))"
)


def _refuse_for_administrators(db, account_ids: List[str], action: str) -> None:
    """The parent list can hold the only account that runs the install."""
    placeholders = ",".join("?" * len(account_ids))
    rows = db.execute_query(
        f"SELECT role FROM accounts WHERE parent_id IN ({placeholders})",
        tuple(account_ids),
    )
    if any(_to_dict(row).get("role") == "admin" for row in rows or []):
        raise HTTPException(
            status_code=409, detail=f"An administrator's account cannot be {action}."
        )


@router.get("/stats")
async def get_admin_stats(session: AuthSession = Depends(require_admin)):
    """Get overview statistics for the admin dashboard"""
    try:
        db = _pkg().DatabaseManager()

        result = db.execute_query(
            f"SELECT COUNT(*) as c FROM accounts WHERE {_IS_PARENT}"
        )
        total_parents = result[0]["c"] if result else 0

        result = db.execute_query(
            "SELECT COUNT(*) as c FROM child_profiles WHERE is_active = TRUE"
        )
        active_children = result[0]["c"] if result else 0

        result = db.execute_query("SELECT COUNT(*) as c FROM child_profiles")
        total_children = result[0]["c"] if result else 0

        result = db.execute_query(
            "SELECT COUNT(*) as c FROM parent_alerts WHERE acknowledged = FALSE"
        )
        pending_alerts = result[0]["c"] if result else 0

        result = db.execute_query(
            "SELECT COUNT(*) as c FROM sessions " "WHERE started_at > ?",
            ((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(),),
        )
        recent_sessions = result[0]["c"] if result else 0

        result = db.execute_query("SELECT COUNT(*) as c FROM safety_incidents")
        total_incidents = result[0]["c"] if result else 0

        _pkg().audit_log("read", "admin_stats", "overview", session)

        return {
            "total_parents": total_parents,
            "active_children": active_children,
            "total_children": total_children,
            "pending_alerts": pending_alerts,
            "recent_sessions": recent_sessions,
            "total_incidents": total_incidents,
        }
    except DB_ERRORS as e:
        logger.error(f"Database error getting admin stats: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error getting admin stats: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/accounts")
async def list_accounts(
    session: AuthSession = Depends(require_admin), limit: int = 100, offset: int = 0
):
    """List all parent accounts with decrypted emails"""
    try:
        db = _pkg().DatabaseManager()
        email_crypto = _pkg().get_email_crypto()

        accounts = db.execute_query(
            "SELECT parent_id, name, role, created_at, last_login, is_active, "
            "encrypted_email, email_verified, failed_login_attempts "
            f"FROM accounts WHERE {_IS_PARENT} "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )

        result = []
        for row in accounts:
            acct = _to_dict(row)
            email = "[encrypted]"
            try:
                if acct.get("encrypted_email"):
                    email = email_crypto.decrypt_email(acct["encrypted_email"])
            except Exception as e:
                logger.warning(
                    f"Failed to decrypt email for account {acct.get('parent_id', '?')}: {type(e).__name__}"
                )

            children = db.execute_query(
                "SELECT COUNT(*) as c FROM child_profiles WHERE parent_id = ?",
                (acct["parent_id"],),
            )

            result.append(
                {
                    "parent_id": acct["parent_id"],
                    "name": acct.get("name") or "",
                    "email": email,
                    "created_at": acct.get("created_at"),
                    "last_login": acct.get("last_login"),
                    "is_active": bool(acct.get("is_active", 0)),
                    "email_verified": bool(acct.get("email_verified", 0)),
                    "child_count": children[0]["c"] if children else 0,
                    "is_admin": acct.get("role") == "admin",
                }
            )

        total = db.execute_query(
            f"SELECT COUNT(*) as c FROM accounts WHERE {_IS_PARENT}"
        )

        _pkg().audit_log("list", "accounts", "all", session)

        return {"accounts": result, "total": total[0]["c"] if total else 0}
    except DB_ERRORS as e:
        logger.error(f"Database error listing accounts: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error listing accounts: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.patch("/accounts/{parent_id}")
async def update_account(
    parent_id: str,
    request: UpdateAccountRequest,
    session: AuthSession = Depends(require_admin),
):
    """Update a parent account (admin only)"""
    try:
        db = _pkg().DatabaseManager()

        existing = db.execute_query(
            "SELECT * FROM accounts WHERE parent_id = ?", (parent_id,)
        )
        if not existing:
            raise HTTPException(status_code=404, detail="Account not found")

        updates = []
        params: list = []

        if request.name is not None:
            updates.append("name = ?")
            params.append(request.name)

        if request.email is not None:
            if is_contact_address(request.email):
                raise HTTPException(status_code=400, detail=ADDRESS_NOT_ALLOWED_ADMIN)
            email_crypto = _pkg().get_email_crypto()
            email_hash, encrypted_email = email_crypto.prepare_email_for_storage(
                request.email
            )
            updates.append("email_hash = ?")
            params.append(email_hash)
            updates.append("encrypted_email = ?")
            params.append(encrypted_email)

        if request.is_active is not None:
            if not request.is_active:
                _refuse_for_administrators(db, [parent_id], "disabled here")
            updates.append("is_active = ?")
            params.append(request.is_active)

        if not updates:
            raise HTTPException(status_code=400, detail="No fields to update")

        # Defense in depth: verify only allowlisted columns in SET clause
        used_columns = {u.split(" = ")[0] for u in updates}
        if not used_columns <= _ACCOUNT_UPDATE_COLUMNS:
            raise ValueError(
                f"Unexpected columns: {used_columns - _ACCOUNT_UPDATE_COLUMNS}"
            )

        params.append(parent_id)
        db.execute_write(
            f"UPDATE accounts SET {', '.join(updates)} WHERE parent_id = ?",
            tuple(params),
        )

        _pkg().audit_log("update", "account", parent_id, session)

        return {"success": True, "message": "Account updated"}
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error updating account: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error updating account: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/accounts/{parent_id}")
async def delete_account(parent_id: str, session: AuthSession = Depends(require_admin)):
    """Hard-delete a parent account and all its child profiles (cascade)."""
    try:
        db = _pkg().DatabaseManager()
        existing = db.execute_query(
            "SELECT parent_id FROM accounts WHERE parent_id = ?", (parent_id,)
        )
        if not existing:
            raise HTTPException(status_code=404, detail="Account not found")
        _refuse_for_administrators(db, [parent_id], "deleted here")

        # Collect child profiles before FK cascade so Study Vault & OWUI data are wiped too
        child_rows = (
            db.execute_query(
                "SELECT profile_id, owui_user_id FROM child_profiles WHERE parent_id = ?",
                (parent_id,),
            )
            or []
        )
        child_dicts = [_to_dict(r) for r in child_rows]
        child_profile_ids = [
            r["profile_id"] for r in child_dicts if r.get("profile_id")
        ]
        child_owui_ids = [
            r["owui_user_id"] for r in child_dicts if r.get("owui_user_id")
        ]

        owui_token = _token_to_delete_children(db, session, child_profile_ids)
        db.execute_write("DELETE FROM accounts WHERE parent_id = ?", (parent_id,))

        if child_profile_ids:
            try:
                from core.study_vault import study_vault

                for cpid in child_profile_ids:
                    study_vault.wipe_profile_vault(cpid)
            except Exception as vault_exc:
                logger.warning(
                    "Study Vault wipe failed after admin account delete %r: %s",
                    sanitize_log_value(parent_id),
                    vault_exc,
                )
        if child_owui_ids:
            try:
                from config import system_config

                open_webui_url = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")
                for oid in child_owui_ids:
                    _pkg()._owui_delete_user(open_webui_url, owui_token, oid)
            except Exception as owui_exc:
                logger.warning(
                    "OWUI cleanup failed after admin account delete %r: %s",
                    sanitize_log_value(parent_id),
                    owui_exc,
                )

        _pkg().audit_log("delete", "account", parent_id, session)
        return {"success": True, "deleted": parent_id}
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(
            f"Database error deleting account {sanitize_log_value(parent_id)!r}: {e}"
        )
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(
            f"Unexpected error deleting account {sanitize_log_value(parent_id)!r}: {e}"
        )
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/accounts")
async def batch_delete_accounts(
    ids: List[str], session: AuthSession = Depends(require_admin)
):
    """Hard-delete multiple parent accounts by ID."""
    if not ids:
        raise HTTPException(status_code=400, detail="No IDs provided")
    try:
        db = _pkg().DatabaseManager()
        _refuse_for_administrators(db, ids, "deleted here")
        placeholders = ",".join("?" * len(ids))
        child_rows = (
            db.execute_query(
                f"SELECT profile_id, owui_user_id FROM child_profiles WHERE parent_id IN ({placeholders})",
                tuple(ids),
            )
            or []
        )
        child_dicts = [_to_dict(r) for r in child_rows]
        child_profile_ids = [
            r["profile_id"] for r in child_dicts if r.get("profile_id")
        ]
        child_owui_ids = [
            r["owui_user_id"] for r in child_dicts if r.get("owui_user_id")
        ]

        owui_token = _token_to_delete_children(db, session, child_profile_ids)
        db.execute_write(
            f"DELETE FROM accounts WHERE parent_id IN ({placeholders})", tuple(ids)
        )

        if child_profile_ids:
            try:
                from core.study_vault import study_vault

                for cpid in child_profile_ids:
                    study_vault.wipe_profile_vault(cpid)
            except Exception as vault_exc:
                logger.warning(
                    "Study Vault wipe failed after admin batch account delete: %s",
                    vault_exc,
                )
        if child_owui_ids:
            try:
                from config import system_config

                open_webui_url = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")
                for oid in child_owui_ids:
                    _pkg()._owui_delete_user(open_webui_url, owui_token, oid)
            except Exception as owui_exc:
                logger.warning(
                    "OWUI cleanup failed after admin batch account delete: %s",
                    owui_exc,
                )

        _pkg().audit_log("delete", "accounts_batch", f"count={len(ids)}", session)
        return {"success": True, "deleted": len(ids)}
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error batch-deleting accounts: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error batch-deleting accounts: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/accounts")
async def create_account(
    request: CreateAccountRequest, session: AuthSession = Depends(require_admin)
):
    """Create a new parent account (Snflwr dashboard only — no Open WebUI user)"""
    if is_contact_address(request.email):
        raise HTTPException(status_code=400, detail=ADDRESS_NOT_ALLOWED_ADMIN)
    try:
        db = _pkg().DatabaseManager()
        email_crypto = _pkg().get_email_crypto()

        parent_id = uuid.uuid4().hex
        email_hash, encrypted_email = email_crypto.prepare_email_for_storage(
            request.email
        )

        # Hash the password for Snflwr auth
        password_hash = _pkg().auth_manager.ph.hash(request.password)

        username = f"{request.email.split('@')[0]}_{secrets.token_hex(4)}"
        device_id = f"parent_{secrets.token_hex(8)}"

        db.execute_write(
            "INSERT INTO accounts "
            "(parent_id, username, device_id, email_hash, encrypted_email, "
            "password_hash, role, created_at, is_active, "
            "email_notifications_enabled, name) "
            "VALUES (?, ?, ?, ?, ?, ?, 'parent', ?, TRUE, TRUE, ?)",
            (
                parent_id,
                username,
                device_id,
                email_hash,
                encrypted_email,
                password_hash,
                datetime.now(timezone.utc).isoformat(),
                request.name,
            ),
        )

        _pkg().audit_log("create", "account", parent_id, session)

        return {
            "success": True,
            "parent_id": parent_id,
            "message": "Parent account created",
        }
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error creating account: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error creating account: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
