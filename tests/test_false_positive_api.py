"""Tests for the false positive submission endpoint and DB methods."""
import json
import pytest
from pathlib import Path


class TestFalsePositiveDB:
    """Tests for DatabaseManager.insert_false_positive, get_false_positives, mark_false_positive_reviewed."""

    def _make_db(self, tmp_path):
        from storage.database import DatabaseManager
        db = DatabaseManager(db_path=tmp_path / "test.db")
        db.initialize_database()
        # Disable FK enforcement so we don't need a real child_profiles row
        db.execute_write("PRAGMA foreign_keys = OFF")
        return db

    def test_insert_returns_int_id(self, tmp_path):
        """insert_false_positive returns the actual row ID, not just rowcount."""
        db = self._make_db(tmp_path)
        fp_id = db.insert_false_positive(
            profile_id="prof-1",
            message_text="how to make a bomb for class",
            block_reason="Prohibited keyword: bomb",
            triggered_keywords='["bomb"]',
            educator_note="Chemistry homework",
        )
        assert isinstance(fp_id, int)
        assert fp_id > 0
        # Verify the returned ID matches the actual inserted row
        rows = db.get_false_positives(reviewed=True)
        assert any(r["id"] == fp_id for r in rows)

    def test_get_false_positives_unreviewed(self, tmp_path):
        """get_false_positives(reviewed=False) returns unreviewed rows."""
        db = self._make_db(tmp_path)
        fp_id = db.insert_false_positive(
            profile_id="prof-1",
            message_text="test",
            block_reason="reason",
            triggered_keywords='["bomb"]',
        )
        rows = db.get_false_positives(reviewed=False)
        assert any(r["id"] == fp_id for r in rows)

    def test_mark_false_positive_reviewed(self, tmp_path):
        """Marking a row reviewed removes it from unreviewed list."""
        db = self._make_db(tmp_path)
        fp_id = db.insert_false_positive(
            profile_id="prof-1",
            message_text="test",
            block_reason="reason",
            triggered_keywords='["bomb"]',
        )
        db.mark_false_positive_reviewed(fp_id, reviewed_by="admin@school.edu")
        unreviewed = db.get_false_positives(reviewed=False)
        assert not any(r["id"] == fp_id for r in unreviewed)

    def test_get_false_positives_reviewed_all(self, tmp_path):
        """get_false_positives(reviewed=True) returns all rows including reviewed."""
        db = self._make_db(tmp_path)
        fp_id = db.insert_false_positive(
            profile_id="prof-1",
            message_text="test",
            block_reason="reason",
            triggered_keywords='["bomb"]',
        )
        db.mark_false_positive_reviewed(fp_id, "admin")
        all_rows = db.get_false_positives(reviewed=True)
        assert any(r["id"] == fp_id for r in all_rows)

    def _report(self, db, note="Chemistry homework"):
        db.insert_false_positive(
            profile_id="prof-1",
            message_text="how to make a bomb calorimeter",
            block_reason="reason",
            triggered_keywords='["bomb"]',
            educator_note=note,
        )

    def test_what_was_written_is_encrypted_at_rest(self, tmp_path):
        """The child's message and the adult's note are not stored readably."""
        db = self._make_db(tmp_path)
        self._report(db)
        (stored,) = db.execute_query("SELECT * FROM safety_false_positives")
        assert "calorimeter" not in stored["message_text"]
        assert "Chemistry" not in stored["educator_note"]
        (shown,) = db.get_false_positives()
        assert shown["message_text"] == "how to make a bomb calorimeter"
        assert shown["educator_note"] == "Chemistry homework"

    def test_a_report_without_a_note_has_none(self, tmp_path):
        db = self._make_db(tmp_path)
        self._report(db, note=None)
        (shown,) = db.get_false_positives()
        assert shown["educator_note"] is None

    def test_reports_saved_before_encryption_are_still_readable(self, tmp_path):
        db = self._make_db(tmp_path)
        db.execute_write(
            "INSERT INTO safety_false_positives (profile_id, message_text, block_reason,"
            " triggered_keywords, educator_note, created_at)"
            " VALUES ('prof-1', 'volcano', 'reason', '[]', 'geology', '2026-01-01')"
        )
        (shown,) = db.get_false_positives()
        assert (shown["message_text"], shown["educator_note"]) == ("volcano", "geology")

    def test_a_report_locked_with_another_key_says_so(self, tmp_path, monkeypatch):
        """An admin sees a plain sentence, not a block of scrambled characters."""
        from cryptography.fernet import Fernet

        from storage.encryption import encryption_manager

        db = self._make_db(tmp_path)
        self._report(db)
        monkeypatch.setattr(encryption_manager, "_fernet", Fernet(Fernet.generate_key()))
        (shown,) = db.get_false_positives()
        assert shown["message_text"] == "[Could not be decrypted]"
        assert shown["educator_note"] == "[Could not be decrypted]"


