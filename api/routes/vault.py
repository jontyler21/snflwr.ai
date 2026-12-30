"""Academic Study Vault API Routes (/api/vault).

Exposes parent/admin CRUD, working-memory search preview, and COPPA full-vault
deletion over the SilverBullet-compatible Markdown vault (`core/study_vault.py`).

[LOCKED] SECURED:
- All routes require authentication (`get_current_session`).
- Per-profile routes enforce parent-owns-child or admin authorization via
  `VerifyProfileAccess`.
- Every write runs NY S9051B personal-disclosure & Stage 3 safety validation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.middleware.auth import (
    VerifyProfileAccess,
    audit_log,
    get_current_session,
    is_genuine_admin,
)
from core.authentication import AuthSession, auth_manager
from core.study_vault import (
    ALLOWED_SUBJECTS,
    MAX_NOTE_BODY_CHARS,
    MAX_NOTE_TITLE_CHARS,
    study_vault,
)
from utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()


class VaultNoteRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=MAX_NOTE_TITLE_CHARS)
    content: str = Field(..., min_length=1, max_length=MAX_NOTE_BODY_CHARS)
    subject: str = Field(default="general", max_length=40)
    tags: List[str] = Field(default_factory=list, max_length=12)
    # The name of the note's file, which a parent may have written by hand.
    note_id: Optional[str] = Field(default=None, max_length=1024)


def vault_status_for(session: AuthSession) -> Dict[str, Any]:
    """The vault's settings, with counts of the notes that this adult may read."""
    if is_genuine_admin(session):
        return study_vault.status()
    children = auth_manager.db.execute_query(
        "SELECT profile_id FROM child_profiles WHERE parent_id = ?", (session.user_id,)
    )
    return study_vault.status([child["profile_id"] for child in children])


@router.get("/status")
def get_vault_status(
    auth_session: AuthSession = Depends(get_current_session),
) -> Dict[str, Any]:
    """Return Study Vault configuration, SilverBullet link, and compliance mode."""
    info = vault_status_for(auth_session)
    info["allowed_subjects"] = list(ALLOWED_SUBJECTS)
    return info


@router.get("/{profile_id}/notes")
async def list_profile_notes(
    profile_id: str,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """List all Markdown study notes in a child's vault (including SilverBullet edits)."""
    notes = study_vault.list_notes(profile_id)
    return {
        "profile_id": profile_id,
        "count": len(notes),
        "notes": [n.to_dict() for n in notes],
        "silverbullet_url": study_vault.status()["silverbullet_url"],
    }


@router.get("/{profile_id}/search")
async def search_profile_vault(
    profile_id: str,
    q: str = Query(..., min_length=1, max_length=400),
    max_notes: int = Query(default=3, ge=1, le=10),
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Preview which academic notes the tutor's working memory retrieves for a query."""
    hits = study_vault.retrieve_context(profile_id, q, max_notes=max_notes)
    return {
        "profile_id": profile_id,
        "query": q,
        "count": len(hits),
        "hits": [
            {
                "note_id": h.note.note_id,
                "title": h.note.title,
                "subject": h.note.subject,
                "score": h.score,
                "excerpt": h.excerpt,
            }
            for h in hits
        ],
    }


@router.get("/{profile_id}/notes/{note_id:path}")
async def get_profile_note(
    profile_id: str,
    note_id: str,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Read a single study note from a child's vault."""
    note = study_vault.get_note(profile_id, note_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Study note not found")
    return note.to_dict()


@router.post("/{profile_id}/notes", status_code=201)
async def save_profile_note(
    profile_id: str,
    body: VaultNoteRequest,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Create or update an academic Markdown note (validated for S9051B & safety)."""
    saved, validation = study_vault.save_note(
        profile_id,
        title=body.title,
        content=body.content,
        subject=body.subject,
        tags=body.tags,
        note_id=body.note_id,
    )
    if not validation.allowed or saved is None:
        raise HTTPException(
            status_code=422,
            detail={
                "message": validation.reason,
                "category": validation.category,
            },
        )
    # Without the note's id, which is made from its title: the audit log outlives the
    # child's data.
    audit_log("vault_save_note", "vault", profile_id, auth_session)
    return saved.to_dict()


@router.delete("/{profile_id}/notes/{note_id:path}")
async def delete_profile_note(
    profile_id: str,
    note_id: str,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Delete one study note from a child's vault."""
    deleted = study_vault.delete_note(profile_id, note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Study note not found")
    audit_log("vault_delete_note", "vault", profile_id, auth_session)
    return {"deleted": True, "profile_id": profile_id, "note_id": note_id}


@router.delete("/{profile_id}")
async def wipe_profile_vault(
    profile_id: str,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Wipe a child's entire Study Vault (COPPA right to delete)."""
    try:
        removed = study_vault.wipe_profile_vault(profile_id)
    except OSError as e:
        logger.error("Study Vault not wiped: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Some notes could not be deleted. Try again, or ask whoever runs "
            "snflwr.ai to look at the log.",
        )
    audit_log("vault_wipe_profile", "vault", profile_id, auth_session)
    return {"wiped": True, "profile_id": profile_id, "notes_removed": removed}


@router.get("/{profile_id}/flashcards")
async def list_profile_flashcards(
    profile_id: str,
    auth_session: AuthSession = Depends(VerifyProfileAccess),
) -> Dict[str, Any]:
    """Preview spaced-repetition flashcards generated from compliant study notes."""
    from core.study_vault import collect_profile_flashcards

    cards = collect_profile_flashcards(profile_id, vault=study_vault)
    return {
        "profile_id": profile_id,
        "count": len(cards),
        "flashcards": [c.to_dict() for c in cards],
    }


@router.get("/{profile_id}/flashcards/export")
async def export_profile_flashcards(
    profile_id: str,
    format: str = Query(default="apkg", pattern="^(apkg|anki_tsv)$"),
    auth_session: AuthSession = Depends(VerifyProfileAccess),
):
    """Export compliant Study Vault flashcards as an Anki `.apkg` or `.tsv` deck."""
    from fastapi.responses import Response

    from core.study_vault import (
        collect_profile_flashcards,
        export_flashcards_apkg,
        export_flashcards_tsv,
    )

    cards = collect_profile_flashcards(profile_id, vault=study_vault)
    if not cards:
        raise HTTPException(
            status_code=404,
            detail="No compliant academic study notes available to export as flashcards.",
        )

    safe_slug = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in profile_id)[
        :32
    ]
    audit_log(
        "vault_export_flashcards", "vault", f"{profile_id}:{format}", auth_session
    )

    if format == "anki_tsv":
        tsv = export_flashcards_tsv(cards)
        return Response(
            content=tsv.encode("utf-8"),
            media_type="text/tab-separated-values; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="snflwr-{safe_slug}-flashcards.tsv"'
            },
        )

    apkg_bytes = export_flashcards_apkg(
        cards, deck_name=f"snflwr.ai Study Vault ({safe_slug})"
    )
    return Response(
        content=apkg_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="snflwr-{safe_slug}-deck.apkg"'
        },
    )
