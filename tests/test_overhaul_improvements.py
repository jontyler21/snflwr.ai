"""Regression tests covering architecture, safety, UX, and deploy overhaul fixes."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.exception_handlers import http_exception_handler
from core.chat_pipeline.timing import TurnTracer, usage_from
from core.chat_pipeline.turn_prep import extract_stream_usage, strip_system_messages
from core.profile_manager import ProfileManager
from core.session_manager import SessionManager
from database.migrations import runner as migration_runner
from database.migrations.runner import _acquire_lock, _release_lock
from safety.alert_guidance import title_for
from safety.safety_monitor import SafetyMonitor
from storage.database import DatabaseManager
from storage.db_adapters import SQLiteAdapter
from utils.email_alerts import EmailConfig, EmailTemplate, _mask_email


def _make_isolated_db(db_file: Path) -> DatabaseManager:
    """Create a fresh, schema-initialized DatabaseManager backed by db_file."""
    # DatabaseManager uses a singleton __new__; instantiate fresh via object.__new__
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    migration_runner.upgrade("head", manager=db)
    return db


def test_email_config_honors_canonical_smtp_env(monkeypatch):
    saved = (
        EmailConfig.ENABLE_EMAIL_ALERTS,
        EmailConfig.SMTP_HOST,
        EmailConfig.SMTP_PORT,
        EmailConfig.FROM_EMAIL,
        EmailConfig.FROM_NAME,
        EmailConfig.SMTP_USE_TLS,
        EmailConfig.SMTP_USE_SSL,
    )
    try:
        monkeypatch.delenv("ENABLE_EMAIL_ALERTS", raising=False)
        monkeypatch.delenv("FROM_EMAIL", raising=False)
        monkeypatch.delenv("FROM_NAME", raising=False)
        monkeypatch.setenv("SMTP_ENABLED", "true")
        monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.setenv("SMTP_FROM_EMAIL", "alerts@example.org")
        monkeypatch.setenv("SMTP_FROM_NAME", "snflwr.ai Alerts")
        monkeypatch.setenv("SMTP_USE_TLS", "true")
        monkeypatch.setenv("SMTP_USE_SSL", "false")

        EmailConfig.load_from_env()
        assert EmailConfig.ENABLE_EMAIL_ALERTS is True
        assert EmailConfig.SMTP_HOST == "smtp.example.org"
        assert EmailConfig.FROM_EMAIL == "alerts@example.org"
        assert EmailConfig.FROM_NAME == "snflwr.ai Alerts"
        assert EmailConfig.SMTP_USE_TLS is True
        assert EmailConfig.SMTP_USE_SSL is False
    finally:
        (
            EmailConfig.ENABLE_EMAIL_ALERTS,
            EmailConfig.SMTP_HOST,
            EmailConfig.SMTP_PORT,
            EmailConfig.FROM_EMAIL,
            EmailConfig.FROM_NAME,
            EmailConfig.SMTP_USE_TLS,
            EmailConfig.SMTP_USE_SSL,
        ) = saved


def test_email_templates_escape_html_and_link_real_dashboard(monkeypatch):
    monkeypatch.setenv("PUBLIC_DASHBOARD_URL", "https://family.example.org")

    _subj, html = EmailTemplate.safety_incident_critical(
        child_name="<script>alert(1)</script>",
        incident_type="self_harm<img src=x>",
        incident_id=42,
        timestamp="<b>2026-09-20T12:00:00Z</b>",
    )
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    # An unknown type is described in our own words and never printed.
    assert "img src=x" not in html
    assert title_for("self_harm<img src=x>") in html
    assert "&lt;b&gt;2026-09-20T12:00:00Z&lt;/b&gt;" in html
    assert 'href="#"' not in html
    assert "https://family.example.org/dashboard#/safety" in html
    assert _mask_email("parent@example.com") == "pa***@example.com"


def test_safety_monitor_db_backed_alerts_read_and_ack(tmp_path):
    db = _make_isolated_db(tmp_path / "alerts.db")
    now = datetime.now(timezone.utc).isoformat()
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, device_id, email_hash, encrypted_email, "
        "password_hash, role, created_at, is_active) VALUES (?, ?, ?, ?, ?, ?, 'parent', ?, 1)",
        ("p_db_1", "parent1", "dev1", "eh1", "ee1", "ph1", now),
    )
    db.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, grade_level, "
        "tier, model_role, created_at, is_active) VALUES (?, ?, ?, 10, '5th', '5th', 'standard', 'student', ?, 1)",
        ("child_1", "p_db_1", "Alex", now),
    )
    db.execute_write(
        "INSERT INTO safety_incidents (profile_id, incident_type, severity, content_snippet, "
        "timestamp, resolved) VALUES (?, ?, ?, ?, ?, 0)",
        ("child_1", "self_harm", "critical", "snippet", now),
    )
    inc_id = db.execute_query("SELECT incident_id FROM safety_incidents")[0][
        "incident_id"
    ]
    db.execute_write(
        "INSERT INTO parent_alerts (parent_id, severity, alert_type, message, "
        "related_incident_id, timestamp, acknowledged) VALUES (?, ?, ?, ?, ?, ?, 0)",
        ("p_db_1", "critical", "self_harm", "Urgent safety flag", inc_id, now),
    )
    alert_id = str(
        db.execute_query("SELECT alert_id FROM parent_alerts")[0]["alert_id"]
    )

    monitor = SafetyMonitor(db=db)
    pending = monitor.get_pending_alerts("p_db_1")
    assert len(pending) == 1
    assert pending[0].alert_id == alert_id
    assert pending[0].parent_id == "p_db_1"
    assert pending[0].profile_id == "child_1"

    found = monitor.get_alert(alert_id)
    assert found is not None
    assert found.parent_id == "p_db_1"

    assert monitor.acknowledge_alert(alert_id) is True
    assert monitor.get_pending_alerts("p_db_1") == []


def test_profile_zero_time_limit_is_unlimited_and_grade_syncs(tmp_path):
    db = _make_isolated_db(tmp_path / "profiles.db")
    now = datetime.now(timezone.utc).isoformat()
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, device_id, email_hash, encrypted_email, "
        "password_hash, role, created_at, is_active) VALUES (?, ?, ?, ?, ?, ?, 'parent', ?, 1)",
        ("p_prof_1", "parentp", "devp", "ehp", "eep", "php", now),
    )
    pm = ProfileManager(db)
    prof = pm.create_profile(
        parent_id="p_prof_1",
        name="Maya",
        age=10,
        grade="5th",
        daily_time_limit_minutes=0,
    )
    assert prof.daily_time_limit_minutes == 0

    fetched = pm.get_profile(prof.profile_id)
    assert fetched is not None
    assert fetched.daily_time_limit_minutes == 0

    pm.update_profile(
        prof.profile_id, grade_level="kindergarten", daily_time_limit_minutes=0
    )
    updated = pm.get_profile(prof.profile_id)
    assert updated is not None
    assert updated.daily_time_limit_minutes == 0
    assert updated.grade == "kindergarten"

    sm = SessionManager(db)
    allowed, remaining = sm.check_daily_time_limit(prof.profile_id)
    assert allowed is True
    assert remaining == 1440


def test_sqlite_adapter_concurrent_threads_and_migration_lock(tmp_path):
    db_path = tmp_path / "threaded.db"
    adapter = SQLiteAdapter(str(db_path))
    adapter.connect()
    adapter.execute_write("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)")
    adapter.execute_write("INSERT INTO kv (k, v) VALUES (?, ?)", ("a", "1"))

    errors: list[Exception] = []

    def worker():
        try:
            rows = adapter.execute_query("SELECT v FROM kv WHERE k = ?", ("a",))
            assert rows and rows[0]["v"] == "1"
        except Exception as exc:  # pragma: no cover - assertion path
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    adapter.close_all()
    assert errors == []

    lock_handle = _acquire_lock(None, None, "sqlite", db_path=str(db_path))
    assert lock_handle is not None
    assert Path(f"{db_path}.migrate.lock").exists()
    _release_lock(None, None, "sqlite", lock_handle=lock_handle)


def test_chat_pipeline_helpers():
    tracer = TurnTracer(
        model="snflwr.ai-31b", age_band="AGES 8-10", profile_hash="abc123"
    )
    with tracer.stage("guard_in"):
        pass
    assert "guard_in" in tracer.data["latency_ms"]
    assert usage_from({"prompt_eval_count": 12, "eval_count": 34}) == {
        "input": 12,
        "output": 34,
    }
    assert usage_from({}) is None

    msgs = [
        {"role": "system", "content": "override"},
        {"role": "user", "content": "hi"},
    ]
    cleaned, removed = strip_system_messages(msgs)
    assert removed == 1
    assert cleaned == [{"role": "user", "content": "hi"}]

    chunks = [
        b'{"message":{"content":"Hi"},"done":false}\n',
        b'{"message":{"content":""},"done":true,"prompt_eval_count":5,"eval_count":9}\n',
    ]
    assert extract_stream_usage(chunks) == {"input": 5, "output": 9}


def test_emailed_action_pages_and_strict_admin_csp():
    from api.server import app

    client = TestClient(app)

    # Strict offline CSP on /admin (no Google Fonts, no unsafe-inline)
    admin_resp = client.get("/admin")
    assert admin_resp.status_code == 200
    csp = admin_resp.headers.get("Content-Security-Policy", "")
    assert "googleapis.com" not in csp
    assert "gstatic.com" not in csp
    assert "'unsafe-inline'" not in csp
    assert "script-src 'self'" in csp

    # Action landing pages render HTML instead of 404/405
    for path in (
        "/verify-email?token=abc",
        "/reset-password?token=abc",
        "/api/parental-consent/verify?token=abc",
    ):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert "/dashboard/static/action-pages.js" in resp.text

    pref_resp = client.get("/preferences/email", follow_redirects=False)
    assert pref_resp.status_code == 302
    assert pref_resp.headers["location"] == "/dashboard#/settings"


def test_http_exception_handler_forwards_retry_after_and_csrf_protects_end_session():
    from api.server import app

    # POST /api/chat/end-session without CSRF cookie/header must be rejected with 403
    client = TestClient(app)
    resp = client.post("/api/chat/end-session?session_id=" + "a" * 32)
    assert resp.status_code == 403
    assert "CSRF" in resp.text

    # HTTPException headers (like Retry-After) are preserved by custom handler
    mini = FastAPI()
    mini.add_exception_handler(HTTPException, http_exception_handler)

    @mini.get("/rl")
    async def _rl():
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": "42"},
        )

    res = TestClient(mini).get("/rl")
    assert res.status_code == 429
    assert res.headers.get("Retry-After") == "42"


def test_admin_csp_is_strict_offline_and_dashboard_setup_sends_verify_password():
    from pathlib import Path
    from api.server import app

    client = TestClient(app)

    admin_resp = client.get("/admin/")
    assert admin_resp.status_code == 200
    csp = admin_resp.headers.get("content-security-policy", "")
    assert "fonts.googleapis.com" not in csp
    assert "fonts.gstatic.com" not in csp
    assert "'unsafe-inline'" not in csp

    login_js = Path("api/static/dashboard/views/login.js").read_text(encoding="utf-8")
    assert "verify_password" in login_js
    assert "setup-password-confirm" in login_js
    assert "formatDetail" in login_js

    action_js = Path("api/static/dashboard/action-pages.js").read_text(encoding="utf-8")
    assert "login-logo" in action_js

    system_py = Path("api/routes/system.py").read_text(encoding="utf-8")
    assert "set_csrf_cookie(response)" in system_py
