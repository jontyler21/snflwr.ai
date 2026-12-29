"""Admin dashboard routes for child/student profiles and bulk roster import."""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response

import core.profile_manager.field_crypto as field_crypto
from api.middleware.auth import require_admin
from config import system_config
from core import child_deletion, child_login, voice_input
from core.age_verification import AgeVerificationManager
from core.authentication import AuthSession
from core.consent_notice import WHAT_IS_NEW
from core.coppa_gate import NEEDS_CONSENT, needs_consent
from storage.database import DatabaseManager
from storage.db_adapters import DB_ERRORS
from utils.cache import forget_child_profile
from utils.logger import mask_email, sanitize_log_value

from ._common import (
    _PROFILE_UPDATE_COLUMNS,
    BulkImportRequest,
    CreateProfileRequest,
    SchoolConsentRenewal,
    SpeakingRequest,
    UpdateProfileAdminRequest,
    _delete_chat_accounts,
    _pkg,
    _refuse_to_leave_chat_logins,
    _require_chat_administrator,
    _to_dict,
    logger,
)

router = APIRouter()


@router.post("/profiles")
async def create_profile(
    request: CreateProfileRequest, session: AuthSession = Depends(require_admin)
):
    """Create a new student profile, with an Open WebUI login if one is asked for.

    A child under 13 gets no login here. It is made after a parent consents, with "Chat
    Login" (api/routes/chat_login.py).
    """

    try:
        db = _pkg().DatabaseManager()
        open_webui_url = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")

        # Verify parent exists
        parent = db.execute_query(
            "SELECT parent_id, name FROM accounts WHERE parent_id = ?",
            (request.parent_id,),
        )
        if not parent:
            raise HTTPException(status_code=404, detail="Parent account not found")

        # Create Open WebUI account for the student (so they can log in)
        owui_user_id = None
        wants_login = bool(request.email and request.password)
        login_waits = wants_login and needs_consent(request.age, False)
        if wants_login and not login_waits:
            owui_token = await asyncio.to_thread(_require_chat_administrator)
            owui_user_id, error = _pkg()._owui_create_user(
                open_webui_url,
                owui_token,
                request.name,
                request.email,
                request.password,
            )
            if error:
                raise HTTPException(
                    status_code=400,
                    detail=f"Failed to create Open WebUI account: {error}",
                )
            logger.info(f"Created Open WebUI account for student: {owui_user_id}")

        # Create the child profile in Snflwr
        profile_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()

        db.execute_write(
            "INSERT INTO child_profiles "
            "(profile_id, parent_id, name, encrypted_name, name_hash, age, grade, grade_level, "
            "tier, model_role, created_at, is_active, "
            "daily_time_limit_minutes, owui_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'standard', 'student', ?, TRUE, ?, ?)",
            (
                profile_id,
                request.parent_id,
                field_crypto.NAME_PLACEHOLDER,
                field_crypto.encrypt_name(request.name),
                field_crypto.hash_name(request.name),
                request.age,
                request.grade_level,
                request.grade_level,
                now,
                (
                    120
                    if request.daily_time_limit_minutes is None
                    else request.daily_time_limit_minutes
                ),
                owui_user_id,
            ),
        )

        _pkg().audit_log("create", "profile", profile_id, session)

        msg = "Student profile created"
        if owui_user_id:
            msg += " with Open WebUI login"
        elif login_waits:
            msg += (
                ". The student is under 13, so the chat login can be made once a parent "
                "has confirmed consent"
            )

        return {
            "success": True,
            "profile_id": profile_id,
            "owui_user_id": owui_user_id,
            "message": msg,
        }
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error creating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error creating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _save_institutional_consent(
    age_manager: AgeVerificationManager,
    profile_id: str,
    admin_id: str,
    now: str,
    *,
    given_by: str,
    school: str,
    ip_address: Optional[str],
    user_agent: Optional[str],
    renewal: bool = False,
) -> None:
    """Record the school's consent for a child under 13, then open the profile.

    The record comes first: if anything fails, the child is still blocked. Raises
    unless both were saved.
    """
    age_manager.log_parental_consent(
        profile_id=profile_id,
        parent_id=admin_id,
        consent_method="institutional",
        ip_address=ip_address,
        user_agent=user_agent,
        electronic_signature=f"{given_by}, for {school}",
        renewal=renewal,
    )
    if not age_manager.update_profile_consent_status(
        profile_id=profile_id,
        consent_given=True,
        consent_date=now,
        consent_method="institutional",
    ):
        raise RuntimeError("consent status was not updated")


