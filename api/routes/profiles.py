"""
Profile Management API Routes
Child profile CRUD operations

[LOCKED] SECURED: All routes require authentication
- Parents can only access their own children's profiles
- Admins can access all profiles
"""

import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

import core.profile_manager.field_crypto as field_crypto
import core.retention as retention
from api.middleware.auth import (
    VerifyParentAccess,
    VerifyProfileAccess,
    audit_log,
    get_current_session,
    is_genuine_admin,
)
from core.age_verification import (
    AgeVerificationError,
    AgeVerificationManager,
    calculate_age_from_birthdate,
    validate_birthdate,
)
from core.authentication import AuthSession, auth_manager
from core.chat_recorder import EXPORT_NOTE
from core.profile_manager import (
    PermissionDeniedError,
    ProfileError,
    ProfileManager,
    ProfileNotFoundError,
    ProfileValidationError,
)
from safety.family_topics import incidents_shown_to
from safety.incident_logger import incident_logger
from storage.conversation_store import conversation_store
from storage.db_adapters import DB_ERRORS
from utils.cache import forget_child_profile
from utils.input_validation import (
    MAX_AGE,
    MAX_NAME_LENGTH,
    MIN_AGE,
    MIN_NAME_LENGTH,
    validate_grade_level,
    validate_model_role,
    validate_name,
    validate_parent_id,
)
from utils.logger import get_logger, sanitize_log_value
from utils.rate_limiter import rate_limiter

logger = get_logger(__name__)

if TYPE_CHECKING:
    from core.study_vault import StudyVault, VaultNote

router = APIRouter()


