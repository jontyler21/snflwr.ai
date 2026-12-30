"""Whoever runs snflwr.ai hears of a newer version, and nobody else learns anything."""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

import core.updater
from config import system_config
from core import release_notice, system_setting
from core.email_service import email_service
from storage.database import DatabaseManager

ROOT = Path(__file__).resolve().parents[1]
BOSS = "boss@example.com"


def _release(tag, body="### Fixed\n- a typo", **more):
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": body, **more}


class GitHub:
    def __init__(self, *releases):
        self.asked = []
        self.answer = (200, list(releases))

    def __call__(self, url, timeout):
        self.asked.append((url, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(release_notice, "installed_version", lambda: "1.7.0")
    monkeypatch.setattr(system_config, "UPDATE_CHECK_ENABLED", True)
    monkeypatch.setattr(DatabaseManager, "_instances", dict(DatabaseManager._instances))
    manager = DatabaseManager(db_path=tmp_path / "test.db", db_type="sqlite")
    manager.initialize_database()
    yield manager
    manager.adapter.close()


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setattr(email_service, "enabled", True)
    monkeypatch.setattr(system_config, "ADMIN_EMAIL", BOSS)
    send = MagicMock(return_value=(True, None))
    monkeypatch.setattr(email_service, "_send_email", send)
    return send


# --- what is found -----------------------------------------------------------------------


def test_a_newer_version_is_found(db):
    assert release_notice.current(db) is None
    assert release_notice.look(db, GitHub(_release("v1.7.0"), _release("v1.8.0")))
    notice = release_notice.current(db)
    assert (notice.version, notice.installed, notice.security) == (
        "1.8.0",
        "1.7.0",
        False,
    )
    assert notice.notes_url.endswith("/releases/tag/v1.8.0")
    assert release_notice.checked_at(db)


@pytest.mark.parametrize("tags", [["v1.7.0"], ["v1.6.1"], [], ["v1.7.0", "v0.9.0"]])
def test_nothing_is_said_to_somebody_who_has_the_newest(db, tags):
    assert release_notice.look(db, GitHub(*map(_release, tags)))
    assert release_notice.current(db) is None


def test_the_note_ends_with_the_update(db, monkeypatch):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    monkeypatch.setattr(release_notice, "installed_version", lambda: "1.8.0")
    assert release_notice.current(db) is None


def test_versions_are_compared_as_numbers(db):
    release_notice.look(db, GitHub(_release("v1.9.0"), _release("v1.10.0")))
    assert release_notice.current(db).version == "1.10.0"


@pytest.mark.parametrize(
    "body, security",
    [
        ("## What is new\n\n### Security\n\n- text", True),
        ("## Security fixes\r\ntext", True),
        ("# SECURITY\n", True),
        ("Text about security\n\n### Fixed", False),
        ("### Fixed\n- Security of children", False),
        ("####### Security", False),
        (None, False),
    ],
)
def test_a_heading_marks_a_security_fix(db, body, security):
    release_notice.look(db, GitHub(_release("v1.8.0", body)))
    assert release_notice.current(db).security is security


def test_a_security_fix_counts_until_it_is_installed(db, monkeypatch):
    """Whoever skipped 1.7.1 needs its fix, also when 1.8.0 has none."""
    github = GitHub(_release("v1.8.0"), _release("v1.7.1", "### Security"))
    release_notice.look(db, github)
    notice = release_notice.current(db)
    assert notice.version == "1.8.0" and notice.security
    monkeypatch.setattr(release_notice, "installed_version", lambda: "1.7.1")
    assert not release_notice.current(db).security


@pytest.mark.parametrize(
    "answer",
    [
        [_release("v1.8.0", draft=True)],
        [_release("v1.8.0", prerelease=True)],
        [_release("v1.8.0-rc1")],
        [_release("v1.8.0<script>")],
        [_release("v1.8.0\n")],
        [_release("latest"), None, "text", {"tag_name": None}, {}],
    ],
)
def test_what_is_no_finished_version_is_left_out(db, answer):
    assert release_notice.look(db, GitHub(*answer))
    assert release_notice.current(db) is None


# --- without the internet, or switched off -----------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        OSError("no network"),
        ValueError("no JSON"),
        (403, {}),
        (500, {}),
        (200, {"message": "not a list"}),
    ],
)
def test_a_home_without_the_internet_keeps_what_it_knew(db, mail, caplog, answer):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    github = GitHub()
    github.answer = answer
    caplog.clear()
    assert not release_notice.look(db, github)
    assert release_notice.current(db).version == "1.8.0"
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


