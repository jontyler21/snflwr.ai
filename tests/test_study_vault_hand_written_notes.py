"""Notes a parent wrote by hand, in SilverBullet or another editor.

Their names can have capitals and spaces, they can sit in subfolders, and an
editor can save them in an encoding other than UTF-8.
"""

import json
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import VerifyProfileAccess
from api.routes import vault as vault_routes
from api.routes.profiles import export_profile_data
from api.routes.vault import VaultNoteRequest
from core.authentication import AuthSession
from core.study_vault import StudyVault

PROFILE_ID = "prof-hand-written"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    return StudyVault(root_dir=tmp_path / "vault")


def _write(vault, filename, text, encoding="utf-8"):
    path = vault.root_dir / PROFILE_ID / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


def _found(vault, question):
    return [hit.note.note_id for hit in vault.retrieve_context(PROFILE_ID, question)]


@pytest.mark.parametrize("encoding", ["latin-1", "utf-16"])
def test_a_note_that_is_not_utf8_does_not_stop_the_other_notes(vault, encoding):
    _write(vault, "fractions.md", "A fraction is a part of a whole.")
    _write(vault, "french.md", "Fraction in French: la fraction décimale.", encoding)

    assert _found(vault, "What is a fraction?") == ["fractions"]


def test_the_parent_sees_why_the_tutor_skips_a_note(vault):
    _write(vault, "french.md", "Le café est chaud.", "latin-1")

    (note,) = vault.list_notes(PROFILE_ID)

    assert not note.compliant
    assert "UTF-8" in note.compliance_note
    assert "est chaud" in note.content


def test_a_listed_note_can_be_opened_by_its_id(vault):
    _write(vault, "My Notes.md", "Volcanoes erupt molten rock.")

    (listed,) = vault.list_notes(PROFILE_ID)
    opened = vault.get_note(PROFILE_ID, listed.note_id)

    assert opened is not None
    assert opened.content == "Volcanoes erupt molten rock."


def test_deleting_a_note_removes_that_file_and_no_other(vault):
    by_hand = _write(vault, "My Notes.md", "Volcanoes erupt molten rock.")
    other = _write(vault, "my-notes.md", "Rivers flow to the sea.")

    assert vault.delete_note(PROFILE_ID, "My Notes") is True

    assert not by_hand.exists()
    assert other.exists()


def test_deleting_a_note_that_is_already_gone_removes_nothing(vault):
    other = _write(vault, "my-notes.md", "Rivers flow to the sea.")

    # A second press of Delete, or a list that was loaded a while ago.
    assert vault.delete_note(PROFILE_ID, "My Notes") is False
    assert vault.get_note(PROFILE_ID, "My Notes") is None

    assert other.exists()


def test_editing_a_note_changes_that_note(vault):
    by_hand = _write(vault, "My Notes.md", "Volcanoes erupt molten rock.")

    saved, validation = vault.save_note(
        PROFILE_ID,
        title="My Notes",
        content="Magma is molten rock under the ground.",
        note_id="My Notes",
    )

    assert validation.allowed
    assert saved.note_id == "My Notes"
    assert "Magma" in by_hand.read_text(encoding="utf-8")
    assert [note.note_id for note in vault.list_notes(PROFILE_ID)] == ["My Notes"]


def test_editing_a_note_that_is_gone_does_not_overwrite_another(vault):
    other = _write(vault, "my-notes.md", "Rivers flow to the sea.")

    saved, validation = vault.save_note(
        PROFILE_ID,
        title="My Notes",
        content="Magma is molten rock under the ground.",
        note_id="My Notes",
    )

    assert saved is None
    assert validation.category == "note_not_found"
    assert other.read_text(encoding="utf-8") == "Rivers flow to the sea."


def test_a_new_note_still_gets_a_tidy_file_name(vault):
    saved, _ = vault.save_note(
        PROFILE_ID, title="Cell Biology!", content="Cells have a nucleus."
    )
    named, _ = vault.save_note(
        PROFILE_ID,
        title="Osmosis",
        content="Water crosses a membrane.",
        note_id="Unit 3 Osmosis",
    )

    assert saved.filename == "cell-biology.md"
    assert named.filename == "unit-3-osmosis.md"


@pytest.mark.parametrize(
    "note_id",
    [
        "../other-child/secret",
        "/etc/hostname",
        ".hidden",
        "_private",
        "",
        "a" * 5000,
        "nul\0byte",
    ],
)
def test_an_id_cannot_reach_a_file_that_is_not_a_listed_note(vault, note_id):
    other = vault.root_dir / "other-child"
    other.mkdir(parents=True)
    (other / "secret.md").write_text("Not yours.", encoding="utf-8")
    hidden = _write(vault, ".hidden.md", "Hidden.")
    private = _write(vault, "_private.md", "Private.")

    assert vault.get_note(PROFILE_ID, note_id) is None
    assert vault.delete_note(PROFILE_ID, note_id) is False
    assert (other / "secret.md").exists()
    assert hidden.exists() and private.exists()


def test_the_api_takes_the_id_of_a_note_with_a_long_name():
    name = "Everything we learned about volcanoes, earthquakes and plate tectonics"

    request = VaultNoteRequest(title="Volcanoes", content="Magma.", note_id=name)

    assert request.note_id == name


