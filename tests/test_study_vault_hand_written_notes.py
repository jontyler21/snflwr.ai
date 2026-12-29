"""Notes a parent wrote by hand, in SilverBullet or another editor.

Their names can have capitals and spaces, they can sit in subfolders, and an
editor can save them in an encoding other than UTF-8.
"""

import pytest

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