@pytest.mark.parametrize("how", ["page", "file"])
def test_switched_off_it_asks_nobody_and_says_nothing(db, mail, monkeypatch, how):
    github = GitHub(_release("v1.8.0"))
    release_notice.look(db, github)
    if how == "page":
        release_notice.switch(db, False)
    else:
        monkeypatch.setattr(system_config, "UPDATE_CHECK_ENABLED", False)
    assert not release_notice.look(db, github)
    assert len(github.asked) == 1
    assert release_notice.current(db) is None
    assert not release_notice.email_once(db)
    mail.assert_not_called()


def test_the_settings_file_wins_over_the_page(db, monkeypatch):
    release_notice.switch(db, True)
    monkeypatch.setattr(system_config, "UPDATE_CHECK_ENABLED", False)
    assert not release_notice.is_on(db)


# --- nothing about anybody is sent -------------------------------------------------------


def test_the_request_is_the_same_for_everybody(db, monkeypatch):
    """No version, no identifier, no cookie: only what every reader of the page sends."""
    seen = []

    class Client:
        def __init__(self, **options):
            assert set(options) == {"timeout", "follow_redirects"}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, url, headers):
            seen.append((url, headers))
            return MagicMock(status_code=200, json=lambda: [])

    monkeypatch.setattr(core.updater.httpx, "Client", Client)
    assert release_notice.look(db)
    ((url, headers),) = seen
    repo = core.updater.DEFAULT_GITHUB_REPO
    assert url == f"https://api.github.com/repos/{repo}/releases?per_page=50"
    assert headers == {
        "Accept": "application/json",
        "User-Agent": "snflwr.ai-updater/1.0",
    }


# --- the email ---------------------------------------------------------------------------


def test_each_version_is_emailed_once(db, mail):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    assert release_notice.email_once(db)
    assert not release_notice.email_once(db)
    release_notice.look(db, GitHub(_release("v1.8.0"), _release("v1.8.1")))
    assert release_notice.email_once(db)
    assert mail.call_count == 2
    sent = mail.call_args.kwargs
    assert sent["to_email"] == BOSS
    assert sent["subject"] == "snflwr.ai 1.8.1 is out"
    assert "/releases/tag/v1.8.1" in sent["html_body"]
    assert "1.7.0" in sent["html_body"] and "security problem" not in sent["html_body"]


def test_a_security_fix_is_marked_and_is_news(db, mail):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    release_notice.email_once(db)
    release_notice.look(db, GitHub(_release("v1.8.0", "## Security")))
    assert release_notice.email_once(db)
    sent = mail.call_args.kwargs
    assert sent["subject"] == "Security update: snflwr.ai 1.8.0 is out"
    assert "security problem" in sent["html_body"]


def test_an_email_that_failed_is_tried_again(db, mail):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    mail.return_value = (False, "down")
    assert not release_notice.email_once(db)
    mail.return_value = (True, None)
    assert release_notice.email_once(db)


@pytest.mark.parametrize("missing", ["mail", "address"])
def test_without_email_only_the_dashboard_says_it(db, mail, monkeypatch, missing):
    if missing == "mail":
        monkeypatch.setattr(email_service, "enabled", False)
    else:
        monkeypatch.setattr(system_config, "ADMIN_EMAIL", "")
    release_notice.look(db, GitHub(_release("v1.8.0")))
    assert not release_notice.email_once(db)
    assert release_notice.current(db)
    mail.assert_not_called()


# --- the job, the routes and the settings ------------------------------------------------