def test_the_tutor_gets_a_note_in_a_subfolder(vault):
    _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")

    assert _found(vault, "What is a fraction?") == ["Math/Fractions"]


def test_notes_in_subfolders_are_listed_and_counted(vault):
    _write(vault, "cells.md", "Mitochondria make energy.")
    _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")
    _write(vault, "Science/Space stuff/Mars.md", "Mars is a rocky planet.")

    assert sorted(note.note_id for note in vault.list_notes(PROFILE_ID)) == [
        "Math/Fractions",
        "Science/Space stuff/Mars",
        "cells",
    ]
    assert vault.status()["total_notes"] == 3


def test_links_and_hidden_folders_are_not_read(vault, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("A fraction of a secret.", encoding="utf-8")
    trashed = _write(vault, ".trash/old.md", "A fraction, deleted long ago.")
    _write(vault, "_plug/settings.md", "A fraction of the editor settings.")
    _write(vault, "Math/_draft.md", "A draft about a fraction.")
    (vault.root_dir / PROFILE_ID / "linked").symlink_to(outside)
    (vault.root_dir / PROFILE_ID / "Math" / "linked.md").symlink_to(
        outside / "secret.md"
    )

    assert vault.list_notes(PROFILE_ID) == []
    for note_id in (".trash/old", "linked/secret", "Math/linked", "Math/_draft"):
        assert vault.get_note(PROFILE_ID, note_id) is None
        assert vault.delete_note(PROFILE_ID, note_id) is False
    assert (outside / "secret.md").exists()
    assert trashed.exists()


def test_a_note_in_a_subfolder_is_opened_edited_and_deleted(vault):
    path = _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")

    assert vault.get_note(PROFILE_ID, "Math/Fractions").title == "Fractions"
    saved, _ = vault.save_note(
        PROFILE_ID,
        title="Fractions",
        content="Halves and quarters are fractions.",
        note_id="Math/Fractions",
    )
    assert saved.note_id == "Math/Fractions"
    assert "Halves" in path.read_text(encoding="utf-8")
    assert vault.delete_note(PROFILE_ID, "Math/Fractions") is True
    assert not path.exists()


def test_a_missing_note_in_a_subfolder_never_stands_for_another(vault):
    other = _write(vault, "math-fractions.md", "Keep me.")

    assert vault.get_note(PROFILE_ID, "Math/Fractions") is None
    assert vault.delete_note(PROFILE_ID, "Math/Fractions") is False
    saved, validation = vault.save_note(
        PROFILE_ID,
        title="Fractions",
        content="Halves and quarters.",
        note_id="Math/Fractions",
    )

    assert saved is None
    assert validation.category == "note_not_found"
    assert other.read_text(encoding="utf-8") == "Keep me."


def test_notes_in_subfolders_count_toward_the_limit(vault, monkeypatch):
    monkeypatch.setattr("core.study_vault.MAX_NOTES_PER_PROFILE", 2)
    _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")
    _write(vault, "Math/Decimals.md", "A decimal uses a point.")

    saved, validation = vault.save_note(
        PROFILE_ID, title="Cells", content="Cells have a nucleus."
    )

    assert saved is None
    assert validation.category == "limit_exceeded"


def test_the_dashboard_opens_and_deletes_a_note_in_a_subfolder(vault, monkeypatch):
    monkeypatch.setattr(vault_routes, "study_vault", vault)
    monkeypatch.setattr(vault_routes, "audit_log", lambda *args, **kwargs: None)
    app = FastAPI()
    app.include_router(vault_routes.router, prefix="/api/vault")
    app.dependency_overrides[VerifyProfileAccess] = lambda: AuthSession(
        user_id="parent-1", role="parent", session_token="tok"
    )
    client = TestClient(app)
    path = _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")
    # As the dashboard writes it, with encodeURIComponent.
    url = f"/api/vault/{PROFILE_ID}/notes/{quote('Math/Fractions', safe='')}"

    assert client.get(url).json()["content"] == "A fraction is a part of a whole."
    assert client.delete(url).status_code == 200
    assert not path.exists()


def test_a_parents_export_holds_the_notes_in_subfolders(vault):
    _write(vault, "cells.md", "Mitochondria make energy.")
    _write(vault, "Math/Fractions.md", "A fraction is a part of a whole.")
    profile = MagicMock(total_sessions=0, total_questions=0, last_active=None)
    profile.name = "Sam"
    profile.to_dict.return_value = {"profile_id": PROFILE_ID, "name": "Sam"}
    parent = AuthSession(user_id="parent-1", role="parent", session_token="tok")

    with (
        patch("api.routes.profiles.ProfileManager") as manager,
        patch("api.routes.profiles.conversation_store") as conversations,
        patch("api.routes.profiles.incident_logger") as incidents,
        patch("api.routes.profiles.auth_manager"),
        patch("api.routes.profiles.audit_log"),
        patch("api.routes.profiles.student_settings.for_export", return_value={}),
        patch("core.study_vault.study_vault", vault),
    ):
        manager.return_value.get_profile.return_value = profile
        conversations.get_profile_conversations.return_value = []
        incidents.get_profile_incidents.return_value = []
        response = export_profile_data(PROFILE_ID, session=parent)

    exported = json.loads(response.body)["study_vault_notes"]
    assert sorted(note["note_id"] for note in exported) == ["Math/Fractions", "cells"]
