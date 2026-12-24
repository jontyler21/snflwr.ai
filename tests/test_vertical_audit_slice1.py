"""Regression tests for Vertical Audit Slice 1: Auth, COPPA Consent & Profile Lifecycle."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.age_verification import AgeVerificationManager
from core.authentication import AuthenticationManager
from core.study_vault import StudyVault
from storage.database import DatabaseManager


@pytest.fixture()
def real_db(tmp_path):
    """Real SQLite DatabaseManager (returns dict rows, catching tuple-unpacking bugs)."""
    db_file = tmp_path / "slice1.db"
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    db.initialize_database()
    yield db
    db.close()


def test_reset_password_with_token_handles_real_dict_rows_and_invalidates_sessions(real_db):
    auth = AuthenticationManager(db_manager=real_db)
    ok, parent_id = auth.create_parent_account(
        username="reset_parent@example.com",
        password="OldStrongPassword1!",
        email="reset_parent@example.com",
    )
    assert ok and parent_id

    # Login to create an active session token
    ok_login, session_data = auth.authenticate_parent(
        "reset_parent@example.com", "OldStrongPassword1!"
    )
    assert ok_login and session_data
    old_session_token = session_data["session_token"]

    # Generate reset token
    ok_tok, reset_tok, err = auth.generate_password_reset_token("reset_parent@example.com")
    assert ok_tok and reset_tok and err is None

    # Execute real reset against SQLite dict rows
    ok_reset, reset_err = auth.reset_password_with_token(reset_tok, "NewStrongPassword2@")
    assert ok_reset, f"Password reset failed: {reset_err}"

    # Replay must fail
    ok_replay, _ = auth.reset_password_with_token(reset_tok, "AnotherPassword3#")
    assert not ok_replay

    # Old session must be invalidated
    still_valid, _ = auth.validate_session(old_session_token)
    assert not still_valid

    # Old password fails, new password succeeds
    ok_old, _ = auth.authenticate_parent("reset_parent@example.com", "OldStrongPassword1!")
    assert not ok_old
    ok_new, new_sess = auth.authenticate_parent("reset_parent@example.com", "NewStrongPassword2@")
    assert ok_new and new_sess


def test_verify_email_token_handles_real_dict_rows_and_marks_verified(real_db):
    auth = AuthenticationManager(db_manager=real_db)
    ok, parent_id = auth.create_parent_account(
        username="verify_parent@example.com",
        password="ValidStrongPassword1!",
        email="verify_parent@example.com",
    )
    assert ok and parent_id

    ok_gen, verify_tok, err = auth.generate_verification_token(parent_id)
    assert ok_gen and verify_tok and err is None

    ok_ver, ver_uid, ver_err = auth.verify_email_token(verify_tok)
    assert ok_ver and ver_uid == parent_id and ver_err is None

    info = auth.get_user_info(parent_id)
    assert info["email_verified"] is True

    # Replay must fail
    ok_rep, _, _ = auth.verify_email_token(verify_tok)
    assert not ok_rep


def test_revoke_parental_consent_wipes_study_vault_on_disk(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    auth = AuthenticationManager(db_manager=real_db)
    ok, parent_id = auth.create_parent_account(
        username="coppa_parent@example.com",
        password="CoppaStrongPassword1!",
        email="coppa_parent@example.com",
    )
    assert ok and parent_id

    profile_id = secrets.token_hex(16)
    now = datetime.now(timezone.utc).isoformat()
    real_db.execute_write(
        """
        INSERT INTO child_profiles
        (profile_id, parent_id, name, age, grade, created_at, coppa_verified)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (profile_id, parent_id, "Maya", 9, "4", now, 1),
    )

    vault = StudyVault(root_dir=tmp_path / "vault")
    saved, validation = vault.save_note(
        profile_id=profile_id,
        title="Fractions",
        subject="Math",
        content="1/2 + 1/4 = 3/4",
    )
    assert saved is not None and validation.allowed
    assert (tmp_path / "vault" / profile_id).exists()

    age_mgr = AgeVerificationManager(real_db)
    with patch("core.child_deletion.study_vault", vault):
        revoked = age_mgr.revoke_parental_consent(
            profile_id=profile_id, parent_id=parent_id, reason="COPPA test"
        )

    assert revoked.notes_removed
    assert not (tmp_path / "vault" / profile_id).exists()
    assert real_db.execute_query(
        "SELECT 1 FROM child_profiles WHERE profile_id = ?", (profile_id,)
    ) == []


def test_profile_export_includes_study_vault_notes(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    from api.routes.profiles import export_profile_data
    from core.authentication import AuthSession

    vault = StudyVault(root_dir=tmp_path / "vault")
    profile_id = "prof-export-001"
    vault.save_note(
        profile_id=profile_id,
        title="Cells",
        subject="Biology",
        content="Mitochondria :: Powerhouse of the cell",
    )

    fake_profile = MagicMock()
    fake_profile.profile_id = profile_id
    fake_profile.name = "Sam"
    fake_profile.total_sessions = 2
    fake_profile.total_questions = 10
    fake_profile.last_active = None
    fake_profile.to_dict.return_value = {"profile_id": profile_id, "name": "Sam"}

    session = AuthSession(
        session_token="tok",
        user_id="parent-1",
        role="parent",
    )

    with (
        patch("api.routes.profiles.ProfileManager") as mock_pm_cls,
        patch("api.routes.profiles.conversation_store") as mock_cs,
        patch("api.routes.profiles.incident_logger") as mock_il,
        patch("api.routes.profiles.audit_log"),
        patch("core.study_vault.study_vault", vault),
    ):
        mock_pm_cls.return_value.get_profile.return_value = fake_profile
        mock_cs.get_profile_conversations.return_value = []
        mock_il.get_profile_incidents.return_value = []

        resp = export_profile_data(profile_id, session=session)

    import json

    payload = json.loads(resp.body.decode())
    assert payload["total_vault_notes"] == 1
    assert payload["study_vault_notes"][0]["title"] == "Cells"
    assert "Mitochondria" in payload["study_vault_notes"][0]["content"]
    assert "study_vault_notes" in payload["export_metadata"]["data_types_included"]