def test_the_job_runs_everywhere_and_being_offline_is_no_failure(db, monkeypatch):
    from tasks import background_tasks
    from utils.celery_config import celery_app

    entry = celery_app.conf.beat_schedule["look-for-a-newer-version"]
    task = celery_app.tasks[entry["task"]]
    monkeypatch.setattr(background_tasks, "db_manager", db)
    monkeypatch.setattr(
        release_notice.look, "__defaults__", (MagicMock(side_effect=OSError),)
    )
    assert task.apply().get() is False


@pytest.mark.parametrize("role", ["admin", "parent"])
def test_only_whoever_runs_the_install_sees_it_on_the_parent_dashboard(
    db, monkeypatch, role
):
    from api.routes import auth

    monkeypatch.setattr(auth, "db_manager", db)
    release_notice.look(db, GitHub(_release("v1.8.0", "### Security")))
    newer = auth._newer_version({"role": role})
    if role == "parent":
        assert newer is None
        return
    assert newer["version"] == "1.8.0" and newer["security"] is True
    assert set(newer) == {"version", "installed", "security", "notes_url", "guide_url"}


@pytest.fixture
def admin(db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import require_admin
    from api.routes import admin as admin_routes
    from api.routes.admin import updates
    from core.authentication import AuthSession

    monkeypatch.setattr(updates, "db_manager", db)
    monkeypatch.setattr(admin_routes, "audit_log", MagicMock())
    app = FastAPI()
    app.include_router(updates.router, prefix="/api/admin")
    app.dependency_overrides[require_admin] = lambda: AuthSession(
        user_id="a", role="admin", session_token="t", email=BOSS
    )
    return TestClient(app)


def test_an_administrator_can_switch_it_off_and_on(db, admin):
    release_notice.look(db, GitHub(_release("v1.8.0")))
    shown = admin.get("/api/admin/updates/notice").json()
    assert shown["on"] and shown["newer"]["version"] == "1.8.0"
    shown = admin.put("/api/admin/updates/notice", json={"on": False}).json()
    assert not shown["on"] and shown["newer"] is None
    assert not release_notice.is_on(db)
    assert admin.put("/api/admin/updates/notice", json={"on": True}).json()["on"]


def test_the_page_cannot_switch_on_what_the_settings_file_forbids(
    db, admin, monkeypatch
):
    monkeypatch.setattr(system_config, "UPDATE_CHECK_ENABLED", False)
    answer = admin.put("/api/admin/updates/notice", json={"on": True})
    assert answer.status_code == 409
    assert admin.get("/api/admin/updates/notice").json()["may_be_switched"] is False


@pytest.mark.parametrize("on", [True, False])
def test_opening_the_updates_page_asks_nobody_when_it_is_off(
    db, admin, monkeypatch, on
):
    report = MagicMock(return_value={})
    monkeypatch.setattr(core.updater, "get_cached_update_report", report)
    release_notice.switch(db, on)
    assert admin.get("/api/admin/updates/status").status_code == 200
    assert report.call_args.kwargs["check_network"] is on


@pytest.mark.parametrize(
    "name, services",
    [
        ("docker-compose.home.yml", ("snflwr-api", "backup-cron")),
        ("docker-compose.yml", ("snflwr-api", "celery-worker")),
    ],
)
def test_the_switch_in_the_settings_file_reaches_the_programs(name, services):
    text = (ROOT / "docker" / "compose" / name).read_text(encoding="utf-8")
    compose = yaml.safe_load(re.sub(r"!\w+", "", text))
    for service in services:
        assert (
            "UPDATE_CHECK_ENABLED=${UPDATE_CHECK_ENABLED:-true}"
            in compose["services"][service]["environment"]
        )


# --- the store ---------------------------------------------------------------------------


def test_a_setting_is_kept_changed_and_deleted(each_database):
    assert system_setting.read(each_database, "x") is None
    system_setting.write(each_database, "x", "1")
    system_setting.write(each_database, "x", "2")
    assert system_setting.read(each_database, "x") == "2"
    system_setting.delete(each_database, "x")
    assert system_setting.read(each_database, "x") is None


def test_a_damaged_entry_says_nothing(db):
    for text in ("[]", "no json", '{"releases": [{"version": 5}, {}]}'):
        system_setting.write(db, "newer_releases", text)
        assert release_notice.current(db) is None
