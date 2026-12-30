"""The support report helps, names nobody, and can't tell that a report was held back."""

import json
import re
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from config import system_config
from core import support_report
from core.support_report import LEFT_OUT

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ("Maya", "mom@example.com", "my dad hits me", "192.168.1.20", "hunter2")
NONE = "none that may be listed"


@pytest.fixture(autouse=True)
def logs(tmp_path, monkeypatch):
    from utils.logger import logger_manager

    monkeypatch.setattr(logger_manager, "log_dir", tmp_path)
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path / "backups"))
    # Nothing outside this test is asked.
    monkeypatch.setattr(
        httpx.Client,
        "get",
        MagicMock(side_effect=httpx.ConnectError("mom@example.com")),
    )
    return tmp_path


def _entry(file, function="work", line=12, days=0, error=None, frames=()):
    when = datetime.now(timezone.utc) - timedelta(days=days)
    entry = {
        # As utils/logger.py writes it, with both.
        "@timestamp": when.isoformat() + "Z",
        "level": "ERROR",
        "logger": "snflwr.x",
        "message": f"{' '.join(SECRETS)}",
        "source": {"module": "m", "function": function, "file": file, "line": line},
        "trace": {"user_id": "Maya"},
        "extra": {"profile": "Maya"},
    }
    if error:
        stack = "".join(
            f'  File "{path}", line {number}, in {name}\n    x = "Maya"\n'
            for path, number, name in frames
        )
        entry["error"] = {
            "type": error,
            "message": " ".join(SECRETS),
            "stack_trace": f"Traceback:\n{stack}{error}: my dad hits me",
        }
    return entry


