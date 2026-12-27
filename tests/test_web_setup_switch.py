"""WEB_SETUP_ENABLED: whether visitors may create the first administrator.

On a public address the first-run wizard would hand the installation to whoever
opens it first, so public deployments turn it off and create the administrator
from a secret instead.
"""

from unittest.mock import patch

import pytest

from config import system_config
from core.system_setup import (
    SetupAlreadyCompletedError,
    ensure_setup_allowed,
    execute_first_run_setup,
    setup_needed,
)


@pytest.fixture(autouse=True)
def no_chat_page(monkeypatch):
    monkeypatch.setenv("OPEN_WEBUI_INTERNAL_URL", "http://127.0.0.1:9")


@pytest.fixture
def empty_database():
    with patch("storage.database.db_manager") as db:
        db.execute_query.return_value = [{"count": 0}]
        yield db


def test_wizard_is_offered_on_a_new_installation(empty_database, monkeypatch):
    monkeypatch.setattr(system_config, "WEB_SETUP_ENABLED", True)
    ensure_setup_allowed()
    assert setup_needed() is True


def test_wizard_creates_nothing_when_turned_off(empty_database, monkeypatch):
    monkeypatch.setattr(system_config, "WEB_SETUP_ENABLED", False)
    with patch("core.authentication.auth_manager") as auth:
        with pytest.raises(SetupAlreadyCompletedError, match="turned off"):
            execute_first_run_setup(
                email="stranger@example.com",
                password="Sunflower-42!",
                verify_password="Sunflower-42!",
                sign_in_owner=lambda _email, _password: None,
            )
    auth.create_parent_account.assert_not_called()


def test_login_page_is_not_replaced_by_the_wizard_when_turned_off(
    empty_database, monkeypatch
):
    monkeypatch.setattr(system_config, "WEB_SETUP_ENABLED", False)
    assert setup_needed() is False


def test_no_setup_needed_once_an_account_exists(empty_database, monkeypatch):
    monkeypatch.setattr(system_config, "WEB_SETUP_ENABLED", True)
    empty_database.execute_query.return_value = [{"count": 1}]
    assert setup_needed() is False