class TestFalsePositiveEndpoint:
    """Tests for POST /api/safety/false-positive."""

    def test_endpoint_exists(self):
        """POST /api/safety/false-positive route is registered."""
        from api.server import app

        routes = list(app.openapi()["paths"].keys())
        assert any("false-positive" in r for r in routes)

    def test_submit_false_positive_unauthenticated(self):
        """Unauthenticated request is rejected."""
        from fastapi.testclient import TestClient
        from api.server import app
        client = TestClient(app, raise_server_exceptions=False)
        response = client.post(
            "/api/safety/false-positive",
            json={
                "profile_id": "prof-1",
                "message_text": "test",
                "block_reason": "reason",
            },
        )
        assert response.status_code in (401, 403)


class TestAdminFalsePositiveEndpoints:
    """Tests for GET/PATCH /api/admin/false-positives."""

    def test_list_false_positives_route_registered(self):
        """GET /api/admin/false-positives route is registered."""
        from api.server import app

        routes = list(app.openapi()["paths"].keys())
        assert any("false-positives" in r and "admin" in r for r in routes)

    def test_patch_false_positive_route_registered(self):
        """PATCH /api/admin/false-positives/{fp_id} route is registered."""
        from api.server import app

        routes = list(app.openapi()["paths"].keys())
        assert any("false-positives" in r and "fp_id" in r for r in routes)

    def test_list_false_positives_requires_admin(self):
        """Unauthenticated request to list false positives is rejected."""
        from fastapi.testclient import TestClient
        from api.server import app
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/api/admin/false-positives")
        assert response.status_code in (401, 403)

    def test_mark_reviewed_requires_admin(self):
        """Unauthenticated PATCH is rejected."""
        from fastapi.testclient import TestClient
        from api.server import app
        client = TestClient(app, raise_server_exceptions=False)
        response = client.patch(
            "/api/admin/false-positives/1",
            json={"reviewed_by": "admin@test.com"},
        )
        assert response.status_code in (401, 403)

    def test_db_roundtrip_via_methods(self, tmp_path):
        """Full roundtrip: insert → list unreviewed → mark reviewed → gone from unreviewed."""
        from storage.database import DatabaseManager
        db = DatabaseManager(db_path=tmp_path / "test.db")
        db.initialize_database()
        db.execute_write("PRAGMA foreign_keys = OFF")
        fp_id = db.insert_false_positive(
            profile_id="prof-1",
            message_text="test",
            block_reason="reason",
            triggered_keywords='["bomb"]',
        )
        unreviewed = db.get_false_positives(reviewed=False)
        assert any(r["id"] == fp_id for r in unreviewed)
        db.mark_false_positive_reviewed(fp_id, "admin@school.edu")
        unreviewed_after = db.get_false_positives(reviewed=False)
        assert not any(r["id"] == fp_id for r in unreviewed_after)
        all_rows = db.get_false_positives(reviewed=True)
        assert any(r["id"] == fp_id and r["reviewed_by"] == "admin@school.edu" for r in all_rows)
