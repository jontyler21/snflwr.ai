"""A parent's export of a child's data holds every study note, or says that it does not.

The notes are plain files that a parent can also write in SilverBullet, so their
names can have capitals and spaces, unlike the names the dashboard gives them.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from api.routes.profiles import export_profile_data
from core.authentication import AuthSession
from core.study_vault import StudyVault

PROFILE_ID = "prof-export-notes"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_ENABLED", "true")
    return StudyVault(root_dir=tmp_path / "vault")


def _write(vault, filename, text):
    folder = vault.root_dir / PROFILE_ID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / filename).write_text(text, encoding="utf-8")


def _export(vault):
    profile = MagicMock()
    profile.profile_id = PROFILE_ID
    profile.name = "Sam"
    profile.total_sessions = 0
    profile.total_questions = 0
    profile.last_active = None
    profile.to_dict.return_value = {"profile_id": PROFILE_ID, "name": "Sam"}
    session = AuthSession(session_token="tok", user_id="parent-1", role="parent")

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
        response = export_profile_data(PROFILE_ID, session=session)

    return json.loads(response.body.decode())


def _contents(export):
    return {note["note_id"]: note["content"] for note in export["study_vault_notes"]}


def test_a_note_with_capitals_or_spaces_in_its_name_is_exported(vault):
    _write(vault, "My Notes.md", "Photosynthesis makes sugar from light.")
    _write(vault, "Fractions.md", "A fraction is a part of a whole.")
    _write(vault, "plain-note.md", "Water boils at 100 degrees Celsius.")

    export = _export(vault)

    assert _contents(export) == {
        "My Notes": "Photosynthesis makes sugar from light.",
        "Fractions": "A fraction is a part of a whole.",
        "plain-note": "Water boils at 100 degrees Celsius.",
    }
    assert export["total_vault_notes"] == 3
    assert "study_vault_notes_error" not in export


def test_two_names_that_differ_only_in_spelling_are_both_exported(vault):
    _write(vault, "My Notes.md", "The first note is about volcanoes.")
    _write(vault, "my-notes.md", "The second note is about rivers.")

    export = _export(vault)

    assert _contents(export) == {
        "My Notes": "The first note is about volcanoes.",
        "my-notes": "The second note is about rivers.",
    }


def test_an_export_without_the_notes_says_that_it_has_none_of_them(vault):
    _write(vault, "cells.md", "Mitochondria make energy.")

    with patch.object(vault, "list_notes", side_effect=PermissionError("denied")):
        export = _export(vault)

    assert export["study_vault_notes"] == []
    assert "could not read the study notes" in export["study_vault_notes_error"]
    assert "study_vault_notes" not in export["export_metadata"]["data_types_included"]
    # The rest of the child's data is still in the file.
    assert export["profile"]["name"] == "Sam"
