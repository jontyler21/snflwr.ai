"""A change to a child's profile counts at once, also where Redis caches profiles.

``ProfileManager.get_profile`` keeps a profile in Redis for two minutes. A change that
left the old copy there went on using the old age for the safety rules, and a child who
had been switched off could go on chatting.
"""

from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.middleware.auth import require_admin
from api.server import app
from core import child_age
from core.age_verification import AgeVerificationManager
from core.authentication import AuthSession
from core.profile_manager import ProfileManager
from tests.test_admission_redis_backend import (  # noqa: F401 - fixtures
    client as redis_client,
)
from tests.test_admission_redis_backend import redis_server  # noqa: F401 - a fixture
from tests.test_scheduled_jobs_databases import _family
from tests.test_scheduled_jobs_databases import db  # noqa: F401 - a fixture
from utils import cache as cache_module


@pytest.fixture
def profiles(db, redis_client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cache_module.cache, "enabled", True)
    monkeypatch.setattr(cache_module.cache, "_client", redis_client)
    monkeypatch.setattr(
        cache_module.cache,
        "_stats",
        dict.fromkeys(("hits", "misses", "sets", "deletes", "errors"), 0),
        raising=False,
    )
    return ProfileManager(db)


@pytest.fixture
def child(db, profiles):  # noqa: F811
    child = _family(db, "ana")
    profiles.get_profile(child)
    db.execute_write(
        "UPDATE child_profiles SET grade = 'x' WHERE profile_id = ?", (child,)
    )
    # The tests below mean nothing unless the profile really comes from the cache.
    assert profiles.get_profile(child).grade == "5th"
    return child


@pytest.fixture
def admin(db):  # noqa: F811
    app.dependency_overrides[require_admin] = lambda: AuthSession(
        user_id="admin", role="admin", session_token="t", email="admin@example.test"
    )
    try:
        with (
            patch("api.middleware.csrf.validate_csrf_token", return_value=True),
            patch("api.routes.admin.DatabaseManager", return_value=db),
            patch("api.routes.admin.audit_log"),
        ):
            yield TestClient(app)
    finally:
        app.dependency_overrides.pop(require_admin)


@pytest.mark.parametrize("change", [{"age": 7}, {"is_active": False}])
def test_what_an_administrator_changes(admin, profiles, child, change):
    answer = admin.patch(f"/api/admin/profiles/{child}", json=change)
    assert answer.status_code == 200, answer.text
    ((name, value),) = change.items()
    assert getattr(profiles.get_profile(child), name) == value


def test_a_parents_consent(db, profiles, child):  # noqa: F811
    assert AgeVerificationManager(db).update_profile_consent_status(
        child, True, "2026-12-25T00:00:00+00:00", "test"
    )
    assert profiles.get_profile(child).parental_consent_verified


def test_an_age_that_goes_up_by_itself(db, profiles, child):  # noqa: F811
    db.execute_write(
        "UPDATE child_profiles SET coppa_verified = ? WHERE profile_id = ?",
        (True, child),
    )
    child_age.raise_ages(db, date(2026, 12, 24))
    assert child_age.raise_ages(db, date(2027, 12, 25)) == 1
    assert profiles.get_profile(child).age == 11