def _undo_import(db: DatabaseManager, profile_id: str) -> str:
    """Remove a child whose consent was not saved. Returns what to tell the admin.

    The chat login stays: it may be older than this import, it can't chat without
    a profile, and importing the child again links it.
    """
    try:
        db.execute_write(
            "DELETE FROM child_profiles WHERE profile_id = ?", (profile_id,)
        )
    except Exception as e:
        logger.error(f"Could not remove {profile_id} without consent: {e}")
        return (
            "Consent could not be saved, so this student cannot chat. "
            "Delete the student and import them again."
        )
    return (
        "Consent could not be saved, so this student was not added. "
        "Import them again."
    )


@router.post("/students/import")
def bulk_import_students(
    request: BulkImportRequest,
    http_request: Request,
    response: Response,
    session: AuthSession = Depends(require_admin),
):
    """Bulk provision students from a school roster.

    Creates an Open WebUI account and a linked snflwr profile for each student.
    Each gets a password of their own. ``logins`` lists them for the school to hand
    out; they are returned once and stored nowhere in snflwr.ai.
    Answers 409, and adds nobody, until an adult is the chat page's administrator.
    Fail-forward: one student failing does not abort the rest.

    For students under 13, ``accept_institutional_coppa`` must be True, with
    ``school_name`` and ``consent_given_by``: the school consents in place of the
    parents, and the record of it names both.
    """
    response.headers["Cache-Control"] = "no-store"
    db = _pkg().DatabaseManager()
    open_webui_url = system_config.OPEN_WEBUI_INTERNAL_URL.rstrip("/")
    age_manager = _pkg().AgeVerificationManager(db)

    logins = []
    failed = []
    owui_token = _require_chat_administrator()

    for s in request.students:
        # COPPA gate: under-13 requires institutional consent flag
        if s.age < 13 and not request.accept_institutional_coppa:
            failed.append(
                {
                    "email": s.email,
                    "error": "Student is under 13 — set accept_institutional_coppa=true to proceed",
                }
            )
            continue

        # Create Open WebUI account
        password = child_login.new_password()
        owui_user_id, error = _pkg()._owui_create_user(
            open_webui_url, owui_token, s.name, s.email, password
        )
        if error:
            failed.append({"email": s.email, "error": error})
            continue

        # Create snflwr profile
        profile_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()

        try:
            db.execute_write(
                "INSERT INTO child_profiles "
                "(profile_id, parent_id, name, encrypted_name, name_hash, age, grade, grade_level, "
                "tier, model_role, created_at, is_active, owui_user_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'standard', 'student', ?, TRUE, ?)",
                (
                    profile_id,
                    session.user_id,
                    field_crypto.NAME_PLACEHOLDER,
                    field_crypto.encrypt_name(s.name),
                    field_crypto.hash_name(s.name),
                    s.age,
                    s.grade_level,
                    s.grade_level,
                    now,
                    owui_user_id,
                ),
            )
        except DB_ERRORS as e:
            logger.error(f"DB error creating profile for {mask_email(s.email)}: {e}")
            failed.append(
                {"email": s.email, "error": "Database error creating profile"}
            )
            continue

        # COPPA consent for under-13 via institutional exception
        if s.age < 13:
            try:
                _save_institutional_consent(
                    age_manager,
                    profile_id,
                    session.user_id,
                    now,
                    given_by=request.consent_given_by or "",
                    school=request.school_name or "",
                    ip_address=(
                        http_request.client.host if http_request.client else None
                    ),
                    user_agent=http_request.headers.get("user-agent"),
                )
            except Exception as e:
                logger.error(f"COPPA consent not saved for {profile_id}: {e}")
                failed.append({"email": s.email, "error": _undo_import(db, profile_id)})
                continue

        logger.info(
            f"Imported student {mask_email(s.email)} → profile {profile_id!r}, owui {owui_user_id!r}"
        )
        logins.append(
            {
                "profile_id": profile_id,
                "name": s.name,
                "grade_level": s.grade_level,
                "sign_in_name": s.email,
                "password": password,
            }
        )

    _pkg().audit_log(
        "create", "student_bulk_import", f"imported={len(logins)}", session
    )

    return {
        "imported": len(logins),
        "failed": failed,
        "logins": logins,
        **child_login.chat_addresses(),
    }


