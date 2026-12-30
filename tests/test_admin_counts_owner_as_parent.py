"""The person who set up a home install is an administrator and a parent.

The admin page counted only accounts with the parent role, so it said "0
registered parent accounts" to an owner whose children were listed next to it.
"""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from api.server import app
from core.authentication import auth_manager
from core.profile_manager import ProfileManager
from storage.database import DatabaseManager


def _account(role):
    email = f"{uuid.uuid4().hex}@example.com"
    ok, account_id = auth_manager.create_parent_account(
        email, "Str0ng-pass-123!", email=email, role=role
    )
    assert ok, account_id
    return account_id, email


@pytest.fixture
def client():
    with patch(
        "api.middleware.csrf.validate_csrf_token",
        new_callable=AsyncMock,
        return_value=True,
    ):
        client = TestClient(app)
        _, email = _account("admin")
        ok, session = auth_manager.authenticate_parent(email, "Str0ng-pass-123!")
        assert ok
        client.headers["Authorization"] = f"Bearer {session['session_token']}"
        yield client


@pytest.fixture
def owner(client):
    owner_id, _ = _account("admin")
    ProfileManager(auth_manager.db).create_profile(
        parent_id=owner_id, name="Maya", age=8, grade="3rd"
    )
    return owner_id


def _accounts(client):
    body = client.get("/api/admin/accounts?limit=1000").json()
    return body["total"], {a["parent_id"]: a for a in body["accounts"]}


def _total(client):
    return client.get("/api/admin/stats").json()["total_parents"]


def test_owner_with_a_child_is_counted_and_listed(client):
    before = _total(client)
    owner_id, _ = _account("admin")
    assert _total(client) == before, "an administrator without children is no parent"

    profiles = ProfileManager(auth_manager.db)
    for name in ("Maya", "Leo"):
        profiles.create_profile(parent_id=owner_id, name=name, age=8, grade="3rd")

    total, accounts = _accounts(client)
    assert _total(client) == total == before + 1
    assert accounts[owner_id]["child_count"] == 2
    assert accounts[owner_id]["is_admin"] is True


def test_parents_are_still_counted(client):
    before = _total(client)
    parent_id, _ = _account("parent")
    total, accounts = _accounts(client)
    assert total == before + 1
    assert accounts[parent_id]["is_admin"] is False
    assert accounts[parent_id]["child_count"] == 0


def test_a_longer_list_takes_no_more_queries(client, owner):
    asked = []
    execute = DatabaseManager.execute_query

    def counted(db, query, params=()):
        asked.append(query)
        return execute(db, query, params)

    def queries():
        asked.clear()
        with patch.object(DatabaseManager, "execute_query", counted):
            total, accounts = _accounts(client)
        assert len(accounts) == total
        return len(asked)

    before = queries()
    for _ in range(3):
        _account("parent")
    assert queries() == before


def test_owner_cannot_be_deleted_from_the_list(client, owner):
    """It would end the only account that can run the install."""
    assert client.delete(f"/api/admin/accounts/{owner}").status_code == 409
    parent_id, _ = _account("parent")
    batch = client.request("DELETE", "/api/admin/accounts", json=[parent_id, owner])
    assert batch.status_code == 409
    _, accounts = _accounts(client)
    assert {owner, parent_id} <= set(accounts)


def test_owner_cannot_be_disabled_from_the_list(client, owner):
    response = client.patch(f"/api/admin/accounts/{owner}", json={"is_active": False})
    assert response.status_code == 409
    renamed = client.patch(f"/api/admin/accounts/{owner}", json={"name": "Sam"})
    assert renamed.status_code == 200