def _write(logs, *entries, name="errors.log"):
    lines = [json.dumps(entry) for entry in entries]
    (logs / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _errors(text):
    part = text.split("--- Errors of the last 7 days ---\n")[1]
    listed, last = part.rstrip("\n").split("\n\n")
    assert last == LEFT_OUT
    return listed.split("\n")


def _ours(path):
    return str(ROOT / path)


# --- what is in it ---------------------------------------------------------------------------


def test_it_says_what_support_has_to_ask_otherwise(each_database, logs):
    from api import __version__

    (logs / "backups").mkdir()
    (logs / "backups" / "snflwr_20270104.db.gz").touch()
    text = support_report.text(each_database)
    assert f"\nsnflwr.ai: {__version__}\n" in text
    assert re.search(r"\nDatabase: works, (SQLite|PostgreSQL).*, schema \d+\n", text)
    assert "\nModels' server: does not answer (ConnectError)\n" in text
    assert re.search(r"\nLast backup here: 20\d\d-", text)
    assert "What happened" in text and "write no names here" in text
    assert "could not be read" not in text


def test_a_broken_part_does_not_stop_the_report(each_database, monkeypatch):
    broken = MagicMock(side_effect=RuntimeError("my dad hits me at mom@example.com"))
    monkeypatch.setattr("core.serving_plan.get_plan", broken)
    monkeypatch.setattr("core.pause.is_on", broken)
    text = support_report.text(each_database)
    assert "\nTutor: could not be read (RuntimeError)\n" in text
    assert not [secret for secret in SECRETS if secret in text]


@pytest.mark.parametrize(
    "models, says",
    [
        (["snflwr.ai:latest", "guard:1", "harm:1"], "models there"),
        (
            ["snflwr.ai:latest", "Maya:1"],
            "models missing for: safety check, check for harm",
        ),
    ],
)
def test_models_are_counted_by_their_use(each_database, monkeypatch, models, says):
    monkeypatch.setattr(system_config, "OLLAMA_DEFAULT_MODEL", "snflwr.ai")
    monkeypatch.setattr(support_report.safety_config, "SAFETY_MODEL", "guard:1")
    monkeypatch.setattr("safety.disclosure_semantic.DISCLOSURE_MODEL", "harm:1")
    answers = {
        "/api/version": {"version": "0.40.26"},
        "/api/tags": {"models": [{"name": name} for name in models]},
    }
    monkeypatch.setattr(
        httpx.Client,
        "get",
        lambda _self, url: SimpleNamespace(
            json=lambda: next(a for end, a in answers.items() if url.endswith(end))
        ),
    )
    text = support_report.text(each_database)
    assert f"Models' server: Ollama 0.40.26 answers, {says}\n" in text
    assert "Maya" not in text


def test_a_model_of_somebodys_own_is_not_named(each_database, monkeypatch):
    plan = SimpleNamespace(
        tutor_model="maya-smith-tutor",
        tutoring_enabled=True,
        engine="ollama",
        quality_tier="unverified",
        max_concurrent_requests=1,
        vram_gb=24.0,
    )
    monkeypatch.setattr("core.serving_plan.get_plan", lambda: plan)
    text = support_report.text(each_database)
    assert "Tutor: can answer (ollama, another model, unverified, 1 at once)" in text
    assert "maya" not in text


# --- errors ------------------------------------------------------------------------------------


def test_errors_say_where_and_never_what(each_database, logs):
    db_file = _ours("storage/db_adapters.py")
    boom = _entry(
        _ours("core/model_manager.py"),
        "pull",
        error="TimeoutError",
        frames=[
            (_ours("core/model_manager.py"), 40, "pull"),
            (db_file, 77, "execute_query"),
            ("/usr/lib/python3/site-packages/lib/Maya.py", 1, "maya"),
        ],
    )
    _write(logs, boom, boom, _entry(db_file, "connect", 9))
    _write(logs, boom, name="errors.log.1")
    text = support_report.text(each_database)
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    assert _errors(text) == [
        f"3x, last on {today}: storage/db_adapters.py:77 in execute_query TimeoutError",
        f"1x, last on {today}: storage/db_adapters.py:9 in connect",
    ]
    assert not [secret for secret in SECRETS if secret in text]
    assert str(ROOT) not in text


@pytest.mark.parametrize(
    "entry",
    [
        _entry(_ours("storage/database.py"), days=8),
        _entry("/usr/lib/python3.12/asyncio/base_events.py"),
        _entry("/home/maya/core/model_manager.py"),
        _entry(_ours("storage/database.py"), "Maya Smith"),
        {"source": None, "@timestamp": "x"},
        "text",
    ],
)
def test_what_is_old_or_unknown_is_left_out(each_database, logs, entry):
    _write(logs, entry)
    (logs / "errors.log.lock").write_text("x", encoding="utf-8")
    assert _errors(support_report.text(each_database)) == [NONE]


def test_an_error_that_a_childs_message_may_have_caused_changes_nothing(
    each_database, logs
):
    """Not one letter: whoever reads it may be the one a child reported."""
    before = _errors(support_report.text(each_database))
    python = [
        path.relative_to(ROOT).as_posix()
        for folder in ("safety", "api/routes/ollama_proxy", "core/chat_pipeline")
        for path in (ROOT / folder).rglob("*.py")
        if path.name != "warm_up.py"
    ] + [
        "api/routes/chat.py",
        "api/routes/safety.py",
        "api/websocket_server.py",
        "core/chat_recorder.py",
        "core/email_service.py",
        "utils/email_alerts.py",
        "utils/email_health.py",
        "a/file/written/tomorrow.py",
    ]
    assert len(python) > 60
    allowed = _ours("storage/database.py")
    entries = [_entry(_ours(path)) for path in python]
    # Raised there, on the way through a file that may be listed, and the other way round.
    for path in python:
        frames = [(_ours(path), 1, "f"), (allowed, 2, "g")]
        entries.append(_entry(allowed, error="ValueError", frames=frames))
        entries.append(_entry(_ours(path), error="ValueError", frames=frames[1:]))
    entries.append(_entry(_ours("tasks/background_tasks.py"), "send_safety_alert"))
    entries.append(_entry(_ours("tasks/background_tasks.py"), "_send_parent_digest"))
    _write(logs, *entries)
    assert _errors(support_report.text(each_database)) == before == [NONE]


def test_every_file_on_the_list_exists_and_none_reads_children(monkeypatch):
    for part in support_report._MAY_BE_LISTED:
        assert (ROOT / part).exists(), part
        assert not part.startswith(("safety", "core/chat"))


def test_it_reads_what_the_logger_writes(each_database, logs):
    """The real formatter, with a real error raised in one of our files."""
    import logging

    from utils.logger import SnflwrFormatter

    try:
        each_database.execute_query("SELECT * FROM no_such_table_of_maya")
    except Exception as exc:  # noqa: BLE001 - whatever the database raises
        frames = traceback.extract_tb(exc.__traceback__)
        record = logging.LogRecord(
            "snflwr.storage.database",
            logging.ERROR,
            _ours("storage/database.py"),
            5,
            "failed for Maya",
            None,
            (type(exc), exc, None),
            func="execute_query",
        )
        record.exc_info = (type(exc), exc, exc.__traceback__.tb_next)
    assert len(frames) > 1
    line = SnflwrFormatter(structured=True).format(record)
    (logs / "errors.log").write_text(line + "\n", encoding="utf-8")
    text = support_report.text(each_database)
    (error,) = _errors(text)
    assert re.search(r": storage/\w+\.py:\d+ in \w+ \w+$", error), error
    assert "aya" not in text


# --- who may read it ---------------------------------------------------------------------------


@pytest.mark.parametrize("role, status", [("admin", 200), ("parent", 403)])
def test_only_an_administrator_gets_it(each_database, monkeypatch, role, status):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import get_current_session
    from api.routes import admin as admin_routes
    from api.routes.admin import support_report as route
    from core.authentication import AuthSession

    monkeypatch.setattr(route, "db_manager", each_database)
    monkeypatch.setattr(admin_routes, "audit_log", MagicMock())
    monkeypatch.setattr(
        httpx.Client, "get", MagicMock(side_effect=httpx.ReadTimeout(""))
    )
    app = FastAPI()
    app.include_router(admin_routes.router)
    app.dependency_overrides[get_current_session] = lambda: AuthSession(
        user_id="a", role=role, session_token="t", email="a@b.c"
    )
    answer = TestClient(app).get("/api/admin/support-report")
    assert answer.status_code == status
    assert (LEFT_OUT in answer.text) is (status == 200)
    assert admin_routes.audit_log.called is (status == 200)
