"""Notes a parent wrote by hand, in SilverBullet or another editor.

Their names can have capitals and spaces, they can sit in subfolders, and an
editor can save them in an encoding other than UTF-8.
"""

import pytest

from api.routes.vault import VaultNoteRequest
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