# Children under 13 for whom a school consented, but to an older notice.
_SCHOOL_CONSENT_LAPSED = (
    f"{NEEDS_CONSENT} AND parental_consent_given = TRUE "
    "AND parental_consent_method = 'institutional'"
)


@router.get("/students/consent-renewal")
def school_consent_renewal(session: AuthSession = Depends(require_admin)):
    """How many students can't chat until the school consents again, and what is new."""
    try:
        rows = (
            _pkg()
            .DatabaseManager()
            .execute_query(
                f"SELECT COUNT(*) AS c FROM child_profiles WHERE {_SCHOOL_CONSENT_LAPSED}"
            )
        )
        return {"waiting": _to_dict(rows[0])["c"], "what_is_new": WHAT_IS_NEW}
    except DB_ERRORS as e:
        logger.error(f"DB error counting students who wait for consent: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.post("/students/consent-renewal")
def renew_school_consent(
    request: SchoolConsentRenewal,
    http_request: Request,
    session: AuthSession = Depends(require_admin),
):
    """The school consents again for every student whose consent it gave earlier.

    Students whose parent consented are left alone: only that parent can renew it.
    Fail-forward: a student who can't be saved stays blocked and is counted.
    """
    try:
        db = _pkg().DatabaseManager()
        rows = db.execute_query(
            f"SELECT profile_id FROM child_profiles WHERE {_SCHOOL_CONSENT_LAPSED}"
        )
    except DB_ERRORS as e:
        logger.error(f"DB error listing students who wait for consent: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    age_manager = _pkg().AgeVerificationManager(db)
    now = datetime.now(timezone.utc).isoformat()
    renewed = failed = 0
    for profile_id in [_to_dict(row)["profile_id"] for row in rows]:
        try:
            _save_institutional_consent(
                age_manager,
                profile_id,
                session.user_id,
                now,
                given_by=request.consent_given_by,
                school=request.school_name,
                ip_address=http_request.client.host if http_request.client else None,
                user_agent=http_request.headers.get("user-agent"),
                renewal=True,
            )
            renewed += 1
        except Exception as e:
            logger.error(f"School consent not renewed for {profile_id}: {e}")
            failed += 1

    _pkg().audit_log("update", "school_consent_renewal", f"renewed={renewed}", session)
    return {"renewed": renewed, "failed": failed}


@router.get("/students/speaking")
def students_who_may_speak(session: AuthSession = Depends(require_admin)):
    """Who may speak to the tutor, and whether the program for it is ready."""
    try:
        db = _pkg().DatabaseManager()
        return {
            "allowed": voice_input.everybody_allowed(db),
            "program": voice_input.model_state(db),
        }
    except DB_ERRORS as e:
        logger.error(f"DB error listing who may speak: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")


@router.post("/students/speaking")
def change_who_may_speak(
    request: SpeakingRequest,
    http_request: Request,
    session: AuthSession = Depends(require_admin),
):
    """The school allows speaking for students it consented for, or stops it for anybody.

    ``skipped`` counts students for whom a parent has to decide.
    """
    try:
        db = _pkg().DatabaseManager()
        chosen = list(dict.fromkeys(request.profile_ids))
        if not request.allow:
            changed = sum(voice_input.stop(db, student) for student in chosen)
            skipped = 0
        else:
            students = voice_input.school_decides_for(db, chosen)
            age_manager = _pkg().AgeVerificationManager(db)
            for student in students:
                age_manager.log_parental_consent(
                    profile_id=student,
                    parent_id=session.user_id,
                    consent_method=voice_input.SCHOOL,
                    ip_address=(
                        http_request.client.host if http_request.client else None
                    ),
                    user_agent=http_request.headers.get("user-agent"),
                    electronic_signature=(
                        f"{request.consent_given_by}, for {request.school_name}"
                    ),
                    consent_type=voice_input.CONSENT_TYPE,
                )
                voice_input.allow(
                    db, student, by=session.user_id, method=voice_input.SCHOOL
                )
            changed, skipped = len(students), len(chosen) - len(students)
    except DB_ERRORS as e:
        logger.error(f"DB error changing who may speak: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    _pkg().audit_log(
        "allow" if request.allow else "withdraw",
        voice_input.CONSENT_TYPE,
        f"students={changed}",
        session,
    )
    return {"changed": changed, "skipped": skipped}


@router.get("/students")
async def list_students(
    session: AuthSession = Depends(require_admin),
    limit: int = 200,
    offset: int = 0,
):
    """List child profiles owned by this admin with Open WebUI link status."""
    try:
        db = _pkg().DatabaseManager()
        rows = db.execute_query(
            "SELECT profile_id, name, encrypted_name, age, grade_level, owui_user_id, "
            "parental_consent_given, coppa_verified, is_active, created_at "
            "FROM child_profiles "
            "WHERE parent_id = ? "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (session.user_id, limit, offset),
        )
        out = []
        for r in rows or []:
            d = _to_dict(r)
            d["name"] = field_crypto.decrypt_name(
                d.get("encrypted_name"), d.get("name")
            )
            d.pop("encrypted_name", None)
            d["linked"] = bool(d.get("owui_user_id"))
            out.append(d)
        return out
    except DB_ERRORS as e:
        logger.error(f"DB error listing students: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error listing students: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/profiles/all")
async def list_all_profiles(
    session: AuthSession = Depends(require_admin), limit: int = 100, offset: int = 0
):
    """List all child profiles with parent info"""
    try:
        db = _pkg().DatabaseManager()
        email_crypto = _pkg().get_email_crypto()

        profiles = db.execute_query(
            "SELECT cp.*, a.name as parent_name, "
            "a.encrypted_email as parent_encrypted_email "
            "FROM child_profiles cp "
            "LEFT JOIN accounts a ON cp.parent_id = a.parent_id "
            "ORDER BY cp.created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )

        result = []
        for row in profiles:
            p = _to_dict(row)
            parent_email = ""
            try:
                if p.get("parent_encrypted_email"):
                    parent_email = email_crypto.decrypt_email(
                        p["parent_encrypted_email"]
                    )
            except Exception as e:
                logger.warning(
                    f"Failed to decrypt parent email for profile {p.get('profile_id', '?')}: {type(e).__name__}"
                )
                parent_email = "[encrypted]"

            result.append(
                {
                    "profile_id": p["profile_id"],
                    "parent_id": p["parent_id"],
                    "parent_name": p.get("parent_name") or "",
                    "parent_email": parent_email,
                    "name": field_crypto.decrypt_name(
                        p.get("encrypted_name"), p.get("name")
                    ),
                    "age": p.get("age"),
                    "grade_level": p.get("grade_level") or p.get("grade") or "",
                    "is_active": bool(p.get("is_active", 0)),
                    "created_at": p.get("created_at"),
                    "last_active": p.get("last_active"),
                    "total_sessions": p.get("total_sessions", 0),
                    "total_questions": p.get("total_questions", 0),
                    "daily_time_limit_minutes": p.get("daily_time_limit_minutes", 0),
                    "tier": p.get("tier", "standard"),
                    "owui_user_id": p.get("owui_user_id") or "",
                    "coppa_verified": bool(p.get("coppa_verified", 0)),
                }
            )

        total = db.execute_query("SELECT COUNT(*) as c FROM child_profiles")

        _pkg().audit_log("list", "profiles", "all", session)

        return {"profiles": result, "total": total[0]["c"] if total else 0}
    except DB_ERRORS as e:
        logger.error(f"Database error listing profiles: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error listing profiles: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.patch("/profiles/{profile_id}")
async def admin_update_profile(
    profile_id: str,
    request: UpdateProfileAdminRequest,
    session: AuthSession = Depends(require_admin),
):
    """Admin-level update of a child profile"""
    try:
        db = _pkg().DatabaseManager()

        existing = db.execute_query(
            "SELECT * FROM child_profiles WHERE profile_id = ?", (profile_id,)
        )
        if not existing:
            raise HTTPException(status_code=404, detail="Profile not found")

        updates = []
        params: list = []

        if request.name is not None:
            # Keep the plaintext column as a placeholder; store the real name
            # encrypted + its hash (so it stays protected at rest and the read
            # path decrypts it — not the stale ciphertext).
            updates.append("name = ?")
            params.append(field_crypto.NAME_PLACEHOLDER)
            updates.append("encrypted_name = ?")
            params.append(field_crypto.encrypt_name(request.name))
            updates.append("name_hash = ?")
            params.append(field_crypto.hash_name(request.name))
        if request.age is not None:
            updates.append("age = ?")
            params.append(request.age)
        if request.grade_level is not None:
            updates.append("grade_level = ?")
            params.append(request.grade_level)
            updates.append("grade = ?")
            params.append(request.grade_level)
        if request.daily_time_limit_minutes is not None:
            updates.append("daily_time_limit_minutes = ?")
            params.append(request.daily_time_limit_minutes)
        if request.is_active is not None:
            updates.append("is_active = ?")
            params.append(request.is_active)

        if not updates:
            raise HTTPException(status_code=400, detail="No fields to update")

        # Defense in depth: verify only allowlisted columns in SET clause
        used_columns = {u.split(" = ")[0] for u in updates}
        if not used_columns <= _PROFILE_UPDATE_COLUMNS:
            raise ValueError(
                f"Unexpected columns: {used_columns - _PROFILE_UPDATE_COLUMNS}"
            )

        params.append(profile_id)
        db.execute_write(
            f"UPDATE child_profiles SET {', '.join(updates)} " f"WHERE profile_id = ?",
            tuple(params),
        )
        forget_child_profile(profile_id)

        _pkg().audit_log("update", "profile", profile_id, session)

        return {"success": True, "message": "Profile updated"}
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error updating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error updating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/profiles/{profile_id}")
async def delete_profile(
    profile_id: str, session: AuthSession = Depends(require_admin)
):
    """Hard-delete a student profile and all its associated data (cascade)."""
    try:
        db = _pkg().DatabaseManager()
        existing = db.execute_query(
            "SELECT profile_id FROM child_profiles WHERE profile_id = ?",
            (profile_id,),
        )
        if not existing:
            raise HTTPException(status_code=404, detail="Profile not found")
        await asyncio.to_thread(_refuse_to_leave_chat_logins, db, [profile_id])
        deletion = child_deletion.delete_children(db, [profile_id])
        chats_removed = await _delete_chat_accounts(db, deletion.chat_accounts)
        _pkg().audit_log("delete", "profile", profile_id, session)
        return {
            "success": True,
            "deleted": profile_id,
            "chats_removed": chats_removed,
            "notes_removed": deletion.notes_removed,
        }
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(
            f"Database error deleting profile {sanitize_log_value(profile_id)!r}: {e}"
        )
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(
            f"Unexpected error deleting profile {sanitize_log_value(profile_id)!r}: {e}"
        )
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/profiles")
async def batch_delete_profiles(
    ids: List[str], session: AuthSession = Depends(require_admin)
):
    """Hard-delete multiple student profiles by ID."""
    if not ids:
        raise HTTPException(status_code=400, detail="No IDs provided")
    try:
        db = _pkg().DatabaseManager()
        await asyncio.to_thread(_refuse_to_leave_chat_logins, db, ids)
        deletion = child_deletion.delete_children(db, ids)
        chats_removed = await _delete_chat_accounts(db, deletion.chat_accounts)
        _pkg().audit_log("delete", "profiles_batch", f"count={len(ids)}", session)
        return {
            "success": True,
            "deleted": len(ids),
            "chats_removed": chats_removed,
            "notes_removed": deletion.notes_removed,
        }
    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error batch-deleting profiles: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error batch-deleting profiles: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
