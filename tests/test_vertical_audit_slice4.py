"""Regression tests for Vertical Audit Slice 4: Admin hard-delete Study Vault wipes & RBAC."""

import secrets
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from api.routes.admin.accounts import batch_delete_accounts, delete_account
from api.routes.admin.profiles import batch_delete_profiles, delete_profile
from core.authentication import AuthSession
from core.study_vault import StudyVault
from storage.database import DatabaseManager


@pytest.fixture()
def real_db(tmp_path):
    db_file = tmp_path / "slice4.db"
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    db.initialize_database()
    yield db
    db.close()


def _admin_session():
    return AuthSession(user_id="admin-1", role="admin", session_token="tok-admin")


def _seed_family(db, tmp_path):
    now = datetime.now(timezone.utc).isoformat()
    parent_id = secrets.token_hex(16)
    profile_id = secrets.token_hex(16)
    db.execute_write(
        """
        INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at, role)
        VALUES (?, ?, ?, ?, ?, 'parent')
        """,
        (parent_id, f"fam_{parent_id[:8]}@example.com", "hash", secrets.token_hex(8), now),
    )
    db.execute_write(
        """
        INSERT INTO child_profiles
        (profile_id, parent_id, name, age, grade, created_at, coppa_verified)
        VALUES (?, ?, ?, ?, ?, ?, 1)
        """,
        (profile_id, parent_id, "Nora", 11, "6", now),
    )
    vault = StudyVault(root_dir=tmp_path / "vault")
    saved, val = vault.save_note(
        profile_id=profile_id,
        title="Ecosystems",
        subject="Science",
        content="Producers make energy via photosynthesis.",
    )
    assert saved is not None and val.allowed
    return parent_id, profile_id, vault


@pytest.mark.asyncio
async def test_admin_delete_profile_wipes_study_vault(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    _, profile_id, vault = _seed_family(real_db, tmp_path)
    assert (tmp_path / "vault" / profile_id).exists()

    with (
        patch("api.routes.admin.DatabaseManager", return_value=real_db),
        patch("api.routes.admin.audit_log"),
        patch("core.child_deletion.study_vault", vault),
    ):
        res = await delete_profile(profile_id, session=_admin_session())

    assert res["success"] is True
    assert not (tmp_path / "vault" / profile_id).exists()


@pytest.mark.asyncio
async def test_admin_batch_delete_profiles_wipes_study_vault(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    _, profile_id, vault = _seed_family(real_db, tmp_path)
    assert (tmp_path / "vault" / profile_id).exists()

    with (
        patch("api.routes.admin.DatabaseManager", return_value=real_db),
        patch("api.routes.admin.audit_log"),
        patch("core.child_deletion.study_vault", vault),
    ):
        res = await batch_delete_profiles([profile_id], session=_admin_session())

    assert res["success"] is True
    assert not (tmp_path / "vault" / profile_id).exists()


@pytest.mark.asyncio
async def test_admin_delete_account_cascades_study_vault_wipe(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    parent_id, profile_id, vault = _seed_family(real_db, tmp_path)
    assert (tmp_path / "vault" / profile_id).exists()

    with (
        patch("api.routes.admin.DatabaseManager", return_value=real_db),
        patch("api.routes.admin.audit_log"),
        patch("core.child_deletion.study_vault", vault),
    ):
        res = await delete_account(parent_id, session=_admin_session())

    assert res["success"] is True
    assert not (tmp_path / "vault" / profile_id).exists()


@pytest.mark.asyncio
async def test_admin_batch_delete_accounts_cascades_study_vault_wipe(real_db, tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    parent_id, profile_id, vault = _seed_family(real_db, tmp_path)
    assert (tmp_path / "vault" / profile_id).exists()

    with (
        patch("api.routes.admin.DatabaseManager", return_value=real_db),
        patch("api.routes.admin.audit_log"),
        patch("core.child_deletion.study_vault", vault),
    ):
        res = await batch_delete_accounts([parent_id], session=_admin_session())

    assert res["success"] is True
    assert not (tmp_path / "vault" / profile_id).exists()