def check_profile_rate_limit(request: Request):
    """Rate limit profile operations: 20 requests per 60 seconds per IP"""
    client_ip = request.client.host if request.client else "unknown"
    allowed, info = rate_limiter.check_rate_limit(
        identifier=client_ip, max_requests=20, window_seconds=60, limit_type="profile"
    )
    if not allowed:
        retry_after = info.get("retry_after", 60) if isinstance(info, dict) else 60
        raise HTTPException(
            status_code=429,
            detail="Too many profile requests. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )
    return info


class CreateProfileRequest(BaseModel):
    """Request to create child profile with validated fields"""

    parent_id: str = Field(..., min_length=32, max_length=36)
    name: str = Field(..., min_length=MIN_NAME_LENGTH, max_length=MAX_NAME_LENGTH)
    age: Optional[int] = Field(
        None, ge=MIN_AGE, le=MAX_AGE
    )  # Optional if birthdate provided
    birthdate: Optional[str] = (
        None  # ISO 8601 date (YYYY-MM-DD) - recommended for COPPA
    )
    grade_level: str = Field(..., min_length=1, max_length=20)
    model_role: str = Field("student", min_length=1, max_length=20)
    # Note: parental consent is verified server-side from the database,
    # not from client input. This field is accepted but ignored.
    parental_consent_verified: bool = False

    @field_validator("parent_id")
    @classmethod
    def validate_parent_id_format(cls, v: str) -> str:
        is_valid, error = validate_parent_id(v)
        if not is_valid:
            raise ValueError(error)
        return v

    @field_validator("name")
    @classmethod
    def validate_name_format(cls, v: str) -> str:
        is_valid, error = validate_name(v, "Name")
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    @field_validator("grade_level")
    @classmethod
    def validate_grade_level_value(cls, v: str) -> str:
        is_valid, error = validate_grade_level(v)
        if not is_valid:
            raise ValueError(error)
        return v.lower().strip()

    @field_validator("model_role")
    @classmethod
    def validate_model_role_value(cls, v: str) -> str:
        is_valid, error = validate_model_role(v)
        if not is_valid:
            raise ValueError(error)
        return v.lower().strip()


class UpdateProfileRequest(BaseModel):
    """Request to update child profile with validated fields"""

    name: Optional[str] = Field(
        None, min_length=MIN_NAME_LENGTH, max_length=MAX_NAME_LENGTH
    )
    age: Optional[int] = Field(None, ge=MIN_AGE, le=MAX_AGE)
    grade_level: Optional[str] = Field(None, min_length=1, max_length=20)
    model_role: Optional[str] = Field(None, min_length=1, max_length=20)
    daily_time_limit_minutes: Optional[int] = Field(None, ge=0, le=1440)
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def validate_name_format(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        is_valid, error = validate_name(v, "Name")
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    @field_validator("grade_level")
    @classmethod
    def validate_grade_level_value(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        is_valid, error = validate_grade_level(v)
        if not is_valid:
            raise ValueError(error)
        return v.lower().strip()

    @field_validator("model_role")
    @classmethod
    def validate_model_role_value(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        is_valid, error = validate_model_role(v)
        if not is_valid:
            raise ValueError(error)
        return v.lower().strip()


@router.post("/", status_code=201)
def create_profile(
    request: CreateProfileRequest,
    session: AuthSession = Depends(get_current_session),
    rate_limit_info: dict = Depends(check_profile_rate_limit),
):
    """
    Create new child profile with age verification and COPPA compliance

    COPPA Requirements:
    - If child is under 13, parental consent is required
    - Birthdate preferred over age for accurate age calculation
    - Consent must be verified before profile activation

    [LOCKED] SECURED: Parent can only create profiles for themselves, admins can create for anyone
    """
    try:
        # Verify authorization: Parents can only create for themselves
        if not is_genuine_admin(session) and session.user_id != request.parent_id:
            logger.warning(
                f"Access denied: {sanitize_log_value(session.user_id)!r} tried to create profile for {sanitize_log_value(request.parent_id)!r}"
            )
            raise HTTPException(
                status_code=403,
                detail="Access denied: You can only create profiles for yourself",
            )

        # AGE VERIFICATION LOGIC
        age_manager = AgeVerificationManager(auth_manager.db)
        calculated_age = None
        birthdate_to_store = None

        # Determine age (from birthdate if provided, otherwise use age field)
        if request.birthdate:
            # Validate birthdate format and range
            is_valid, error_msg = validate_birthdate(request.birthdate)
            if not is_valid:
                raise HTTPException(
                    status_code=400, detail=f"Invalid birthdate: {error_msg}"
                )

            # Calculate age from birthdate
            calculated_age = calculate_age_from_birthdate(request.birthdate)
            birthdate_to_store = request.birthdate

            logger.info("Age calculated from birthdate")

        elif request.age:
            # Use provided age (less accurate, but allowed)
            calculated_age = request.age
            logger.warning(
                "Profile created with age only (no birthdate) - less accurate for COPPA"
            )

        else:
            raise HTTPException(
                status_code=400, detail="Either 'age' or 'birthdate' must be provided"
            )

        # COPPA COMPLIANCE
        # Consent is PER-CHILD and is established only AFTER the profile exists,
        # via POST /api/parental-consent/verify (which sets coppa_verified for
        # that specific profile_id). We therefore NEVER auto-grant consent at
        # creation: a parent-level lookup let one child's consent silently
        # verify siblings (security finding C1). Under-13 profiles are created
        # PENDING (coppa_verified=0) and are gated from tutoring until per-child
        # consent is verified; the downstream gate enforces this.
        has_consent = False  # never granted at creation
        is_under_13 = calculated_age < 13

        age_verification_result = age_manager.verify_age_from_birthdate(
            birthdate=request.birthdate
            or f"{datetime.now(timezone.utc).year - calculated_age}-01-01",
            has_parental_consent=has_consent,
        )

        # CREATE PROFILE (COPPA-compliant)
        profile_manager = ProfileManager(auth_manager.db)
        profile = profile_manager.create_profile(
            parent_id=request.parent_id,
            name=request.name,
            age=calculated_age,
            grade=request.grade_level,
        )

        if not profile:
            raise HTTPException(status_code=400, detail="Failed to create profile")

        # UPDATE PROFILE WITH AGE VERIFICATION DATA
        if birthdate_to_store:
            auth_manager.db.execute_write(
                """
                UPDATE child_profiles
                SET encrypted_birthdate = ?,
                    birthdate = NULL,
                    parental_consent_given = ?,
                    parental_consent_date = ?,
                    parental_consent_method = ?,
                    coppa_verified = ?,
                    age_verified_at = ?
                WHERE profile_id = ?
                """,
                (
                    field_crypto.encrypt_birthdate(birthdate_to_store),
                    has_consent,
                    datetime.now(timezone.utc).isoformat() if has_consent else None,
                    "db_verified" if has_consent else None,
                    has_consent,  # not "is 13 or older": the age can be corrected
                    datetime.now(timezone.utc).isoformat(),
                    profile.profile_id,
                ),
            )
            forget_child_profile(profile.profile_id)

        # Audit log
        audit_log("create", "profile", profile.profile_id, session)

        logger.info(
            f"Profile created: {profile.profile_id!r} by {session.user_id!r}, "
            f"coppa_compliant={age_verification_result.is_compliant!r}"
        )

        return {
            **profile.to_dict(),
            "age_verification": {
                "age": age_verification_result.age,
                "is_under_13": age_verification_result.is_under_13,
                "coppa_compliant": age_verification_result.is_compliant,
                "has_parental_consent": age_verification_result.has_parental_consent,
                # Under-13 profiles are created pending per-child consent. The
                # client must complete /api/parental-consent/request + /verify
                # for THIS profile_id before the child can use the tutor.
                "requires_consent": is_under_13,
                "action_required": (
                    "complete_parental_consent_workflow" if is_under_13 else None
                ),
            },
        }

    except HTTPException:
        raise
    except AgeVerificationError as e:
        logger.error(f"Age verification failed: {e}")
        raise HTTPException(status_code=400, detail="Age verification failed")
    except ProfileValidationError as e:
        logger.warning(f"Profile validation failed: {e}")
        raise HTTPException(status_code=400, detail="Invalid profile data")
    except PermissionDeniedError as e:
        logger.warning(f"Permission denied creating profile: {e}")
        raise HTTPException(status_code=403, detail="Access denied")
    except ProfileError as e:
        logger.warning(f"Profile error during creation: {e}")
        raise HTTPException(status_code=400, detail="Profile operation failed")
    except DB_ERRORS as e:
        logger.error(f"Database error creating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error creating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{profile_id}")
def get_profile(profile_id: str, session: AuthSession = Depends(VerifyProfileAccess)):
    """
    Get child profile by ID

    [LOCKED] SECURED: Parents can only view their own children's profiles, admins can view all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)
        profile = profile_manager.get_profile(profile_id)

        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")

        # Audit log
        audit_log("read", "profile", profile_id, session)

        return profile.to_dict()

    except HTTPException:
        raise
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except DB_ERRORS as e:
        logger.error(f"Database error retrieving profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error retrieving profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/parent/{parent_id}")
def get_profiles_for_parent(
    parent_id: str,
    include_inactive: bool = False,
    session: AuthSession = Depends(VerifyParentAccess),
):
    """
    Get all profiles for a parent

    [LOCKED] SECURED: Parents can only view their own children, admins can view all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)
        profiles = profile_manager.get_profiles_by_parent(parent_id)

        # Filter by active status if requested
        if not include_inactive:
            profiles = [p for p in profiles if p.is_active]

        # Audit log
        audit_log("read", "parent_profiles", parent_id, session)

        return {"profiles": [p.to_dict() for p in profiles], "count": len(profiles)}

    except HTTPException:
        raise
    except DB_ERRORS as e:
        logger.error(f"Database error retrieving profiles: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error retrieving profiles: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/parent/{parent_id}/upcoming-deletions")
def get_upcoming_deletions(
    parent_id: str,
    session: AuthSession = Depends(VerifyParentAccess),
):
    """
    What the scheduled cleanup will delete soon about this parent's children

    [LOCKED] SECURED: Parents can only ask about their own children, admins about all
    """
    try:
        deletions = retention.upcoming(auth_manager.db, parent_id)
    except DB_ERRORS as e:
        logger.error(f"Database error reading upcoming deletions: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    audit_log("read", "upcoming_deletions", parent_id, session)
    return {"deletions": deletions}


@router.patch("/{profile_id}")
def update_profile(
    profile_id: str,
    request: UpdateProfileRequest,
    session: AuthSession = Depends(VerifyProfileAccess),
    rate_limit_info: dict = Depends(check_profile_rate_limit),
):
    """
    Update child profile

    [LOCKED] SECURED: Parents can only update their own children's profiles, admins can update all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)

        # Build kwargs, filtering out None values
        update_fields: Dict[str, Any] = {}
        if request.name is not None:
            update_fields["name"] = request.name
        if request.age is not None:
            update_fields["age"] = request.age
        if request.grade_level is not None:
            update_fields["grade_level"] = request.grade_level
        if request.model_role is not None:
            update_fields["model_role"] = request.model_role
        if request.daily_time_limit_minutes is not None:
            update_fields["daily_time_limit_minutes"] = request.daily_time_limit_minutes
        if request.is_active is not None:
            update_fields["is_active"] = request.is_active

        profile_manager.update_profile(profile_id=profile_id, **update_fields)

        # Audit log
        audit_log("update", "profile", profile_id, session)

        # Return updated profile
        profile = profile_manager.get_profile(profile_id)
        return profile.to_dict()

    except HTTPException:
        raise
    except ProfileValidationError as e:
        logger.warning(f"Profile validation failed: {e}")
        raise HTTPException(status_code=400, detail="Invalid profile data")
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except PermissionDeniedError as e:
        logger.warning(f"Permission denied updating profile: {e}")
        raise HTTPException(status_code=403, detail="Access denied")
    except ProfileError as e:
        logger.warning(f"Profile error during update: {e}")
        raise HTTPException(status_code=400, detail="Profile operation failed")
    except DB_ERRORS as e:
        logger.error(f"Database error updating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error updating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/{profile_id}")
def deactivate_profile(
    profile_id: str, session: AuthSession = Depends(VerifyProfileAccess)
):
    """
    Deactivate child profile (soft delete)

    [LOCKED] SECURED: Parents can only deactivate their own children's profiles, admins can deactivate all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)
        profile_manager.deactivate_profile(profile_id)

        # Audit log
        audit_log("delete", "profile", profile_id, session)

        return {"status": "success", "message": "Profile deactivated"}

    except HTTPException:
        raise
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found for deactivation: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except PermissionDeniedError as e:
        logger.warning(f"Permission denied deactivating profile: {e}")
        raise HTTPException(status_code=403, detail="Access denied")
    except ProfileError as e:
        logger.warning(f"Profile error during deactivation: {e}")
        raise HTTPException(status_code=400, detail="Profile operation failed")
    except DB_ERRORS as e:
        logger.error(f"Database error deactivating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error deactivating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/{profile_id}/reactivate")
def reactivate_profile(
    profile_id: str, session: AuthSession = Depends(VerifyProfileAccess)
):
    """
    Reactivate a previously deactivated child profile.

    [LOCKED] SECURED: Parents can only reactivate their own children's profiles, admins can reactivate all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)
        profile_manager.reactivate_profile(profile_id)

        audit_log("reactivate", "profile", profile_id, session)

        profile = profile_manager.get_profile(profile_id)
        return {
            "status": "success",
            "message": "Profile reactivated",
            "profile": profile.to_dict() if profile else None,
        }

    except HTTPException:
        raise
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found for reactivation: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except PermissionDeniedError as e:
        logger.warning(f"Permission denied reactivating profile: {e}")
        raise HTTPException(status_code=403, detail="Access denied")
    except ProfileError as e:
        logger.warning(f"Profile error during reactivation: {e}")
        raise HTTPException(status_code=400, detail="Profile operation failed")
    except DB_ERRORS as e:
        logger.error(f"Database error reactivating profile: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error reactivating profile: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{profile_id}/stats")
def get_profile_statistics(
    profile_id: str, session: AuthSession = Depends(VerifyProfileAccess)
):
    """
    Get usage statistics for a profile

    [LOCKED] SECURED: Parents can only view their own children's stats, admins can view all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)
        profile = profile_manager.get_profile(profile_id)

        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")

        # Build stats from profile data (total_sessions, total_questions are on the profile)
        stats = {
            "profile_id": profile.profile_id,
            "name": profile.name,
            "total_sessions": profile.total_sessions,
            "total_questions": profile.total_questions,
            "last_active": profile.last_active,
            "is_active": profile.is_active,
        }

        # Audit log
        audit_log("read", "profile_stats", profile_id, session)

        return stats

    except HTTPException:
        raise
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found for stats: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except DB_ERRORS as e:
        logger.error(f"Database error retrieving profile stats: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error retrieving profile stats: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _study_notes_for_export(
    study_vault: "StudyVault", profile_id: str
) -> Tuple[List[Dict[str, Any]], int]:
    """Every study note of a child, newest first, and how many could not be read.

    list_notes reads only the top of a child's folder. SilverBullet also makes
    subfolders, such as "Math/Fractions.md", and those notes are the child's data
    too. A note in one is known by its path inside the child's folder.
    """

    def entry(note: "VaultNote", note_id: str) -> Dict[str, Any]:
        return {
            "note_id": note_id,
            "title": note.title,
            "subject": note.subject,
            "tags": list(note.tags),
            "updated_at": note.updated_at,
            "content": note.content,
        }

    # list_notes has each note in full. Do not read them again by note_id:
    # get_note rewrites a name such as "My Notes" and then finds no file.
    notes = [entry(note, note.note_id) for note in study_vault.list_notes(profile_id)]
    unread = 0
    folder = (study_vault.root_dir / study_vault.folder_of(profile_id)).resolve()
    # files() walks the whole folder and leaves out links.
    for path, _ in study_vault.files(profile_id):
        inside = path.relative_to(folder)
        hidden = any(part.startswith((".", "_")) for part in inside.parts)
        if len(inside.parts) < 2 or path.suffix != ".md" or hidden:
            continue
        try:
            # The vault's own reader, so that a note reads the same in any folder.
            note = study_vault._read_note_file(  # pylint: disable=protected-access
                profile_id, path
            )
        except (OSError, UnicodeDecodeError):
            note = None
        if note is None:
            unread += 1
            continue
        notes.append(entry(note, inside.with_suffix("").as_posix()))
    notes.sort(key=lambda note: note["updated_at"], reverse=True)
    return notes, unread


@router.get("/{profile_id}/export")
def export_profile_data(
    profile_id: str, session: AuthSession = Depends(VerifyProfileAccess)
):
    """
    Export all child data in machine-readable JSON format

    **COPPA/FERPA Compliance: Right to Data Portability**

    Returns an export of what a parent may see, including:
    - Profile information
    - All conversation history with messages
    - Safety incidents
    - Usage statistics
    - Export metadata (date, format version)

    It is read from snflwr.ai's own records only. The chat page (Open WebUI) also has
    chats that were never checked, or that are held back because a child reported harm
    by someone at home, so its copy must not be added here.

    [LOCKED] SECURED: Parents can only export their own children's data, admins can export all
    """
    try:
        profile_manager = ProfileManager(auth_manager.db)

        # Get profile
        profile = profile_manager.get_profile(profile_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")

        # Get all conversations and messages
        conversations = conversation_store.get_profile_conversations(profile_id)
        conversations_data = []
        for conv in conversations:
            messages = conversation_store.get_conversation_messages(
                conv.conversation_id
            )
            conversations_data.append(
                {
                    "conversation_id": conv.conversation_id,
                    "subject_area": conv.subject_area,
                    "created_at": conv.created_at.isoformat(),
                    "updated_at": (
                        conv.updated_at.isoformat() if conv.updated_at else None
                    ),
                    "message_count": conv.message_count,
                    "messages": [msg.to_dict() for msg in messages],
                }
            )

        # Get safety incidents (use large days window to get all history)
        incidents_list = incidents_shown_to(
            incident_logger.get_profile_incidents(profile_id, days=3650),
            auth_manager.db,
            profile_id,
            session.user_id,
        )
        incidents = [
            i.to_dict() if hasattr(i, "to_dict") else i for i in incidents_list
        ]

        # Get usage statistics from profile data
        stats = {
            "total_sessions": profile.total_sessions,
            "total_questions": profile.total_questions,
            "last_active": profile.last_active,
        }

        # Include Study Vault notes (COPPA/FERPA Right to Data Portability)
        vault_notes_data: List[Dict[str, Any]] = []
        vault_notes_read = True
        vault_notes_unread = 0
        try:
            from core.study_vault import study_vault

            vault_notes_data, vault_notes_unread = _study_notes_for_export(
                study_vault, profile_id
            )
        except Exception as vault_err:
            # The rest of the data is still given, and the file says what is missing.
            vault_notes_read = False
            vault_notes_data = []
            logger.error(
                f"Could not include Study Vault notes in export for {sanitize_log_value(profile_id)!r}: {vault_err}"
            )

        # Build comprehensive export
        export_data = {
            "note": EXPORT_NOTE,
            # Profile information
            "profile": profile.to_dict(),
            # Conversation history
            "conversations": conversations_data,
            "total_conversations": len(conversations_data),
            # Safety incidents
            "safety_incidents": incidents,
            "total_incidents": len(incidents),
            # Study Vault academic notes
            "study_vault_notes": vault_notes_data,
            "total_vault_notes": len(vault_notes_data),
            # Usage statistics
            "usage_statistics": stats,
            # Export metadata
            "export_metadata": {
                "export_date": datetime.now(timezone.utc).isoformat(),
                "export_format_version": "1.1",
                "exported_by": session.user_id,
                "data_types_included": [
                    "profile",
                    "conversations",
                    "safety_incidents",
                    "study_vault_notes",
                    "usage_statistics",
                ],
            },
        }
        if not vault_notes_read:
            # An empty list alone would say that the child has no notes.
            export_data["study_vault_notes_error"] = (
                "snflwr.ai could not read the study notes, so this file has none of "
                "them. Make the export again once the notes can be read."
            )
            export_data["export_metadata"]["data_types_included"].remove(
                "study_vault_notes"
            )
        elif vault_notes_unread:
            logger.error(
                f"{vault_notes_unread} Study Vault note(s) could not be read for the export of {sanitize_log_value(profile_id)!r}"
            )
            export_data["study_vault_notes_error"] = (
                f"snflwr.ai could not read {vault_notes_unread} of the study notes, "
                "so this file does not have them. Make the export again once the "
                "notes can be read."
            )

        # Audit log
        audit_log("export", "profile_data", profile_id, session)

        logger.info(
            f"Data export completed for profile {sanitize_log_value(profile_id)!r} by {sanitize_log_value(session.user_id)!r}"
        )

        # Return as downloadable JSON file
        return JSONResponse(
            content=export_data,
            headers={
                "Content-Disposition": f"attachment; filename=child_data_{re.sub(r'[^a-zA-Z0-9_-]', '_', profile.name)}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.json"
            },
        )

    except HTTPException:
        raise
    except ProfileNotFoundError as e:
        logger.warning(f"Profile not found for export: {e}")
        raise HTTPException(status_code=404, detail="Profile not found")
    except DB_ERRORS as e:
        logger.error(f"Database error exporting profile data: {e}")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    except Exception as e:
        logger.exception(f"Unexpected error exporting profile data: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
