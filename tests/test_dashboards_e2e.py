"""Full-stack headless Playwright E2E tests for Parent Dashboard & Admin SPA.

Spins up a real ``uvicorn api.server:app`` server backed by an isolated
temporary SQLite database plus a lightweight local Open WebUI stub server
(so atomic Family Provisioning and Bulk Student Import execute their real
backend code end-to-end without external network calls).

Exercises:
1. Parent Dashboard lifecycle:
   - First-Run Setup (auto-detected on empty DB) -> auto-login with CSRF cookie
   - Child creation (>=13 immediate + <13 COPPA notice & safety setup modal)
   - Live safety alert acknowledgment & incident resolution
   - Settings view & clean Sign Out -> Sign In transition
2. Admin SPA lifecycle:
   - Strict offline CSP verification on ``/admin``
   - Admin sign-in & Overview stats
   - Atomic Family Provisioning (parent + child + one-time credentials modal)
   - Bulk Student CSV Import
   - False Positives review queue (``PATCH /api/admin/false-positives/{id}``)
3. Emailed action landing pages (``/verify-email``, ``/reset-password``,
   ``/api/parental-consent/verify``) under strict CSP.
"""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch_chromium(pw):
    """Launch Playwright Chromium, falling back to system Chrome/Chromium."""
    try:
        return pw.chromium.launch()
    except Exception:
        chrome = next(
            (
                p
                for p in (
                    "/usr/bin/google-chrome",
                    "/usr/bin/chromium",
                    "/usr/bin/chromium-browser",
                )
                if Path(p).exists()
            ),
            None,
        )
        if not chrome:
            raise
        return pw.chromium.launch(executable_path=chrome)


# The chat page gives every account an id of this form, and the owner keeps it here.
_ADMINISTRATOR_ID = "3f0c6a52-6d0e-4b55-9d0b-0c4f8f3f7a11"


class _OwuiStubHandler(BaseHTTPRequestHandler):
    """Minimal local Open WebUI stub for family provisioning & bulk import."""

    # Whether its first account is made, which is the administrator's.
    has_administrator = False
    # Whether that account may not sign in there any more.
    refuses_the_administrator = False

    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler API
        return

    def _send_json(self, code: int, payload):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/api/v1/users/owui-"):
            user_id = self.path.rsplit("/", 1)[1]
            self._send_json(
                200, {"id": user_id, "email": "sky@snflwr.local", "role": "user"}
            )
            return
        if self.path.startswith("/api/v1/users"):
            self._send_json(200, [])
            return
        if self.path == "/api/v1/auths/":
            # Also a child's sign-in, which a new password has ended.
            if self.headers.get("Authorization") != "Bearer owui-stub-token":
                self._send_json(401, {"detail": "Not authenticated"})
                return
            self._send_json(200, {"id": _ADMINISTRATOR_ID, "role": "admin"})
            return
        if self.path == "/api/config":
            # The real page says so until its first account is made.
            waits_for_its_owner = {} if self.has_administrator else {"onboarding": True}
            self._send_json(200, {"status": True, **waits_for_its_owner})
            return
        self._send_json(200, {"status": "ok"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        if self.path == "/api/v1/auths/add":
            self._send_json(
                200,
                {
                    "id": f"owui-{uuid.uuid4().hex[:10]}",
                    "name": body.get("name", "Student"),
                    "email": body.get("email", "student@example.test"),
                    "role": body.get("role", "user"),
                },
            )
            return
        if self.path == "/api/v1/auths/signup":
            if self.has_administrator:
                self._send_json(403, {"detail": "Signing up is turned off."})
                return
            type(self).has_administrator = True
            self._send_json(
                200,
                {
                    "id": _ADMINISTRATOR_ID,
                    "name": body["name"],
                    "email": body["email"],
                    "token": "owui-stub-token",
                    "role": "admin",
                },
            )
            return
        if self.path == "/api/v1/auths/oauth/oidc/token/exchange":
            # The administrator's address is the only one that the tests need here.
            if not self.has_administrator or self.refuses_the_administrator:
                self._send_json(403, {"detail": "User not found."})
                return
            claims = json.loads(base64.urlsafe_b64decode(body["token"].split(".")[0]))
            self._send_json(
                200,
                {
                    "id": _ADMINISTRATOR_ID,
                    "email": claims["email"],
                    "token": "owui-stub-token",
                    "role": "admin",
                },
            )
            return
        if self.path == "/api/v1/auths/signin":
            if body.get("email") == "sky@snflwr.local":
                self._send_json(200, {"id": "owui-sky", "token": "owui-child-token"})
                return
            type(self).has_administrator = True
            self._send_json(
                200,
                {
                    "id": _ADMINISTRATOR_ID,
                    "token": "owui-stub-token",
                    "role": "admin",
                },
            )
            return
        self._send_json(200, {"ok": True})

    def do_DELETE(self):
        self._send_json(200, {"deleted": True})


@pytest.fixture(scope="module")
def live_stack():
    """Start isolated temp SQLite DB + OWUI stub + live uvicorn snflwr API."""
    tmpdir = Path(tempfile.mkdtemp(prefix="snflwr-e2e-"))
    db_path = tmpdir / "snflwr.db"

    owui_port = _free_port()
    owui_server = ThreadingHTTPServer(("127.0.0.1", owui_port), _OwuiStubHandler)
    owui_thread = threading.Thread(target=owui_server.serve_forever, daemon=True)
    owui_thread.start()

    api_port = _free_port()
    env = os.environ.copy()
    env.update(
        {
            "SNFLWR_DATA_DIR": str(tmpdir),
            "DB_PATH": str(db_path),
            "DB_TYPE": "sqlite",
            "DB_ENCRYPTION_ENABLED": "false",
            "REDIS_ENABLED": "false",
            "SMTP_ENABLED": "false",
            "CSRF_COOKIE_SECURE": "false",
            "SNFLWR_RATE_LIMIT_DB": "memory",
            "SNFLWR_SHARED_STATE_DB": "memory",
            "OPEN_WEBUI_INTERNAL_URL": f"http://127.0.0.1:{owui_port}",
            "OPEN_WEBUI_URL": f"http://127.0.0.1:{owui_port}",
            "INTERNAL_API_KEY": "e2e-internal-key-for-dashboard-tests",
            "JWT_SECRET_KEY": "e2e-jwt-secret-key-for-dashboard-tests",
        }
    )

    # Run migrations cleanly against the isolated temp DB first.
    init_cmd = [
        sys.executable,
        "-c",
        (
            "from pathlib import Path; "
            "from storage.database import DatabaseManager; "
            "from database.migrations import runner; "
            f"runner.upgrade('head', manager=DatabaseManager(db_path=Path({str(db_path)!r}), db_type='sqlite'))"
        ),
    ]
    subprocess.run(init_cmd, cwd=str(REPO_ROOT), env=env, check=True)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(api_port),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    base_url = f"http://127.0.0.1:{api_port}"
    deadline = time.time() + 30.0
    ready = False
    while time.time() < deadline:
        if proc.poll() is not None:
            out = (
                proc.stdout.read().decode("utf-8", errors="replace")
                if proc.stdout
                else ""
            )
            raise RuntimeError(f"uvicorn exited prematurely:\n{out}")
        try:
            with urllib.request.urlopen(
                f"{base_url}/api/system/setup-status", timeout=2
            ) as resp:
                if resp.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.25)

    if not ready:
        proc.terminate()
        raise RuntimeError("Timed out waiting for live uvicorn test server")

    try:
        yield {"url": base_url, "db_path": db_path}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        owui_server.shutdown()
        owui_server.server_close()


@pytest.fixture(scope="module")
def browser_instance():
    try:
        pw = sync_playwright().start()
        browser = _launch_chromium(pw)
    except Exception as exc:
        pytest.skip(f"Chromium unavailable: {exc}")
    yield browser
    browser.close()
    pw.stop()


def _seed_safety_alert_and_incident(db_path: Path) -> tuple[str, int]:
    """Insert a real unresolved safety incident and parent alert for the first child."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        child = conn.execute(
            "SELECT profile_id, parent_id FROM child_profiles ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        assert child is not None, "Expected at least one child profile in DB"
        profile_id = child["profile_id"]
        parent_id = child["parent_id"]
        now = datetime.now(timezone.utc).isoformat()

        cur = conn.execute(
            """
            INSERT INTO safety_incidents
                (profile_id, incident_type, severity, content_snippet, timestamp, resolved)
            VALUES (?, 'bullying', 'major', 'Someone at school was mean to me', ?, 0)
            """,
            (profile_id, now),
        )
        incident_id = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO parent_alerts
                (parent_id, alert_type, severity, message, related_incident_id,
                 timestamp, acknowledged)
            VALUES (?, 'bullying', 'major', 'Bullying concern flagged for review', ?, ?, 0)
            """,
            (parent_id, incident_id, now),
        )
        conn.commit()
        return profile_id, incident_id
    finally:
        conn.close()


def _seed_false_positive(db_path: Path) -> int:
    """Insert an unreviewed false positive report into the live DB."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        child = conn.execute(
            "SELECT profile_id FROM child_profiles ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        assert child is not None
        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO safety_false_positives
                (profile_id, message_text, block_reason, triggered_keywords, educator_note, created_at)
            VALUES (?, 'Tell me about the Battle of Gettysburg', 'violence', '["battle"]',
                    'Standard US history homework question', ?)
            """,
            (child["profile_id"], now),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def test_parent_dashboard_full_lifecycle(live_stack, browser_instance):
    """First-run setup -> child creation (14 & 9 COPPA) -> safety resolve -> sign out."""
    base_url = live_stack["url"]
    db_path = live_stack["db_path"]

    ctx = browser_instance.new_context(viewport={"width": 1280, "height": 840})
    page = ctx.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        # 1. Fresh DB auto-switches to First-Run Setup
        resp = page.goto(f"{base_url}/dashboard", wait_until="networkidle")
        assert resp is not None and resp.status == 200
        page.wait_for_selector("#setup-form", timeout=10000)
        # The labels are dark and so is the page, so the form needs its light card.
        shade = page.eval_on_selector(
            ".login-card", "node => getComputedStyle(node).backgroundColor"
        )
        assert shade == "rgb(255, 255, 255)"

        page.fill("#setup-email", "owner@snflwr.test")
        page.fill("#setup-password", "StrongPass123!")
        page.fill("#setup-password-confirm", "StrongPass123!")
        page.click('#setup-form button[type="submit"]')

        # Auto-logged-in into dashboard shell with CSRF cookie issued
        page.wait_for_selector(".sidebar", timeout=10000)
        cookies = {c["name"]: c["value"] for c in ctx.cookies()}
        assert "csrf_token" in cookies

        # A page still loading when the parent moves on must not replace the page
        # they moved to: hold the overview's request until Children is showing.
        held = []
        page.route("**/api/safety/alerts/**", lambda route: held.append(route))
        page.goto(f"{base_url}/dashboard#/children")
        page.goto(f"{base_url}/dashboard#/overview")
        page.wait_for_selector("text=Welcome Back", timeout=10000)
        page.wait_for_timeout(300)
        page.goto(f"{base_url}/dashboard#/children")
        page.wait_for_selector("#add-child-btn", timeout=10000)
        assert held, "the overview never asked for its alerts"
        for route in held:
            route.continue_()
        page.unroute("**/api/safety/alerts/**")
        page.wait_for_timeout(1000)
        assert page.is_visible("#add-child-btn")

        # 2. Children view: create a 14-year-old profile
        page.goto(f"{base_url}/dashboard#/children", wait_until="networkidle")
        page.wait_for_selector("#add-child-btn", timeout=10000)
        page.click("#add-child-btn")
        page.wait_for_selector("#new-name")
        page.fill("#new-name", "Alex Rivera")
        page.fill("#new-age", "14")
        page.select_option("#new-grade", "9th")
        _OwuiStubHandler.refuses_the_administrator = True
        page.click('.modal button[type="submit"]')

        # The chat page doesn't know the administrator, so no chat login can be made.
        # The parent is told what to do and carries on.
        page.wait_for_selector("text=Alex Rivera cannot sign in to the chat yet")
        assert "/admin" in page.inner_text(".modal .msg-error")
        _OwuiStubHandler.refuses_the_administrator = False
        page.click('.modal button:has-text("Continue")')

        # Safety setup modal appears after that — dismiss it cleanly
        page.wait_for_selector(".sfx-modal", timeout=10000)
        page.keyboard.press("Escape")
        page.wait_for_selector(".sfx-modal", state="detached", timeout=5000)
        page.wait_for_selector("text=Alex Rivera", timeout=10000)

        # 3. Create an under-13 child and verify transparent COPPA notice appears
        page.click("#add-child-btn")
        page.wait_for_selector("#new-name")
        page.fill("#new-name", "Maya Rivera")
        page.fill("#new-age", "9")
        assert page.is_visible(".coppa-notice")
        page.select_option("#new-grade", "4th")
        page.click('.modal button[type="submit"]')
        # The chat login waits for the parent's consent, so there is none to show yet.
        page.wait_for_selector(".sfx-modal", timeout=10000)
        assert page.locator(".chat-credentials").count() == 0
        # Email is off here, as on a fresh home install: the parent is told what to
        # set up, and is not offered a button that can only fail.
        page.wait_for_selector(
            '.sfx-consent-note:has-text("email is not set up")', timeout=10000
        )
        assert not page.is_visible(".sfx-consent-btn")
        page.keyboard.press("Escape")
        page.wait_for_selector(".sfx-modal", state="detached", timeout=5000)
        page.wait_for_selector("text=Maya Rivera", timeout=10000)
        maya = page.locator(".profile-card", has_text="Maya Rivera")
        assert "consent" in maya.inner_text().lower()
        assert maya.locator('button:has-text("Chat Login")').count() == 0

        # 4. Seed a real safety alert + incident -> acknowledge & resolve in UI
        profile_id, _ = _seed_safety_alert_and_incident(db_path)
        page.goto(f"{base_url}/dashboard#/safety", wait_until="networkidle")
        page.wait_for_selector(".alert-card", timeout=10000)
        page.click('.alert-card button:has-text("Acknowledge")')
        page.wait_for_selector(".alert-card", state="detached", timeout=10000)

        # Open child incidents view — acknowledging the alert auto-resolves its
        # linked safety incident so the Overview/Safety banner clears cleanly.
        page.goto(
            f"{base_url}/dashboard#/safety?profileId={profile_id}&profileName=Alex",
            wait_until="networkidle",
        )
        page.wait_for_selector("text=Resolved", timeout=10000)

        # 5. Settings & Sign Out -> returns cleanly to Sign In (no deadlock)
        page.goto(f"{base_url}/dashboard#/settings", wait_until="networkidle")
        page.wait_for_selector("#settings-logout-btn", timeout=10000)
        page.click("#settings-logout-btn")
        page.wait_for_selector("#login-form", timeout=10000)

        assert page_errors == [], f"Unexpected JS errors: {page_errors}"
    finally:
        ctx.close()


def _password_list(page):
    """Students and passwords, as the administrator sees them."""
    page.wait_for_selector("#password-list", timeout=20000)
    rows = page.query_selector_all("#password-list tbody tr")
    cells = [[td.inner_text() for td in row.query_selector_all("td")] for row in rows]
    return {name: password for name, _, _, password in cells}


def _check_printed_slips(page, passwords):
    """The paper shows one slip per student and nothing else of the page."""
    page.evaluate("window.print = () => {}")
    page.click('button:has-text("Print Slips")')
    page.emulate_media(media="print")
    slips = page.locator(".print-slip")
    assert slips.count() == len(passwords)
    for index, (name, password) in enumerate(passwords.items()):
        text = slips.nth(index).inner_text()
        assert name in text and password in text
    assert not page.is_visible(".modal") and not page.is_visible("#app")
    page.emulate_media(media="screen")
    page.evaluate("window.dispatchEvent(new Event('afterprint'))")
    assert slips.count() == 0


def test_admin_spa_full_lifecycle(live_stack, browser_instance):
    """Strict offline CSP -> Admin login -> Family Provisioning -> Bulk Import -> False Positives."""
    base_url = live_stack["url"]
    db_path = live_stack["db_path"]

    ctx = browser_instance.new_context(viewport={"width": 1280, "height": 840})
    page = ctx.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        # 1. Verify strict offline CSP on /admin
        resp = page.goto(f"{base_url}/admin", wait_until="networkidle")
        assert resp is not None and resp.status == 200
        csp = resp.headers.get("content-security-policy", "")
        assert "fonts.googleapis.com" not in csp
        assert "fonts.gstatic.com" not in csp
        assert "'unsafe-inline'" not in csp

        # 2. Sign in with owner admin created during first-run setup
        page.wait_for_selector("#login-email", timeout=10000)
        page.fill("#login-email", "owner@snflwr.test")
        page.fill("#login-pass", "StrongPass123!")
        page.click("#login-btn")
        page.wait_for_selector(".sidebar-nav", timeout=10000)

        # 3. Parents view -> Provision Family (atomic parent + child via local OWUI stub)
        page.click('[data-v="users"]')
        page.wait_for_selector('button:has-text("Provision Family")', timeout=10000)
        page.click('button:has-text("Provision Family")')
        page.wait_for_selector("#provision-family-form", timeout=10000)
        page.fill("#fam-parent-name", "Jordan Reed")
        page.fill("#fam-parent-email", "jordan@family.test")
        page.fill("#fam-child-name-1", "Sam Reed")
        page.fill("#fam-child-dob-1", "2012-05-15")
        page.select_option("#fam-child-grade-1", "8th")
        page.click("#provision-family-btn")

        # Credentials summary modal appears
        page.wait_for_selector(".cred-box", timeout=10000)
        creds = page.inner_text(".cred-box")
        assert "Sam Reed" in creds
        page.click('button:has-text("Done")')
        page.wait_for_selector(".cred-box", state="detached", timeout=5000)
        page.wait_for_selector("text=Jordan Reed", timeout=10000)

        # 4. Students view -> Bulk Student CSV Import
        page.click('[data-v="students"]')
        page.wait_for_selector('button:has-text("Bulk Import")', timeout=10000)
        page.click('button:has-text("Bulk Import")')
        page.wait_for_selector("#bulk-roster-csv", timeout=10000)
        page.fill(
            "#bulk-roster-csv",
            "name,email,age,grade_level\nCasey Lin,casey@school.edu,14,9th\n"
            "Robin Ode,robin@school.edu,12,9th",
        )
        # Robin is under 13: the school consents, and says who it is.
        assert not page.is_visible("#bulk-school-name")
        page.check("#bulk-coppa-check")
        page.click("#bulk-import-btn")
        page.wait_for_selector("text=Enter the name of the school")
        page.fill("#bulk-school-name", "Lincoln School")
        page.fill("#bulk-consent-by", "Pat Doe, principal")
        page.click("#bulk-import-btn")
        imported = _password_list(page)
        assert set(imported) == {"Casey Lin", "Robin Ode"}
        assert imported["Casey Lin"] != imported["Robin Ode"]

        # The list is the only copy: nothing but Done closes it.
        page.keyboard.press("Escape")
        page.mouse.click(5, 5)
        assert _password_list(page) == imported
        with page.expect_download() as download:
            page.click('button:has-text("Download List")')
        saved = Path(download.value.path()).read_text(encoding="utf-8-sig")
        assert all(password in saved for password in imported.values())
        _check_printed_slips(page, imported)
        page.click('.modal button:has-text("Done")')
        page.wait_for_selector("#password-list", state="detached", timeout=5000)

        # A roster from before gets new passwords, a grade at a time or all at once.
        page.wait_for_selector("text=Casey Lin", timeout=10000)
        page.click('.header-actions button:has-text("New Passwords")')
        # Other tests here add children to the same install, some in this grade.
        ninth = page.locator('#new-passwords-for option:has-text("Grade 9th")')
        page.select_option("#new-passwords-for", ninth.get_attribute("value"))
        page.click('button:has-text("Make New Passwords")')
        renewed = _password_list(page)
        assert set(renewed) >= set(imported)
        assert not set(renewed.values()) & set(imported.values())
        page.click('.modal button:has-text("Done")')

        # The notice to parents changes: the school consents again for Robin.
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute(
                "UPDATE child_profiles SET coppa_verified = 0 "
                "WHERE parental_consent_method = 'institutional'"
            )
        page.click('[data-v="users"]')
        page.click('[data-v="students"]')
        page.click('button:has-text("Read and consent")')
        page.click("#renew-consent-btn")
        page.wait_for_selector("text=Check the box to consent.")
        page.check("#renew-coppa-check")
        page.fill("#renew-school-name", "Lincoln School")
        page.fill("#renew-consent-by", "Pat Doe, principal")
        page.click("#renew-consent-btn")
        page.wait_for_selector("text=Consent saved.")
        page.wait_for_selector("text=Casey Lin")
        assert not page.is_visible('button:has-text("Read and consent")')

        # 5. False Positives review queue -> Mark Reviewed
        _seed_false_positive(db_path)
        page.click('[data-v="false-positives"]')
        page.wait_for_selector('button:has-text("Mark Reviewed")', timeout=10000)
        assert "Battle of Gettysburg" in page.inner_text("main")
        page.click('button:has-text("Mark Reviewed")')
        page.wait_for_selector("text=No pending false positive reports.", timeout=10000)

        # 6. System & Package Updates view renders cleanly under strict CSP
        page.click('[data-v="updates"]')
        page.wait_for_selector("#updates-summary-grid", timeout=15000)
        assert "requirements.lock" in page.inner_text("main")

        assert page_errors == [], f"Unexpected JS errors: {page_errors}"
    finally:
        ctx.close()


def test_emailed_action_pages_render_under_strict_csp(live_stack, browser_instance):
    """Verify /verify-email, /reset-password, and /api/parental-consent/verify HTML pages."""
    base_url = live_stack["url"]
    ctx = browser_instance.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        for path in (
            "/verify-email?token=sample-invalid-token",
            "/reset-password?token=sample-invalid-token",
            "/api/parental-consent/verify?token=sample-invalid-token",
        ):
            resp = page.goto(f"{base_url}{path}", wait_until="networkidle")
            assert resp is not None and resp.status == 200
            assert "text/html" in resp.headers.get("content-type", "")
            page.wait_for_selector(".login-logo", timeout=10000)
            assert page.is_visible(".login-card")

        assert page_errors == [], f"Unexpected JS errors: {page_errors}"
    finally:
        ctx.close()


# ── Slow answers ──────────────────────────────────────────────────────────────
# The tests below stand in for a slow server by holding one answer back, moving
# on in the page, then letting the late answer arrive.

_CHILDREN = [
    {"profile_id": "child-a", "name": "Ann", "age": 14, "is_active": True},
    {"profile_id": "child-b", "name": "Ben", "age": 15, "is_active": True},
]


def _answer(page, url: str, body: dict) -> None:
    """Answer every request matching *url* with *body*."""
    page.route(url, lambda route: route.fulfill(json=body))


class _HeldAnswer:
    """Hold the answer to requests matching *url* until ``release`` is called."""

    def __init__(self, page, url: str):
        self._page = page
        self._routes: list = []
        page.route(url, lambda route: self._routes.append(route))

    def wait_until_asked(self) -> None:
        deadline = time.monotonic() + 10
        while not self._routes:
            assert time.monotonic() < deadline, "the page never sent the request"
            self._page.wait_for_timeout(20)

    def release(self, body: dict) -> None:
        for route in self._routes:
            with self._page.expect_response(route.request.url):
                route.fulfill(json=body)
        # Give the page time to act on the late answer before it is checked.
        self._page.wait_for_timeout(300)


@pytest.fixture(scope="module")
def parent_context(live_stack, browser_instance):
    """One signed-in parent, shared so the tests stay under the sign-in limit."""
    ctx = browser_instance.new_context(viewport={"width": 1280, "height": 840})
    page = ctx.new_page()
    page.set_default_timeout(10000)
    page.goto(f"{live_stack['url']}/dashboard", wait_until="networkidle")
    if page.is_visible("#setup-form"):
        page.fill("#setup-email", "owner@snflwr.test")
        page.fill("#setup-password", "StrongPass123!")
        page.fill("#setup-password-confirm", "StrongPass123!")
        page.click('#setup-form button[type="submit"]')
    else:
        page.fill("#email", "owner@snflwr.test")
        page.fill("#password", "StrongPass123!")
        page.click("#login-btn")
    page.wait_for_selector(".sidebar", timeout=10000)
    page.wait_for_load_state("networkidle")
    yield page
    ctx.close()


@pytest.fixture
def parent_page(parent_context):
    """The signed-in parent dashboard with two children and no alerts."""
    page = parent_context
    page.goto(page.url.split("#")[0] + "#/settings")
    page.wait_for_selector("#settings-logout-btn", timeout=10000)
    _answer(page, "**/api/profiles/parent/**", {"profiles": _CHILDREN})
    _answer(page, "**/api/safety/alerts/**", {"alerts": []})
    _answer(page, "**/api/safety/incidents/**", {"incidents": []})
    yield page
    page.unroute_all()


@pytest.fixture(scope="module")
def admin_context(live_stack, browser_instance, parent_context):
    """The owner signed in to the admin dashboard."""
    ctx = browser_instance.new_context(viewport={"width": 1280, "height": 840})
    page = ctx.new_page()
    page.set_default_timeout(10000)
    page.goto(f"{live_stack['url']}/admin", wait_until="networkidle")
    page.fill("#login-email", "owner@snflwr.test")
    page.fill("#login-pass", "StrongPass123!")
    page.click("#login-btn")
    page.wait_for_selector("#main .stat-card", timeout=10000)
    yield page
    ctx.close()


@pytest.fixture
def admin_page(admin_context):
    yield admin_context
    admin_context.unroute_all()


def test_activity_of_one_child_is_never_shown_under_another(parent_page):
    page = parent_page
    slow = _HeldAnswer(page, "**/api/analytics/usage/child-a?*")
    _answer(page, "**/api/analytics/usage/child-b?*", {"total_sessions": 2})
    _answer(page, "**/api/analytics/activity/**", {"sessions": []})

    page.evaluate("location.hash = '#/activity'")
    slow.wait_until_asked()
    page.select_option("#activity-profile", "child-b")
    page.wait_for_selector("#activity-content .stat-row", timeout=10000)
    slow.release({"total_sessions": 111})

    assert page.input_value("#activity-profile") == "child-b"
    assert "111" not in page.inner_text("#activity-content")


def test_an_open_chat_closes_with_its_page(parent_page):
    """Going back must not leave a child's chat on top of another page."""
    page = parent_page
    _answer(page, "**/api/analytics/usage/**", {"total_sessions": 1})
    _answer(
        page,
        "**/api/analytics/activity/**",
        {"sessions": [{"session_id": "s1", "started_at": "2026-12-01T15:00:00Z"}]},
    )
    _answer(
        page,
        "**/api/analytics/messages/**",
        {"messages": [{"role": "user", "content": "How do plants eat?"}]},
    )
    page.evaluate("location.hash = '#/activity'")
    page.click('#activity-content button:text-is("View")')
    page.wait_for_selector(".transcript-msg", timeout=10000)

    page.go_back()

    page.wait_for_selector("#settings-logout-btn", timeout=10000)
    assert page.locator(".transcript-modal").count() == 0


def test_two_sessions_on_one_day_are_one_bar(parent_page):
    page = parent_page
    _answer(page, "**/api/analytics/usage/**", {"total_sessions": 2})
    # Local times: the browser's day decides, whatever zone the test runs in.
    started = page.evaluate(
        "[9, 21].map((hour) => new Date(2026, 11, 23, hour).toISOString())"
    )
    sessions = [
        {"session_id": at, "started_at": at, "duration_minutes": 15} for at in started
    ]
    _answer(page, "**/api/analytics/activity/**", {"sessions": sessions})

    page.evaluate("location.hash = '#/activity'")

    chart = page.wait_for_selector("#activity-content svg[role=img]", timeout=10000)
    assert chart.get_attribute("aria-label") == "Minutes per day: 12/23 30"


def test_study_notes_of_one_child_are_never_shown_under_another(parent_page):
    page = parent_page

    def notes(title: str) -> dict:
        note = {"note_id": title, "title": title, "content": "x", "subject": "math"}
        return {"notes": [note]}

    slow_notes = _HeldAnswer(page, "**/api/vault/child-a/notes")
    slow_search = _HeldAnswer(page, "**/api/vault/child-a/search?*")
    _answer(page, "**/api/vault/child-b/notes", notes("Note of Ben"))

    page.evaluate("location.hash = '#/vault'")
    slow_notes.wait_until_asked()
    page.fill("#vault-search-q", "fractions")
    page.press("#vault-search-q", "Enter")
    slow_search.wait_until_asked()
    page.select_option("#vault-profile-select", "child-b")
    page.wait_for_selector("text=Note of Ben", timeout=10000)
    slow_notes.release(notes("Note of Ann"))
    hit = {"title": "Hit of Ann", "subject": "math", "score": 1, "excerpt": "x"}
    slow_search.release({"hits": [hit]})

    assert page.input_value("#vault-profile-select") == "child-b"
    assert page.is_visible("text=Note of Ben")
    assert "of Ann" not in page.inner_text("#main-content")


def test_incidents_always_match_the_selected_time_range(parent_page):
    page = parent_page

    def incidents(count: int) -> dict:
        return {
            "incidents": [
                {"incident_id": i, "severity": "major", "incident_type": "bullying"}
                for i in range(count)
            ]
        }

    slow = _HeldAnswer(page, "**/api/safety/incidents/child-a?days=90")
    _answer(page, "**/api/safety/incidents/child-a?days=7", incidents(1))

    page.evaluate("location.hash = '#/safety?profileId=child-a&profileName=Ann'")
    page.click('button:has-text("90 days")')
    slow.wait_until_asked()
    page.click('button:text-is("7 days")')
    page.wait_for_selector(".incidents-body tbody tr", timeout=10000)
    slow.release(incidents(5))

    assert page.inner_text("#incidents-summary") == "1 incident in the last 7 days"
    assert page.locator(".incidents-body tbody tr").count() == 1


def test_a_parent_sees_what_is_deleted_soon_and_can_open_it(parent_page):
    page = parent_page
    soon = [
        {"kind": "incident", "profile_id": "child-a", "count": 2},
        {"kind": "consent", "profile_id": "child-b", "count": 1},
    ]
    _answer(
        page,
        "**/api/profiles/parent/*/upcoming-deletions",
        {"deletions": [{**item, "delete_on": "2027-01-05"} for item in soon]},
    )
    old = {"incident_id": 1, "severity": "major", "incident_type": "bullying"}
    _answer(
        page,
        "**/api/safety/incidents/child-a?days=3650",
        {"incidents": [old, {**old, "incident_id": 2}]},
    )

    page.evaluate("location.hash = '#/overview'")
    page.wait_for_selector(
        "text=2 safety records about Ann will be deleted on January 5, 2027"
    )
    assert page.is_visible("text=Ben's profile will be deleted on January 5, 2027")
    page.click("text=Open Safety Records")
    page.wait_for_selector(".incidents-body tbody tr")
    assert page.inner_text("#incidents-summary") == "2 incidents in all"
    assert page.locator('button:text-is("Resolve")').count() == 2


def test_a_failed_check_for_deletions_is_not_shown_as_nothing(parent_page):
    page = parent_page
    page.route(
        "**/api/profiles/parent/*/upcoming-deletions",
        lambda route: route.fulfill(status=503, json={"detail": "x"}),
    )
    page.evaluate("location.hash = '#/overview'")
    page.wait_for_selector("text=Could not check whether anything will be deleted soon")


def test_a_new_address_is_used_after_its_code(parent_page):
    page = parent_page
    asked, typed = [], []

    def ask(route):
        asked.append(route.request.post_data_json)
        route.fulfill(json={"status": "code_sent"})

    def confirm(route):
        typed.append(route.request.post_data_json)
        if len(typed) == 1:
            route.fulfill(status=400, json={"detail": "That code is wrong"})
        else:
            route.fulfill(json={"status": "success", "email": "new@family.example"})

    page.route("**/api/auth/change-email", ask)
    page.route("**/api/auth/change-email/confirm", confirm)
    page.goto(page.url.split("#")[0] + "#/overview")
    page.goto(page.url.split("#")[0] + "#/settings")
    code = page.locator("#settings-email-code")
    expect(code).to_be_hidden()

    page.fill("#settings-notif-email", "New@family.example")
    page.click('button:text-is("Send code")')
    expect(page.get_by_text("Please enter your password.")).to_be_visible()
    assert asked == []
    password = page.locator("#settings-email-pass")
    password.fill("Family-Pass-1!")
    page.click('button:text-is("Send code")')
    expect(page.get_by_text("We sent a code to New@family.example")).to_be_visible()
    expect(code).to_be_focused()
    code.fill("ABCD-2345")
    page.click('button:text-is("Confirm address")')
    expect(page.get_by_text("That code is wrong")).to_be_visible()
    code.press("Enter")
    expect(page.get_by_text("Notification email updated.")).to_be_visible()
    expect(code).to_be_hidden()
    expect(page.locator("#settings-notif-email")).to_have_value("new@family.example")
    expect(password).to_have_value("")
    assert asked == [{"new_email": "New@family.example", "password": "Family-Pass-1!"}]
    assert typed == [{"new_email": "New@family.example", "code": "ABCD-2345"}] * 2


def test_slow_admin_page_never_replaces_the_next_one(admin_page):
    page = admin_page
    slow = _HeldAnswer(page, "**/api/admin/stats")

    page.click('[data-v="audit"]')
    page.click('[data-v="overview"]')
    slow.wait_until_asked()
    page.click('[data-v="users"]')
    page.wait_for_selector('button:has-text("Provision Family")', timeout=10000)
    slow.release({"pending_alerts": 0})

    assert page.is_visible('button:has-text("Provision Family")')


def test_admin_sees_and_retries_unfinished_chat_deletions(admin_page):
    page = admin_page
    reason = "The chat page did not answer."
    state = {"unfinished": 2, "since": "2026-12-01T15:00:00+00:00", "reason": reason}
    _answer(page, "**/api/admin/chat-deletions", state)
    _answer(page, "**/api/admin/chat-deletions/retry", {**state, "unfinished": 1})

    page.click('[data-v="audit"]')
    page.click('[data-v="overview"]')
    banner = page.locator("#main .msg-warning")
    expect(banner).to_contain_text("The chats of 2 deleted children are still")
    expect(banner).to_contain_text(reason)

    banner.locator('button:text-is("Try again")').click()
    expect(banner).to_contain_text("The chats of 1 deleted child are still")

    done = {"unfinished": 0, "since": None, "reason": None}
    _answer(page, "**/api/admin/chat-deletions/retry", done)
    banner.locator('button:text-is("Try again")').click()
    expect(banner).to_have_count(0)


def test_both_pages_say_when_the_mail_server_cannot_be_used(parent_page, admin_page):
    account = {"email_ready": True, "email_problem": "certificate"}
    _answer(parent_page, "**/api/auth/account", account)
    parent_page.evaluate("location.hash = '#/overview'")
    notice = parent_page.locator(
        '.alert-card:has-text("Email alerts are not going out")'
    )
    expect(notice).to_contain_text("certificate could not be verified")
    expect(notice).to_contain_text("does not mean that a child reported something")

    state = {"problem": None, "address": None, "sent_at": None, "tutor_open": True}
    path = "**/api/admin/safety-contact"
    _answer(admin_page, path, {**state, "email_problem": "sign_in"})
    admin_page.click('[data-v="audit"]')
    admin_page.click('[data-v="overview"]')
    banner = admin_page.locator(
        '#main .msg-warning:has-text("No emails are going out")'
    )
    expect(banner).to_contain_text("did not accept SMTP_USERNAME")


def test_the_overview_says_that_the_safety_check_is_behind(parent_page):
    account = {"email_ready": True, "safety_check_behind": True}
    _answer(parent_page, "**/api/auth/account", account)
    parent_page.evaluate("location.hash = '#/activity'")
    parent_page.evaluate("location.hash = '#/overview'")
    notice = parent_page.locator('.alert-card:has-text("safety check is running late")')
    expect(notice).to_contain_text("Every family that uses this snflwr.ai")
    expect(notice).to_contain_text("does not mean that a child reported something")


def _open_admin(page, view: str) -> None:
    """Draw the page anew, also when it is open already."""
    other = "audit" if view != "audit" else "overview"
    page.click(f'[data-v="{other}"]')
    page.click(f'[data-v="{view}"]')


def _open_overview(page) -> None:
    page.evaluate("location.hash = '#/activity'")
    page.evaluate("location.hash = '#/overview'")


def test_both_pages_say_that_a_security_update_is_out(parent_page, admin_page):
    newer = {
        "version": "9.8.0",
        "installed": "9.7.0",
        "security": True,
        "notes_url": "https://github.com/jontyler21/snflwr.ai/releases/tag/v9.8.0",
        "guide_url": "https://github.com/jontyler21/snflwr.ai/blob/v9.8.0/g.md",
    }
    _answer(parent_page, "**/api/auth/account", {"newer_version": newer})
    _open_overview(parent_page)
    card = parent_page.locator('.alert-card:has-text("snflwr.ai 9.8.0 is out")')
    expect(card).to_contain_text("Security update")
    expect(card.get_by_role("link", name="How to update")).to_have_attribute(
        "href", newer["guide_url"]
    )

    state = {"on": True, "may_be_switched": True, "checked_at": None, "newer": newer}
    _answer(admin_page, "**/api/admin/updates/notice", state)
    _open_admin(admin_page, "overview")
    banner = admin_page.get_by_role("alert").filter(has_text="Security update")
    expect(banner).to_contain_text("fixes a security problem in 9.7.0")


def test_the_daily_check_is_switched_off_on_the_page(admin_page):
    page = admin_page
    # The list of packages asks the internet.
    page.route("**/api/admin/updates/status*", lambda route: route.abort())
    _open_admin(page, "updates")
    page.wait_for_selector("#main .msg-error, #update-check-card")
    if not page.locator("#update-check-card").count():
        report = {"packages": [], "commands": {}, "app": {}, "summary": {}}
        page.unroute_all()
        _answer(page, "**/api/admin/updates/status*", report)
        _open_admin(page, "updates")
    box = page.get_by_label("Look once a day")
    expect(box).to_be_checked()
    box.uncheck()
    expect(page.locator(".toast", has_text="no longer looks")).to_be_visible()
    _open_admin(page, "updates")
    expect(page.get_by_label("Look once a day")).not_to_be_checked()
    page.get_by_label("Look once a day").check()
    expect(page.locator(".toast", has_text="looks once a day")).to_be_visible()


def test_the_tutor_is_paused_and_opened_again(parent_page, admin_page):
    page = admin_page
    _open_admin(page, "overview")
    page.get_by_role("button", name="Pause for all students").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("alerts still go out")
    expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
    dialog.get_by_role("button", name="Pause for all students").click()
    again = page.get_by_role("button", name="Open the tutor again")
    expect(again).to_be_focused()

    _open_overview(parent_page)
    notice = parent_page.locator(".alert-card", has_text="paused for all students")
    expect(notice).to_contain_text("alerts still reach you")

    again.click()
    expect(page.get_by_role("button", name="Pause for all students")).to_be_focused()
    _open_overview(parent_page)
    parent_page.wait_for_selector(".stat-row")
    expect(notice).to_have_count(0)


def test_the_support_report_is_read_and_changed_before_it_is_saved(admin_page):
    page = admin_page
    _open_admin(page, "overview")
    page.get_by_role("button", name="Make a Support Report").click()
    box = page.get_by_label("The report")
    expect(box).to_be_focused()
    text = box.input_value()
    assert "snflwr.ai support report" in text
    assert "@" not in text and "/tmp" not in text
    # A click beside the dialog must not throw away what they wrote.
    box.fill("The chat page stays white.\n" + text)
    page.mouse.click(5, 5)
    with page.expect_download() as download:
        page.get_by_role("button", name="Save as a file").click()
    saved = Path(download.value.path()).read_text(encoding="utf-8")
    assert saved.startswith("The chat page stays white.\nsnflwr.ai support report")
    page.get_by_role("dialog").get_by_role("button", name="Close").click()
    expect(page.get_by_role("dialog")).to_have_count(0)


def test_a_policy_change_goes_from_the_admin_page_to_the_parent(
    parent_page, admin_page
):
    page = admin_page
    # Whoever runs a home server is told as a parent once a child is here.
    child = parent_page.evaluate("""async () => {
        const { apiRequest } = await import('/dashboard/static/core/api.js');
        const { getParentId } = await import('/dashboard/static/core/session.js');
        const child = await apiRequest('POST', '/api/profiles/', {
            parent_id: getParentId(), name: 'Cleo', age: 14, grade_level: '9th' });
        return child.profile_id;
    }""")
    _open_admin(page, "policy")
    page.fill("#policy-what", "Chats are kept for 90 days.\nNo <b>names</b>.")
    page.get_by_role("button", name="Tell parents").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Tell parents").click()
    told = page.locator(".policy-change")
    expect(told).to_contain_text("No <b>names</b>.")
    expect(told).to_contain_text("told, 0 confirmed")

    _open_overview(parent_page)
    card = parent_page.locator(".alert-card", has_text="The privacy policy changes on")
    expect(card).to_contain_text("No <b>names</b>.")
    card.get_by_role("button", name="I have read this").click()
    expect(card).to_have_count(0)

    _open_admin(page, "policy")
    expect(told).to_contain_text("1 confirmed")
    page.get_by_role("button", name="Take back").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Take back").click()
    expect(page.locator("#main")).to_contain_text("No change has been announced")
    parent_page.evaluate(
        """async (child) => {
            const { apiRequest } = await import('/dashboard/static/core/api.js');
            await apiRequest('DELETE', `/api/profiles/${child}`);
        }""",
        child,
    )


def test_admin_types_the_code_of_the_outside_adult(admin_page):
    page = admin_page
    state = {
        "problem": "unconfirmed",
        "address": "nurse@school.example",
        "sent_at": "2026-12-24T15:00:00+00:00",
        "tutor_open": False,
    }
    _answer(page, "**/api/admin/safety-contact", state)
    _answer(page, "**/api/admin/safety-contact/send-again", state)
    page.route(
        "**/api/admin/safety-contact/confirm",
        lambda route: route.fulfill(status=400, json={"detail": "Not the code"}),
    )
    page.click('[data-v="audit"]')
    page.click('[data-v="overview"]')
    banner = page.locator("#main .msg-warning")
    expect(banner).to_contain_text("nurse@school.example")
    expect(banner).to_contain_text("Students can't use the tutor")

    banner.locator('button:text-is("Send again")').click()
    expect(page.locator(".toast-success").last).to_contain_text("on its way")

    banner.get_by_label("Code from the email").fill("ABCD-2345")
    banner.locator('button:text-is("Confirm")').click()
    expect(page.locator(".toast-error").last).to_contain_text("Not the code")
    expect(banner.get_by_label("Code from the email")).to_have_value("ABCD-2345")

    typed = []

    def confirmed(route):
        typed.append(route.request.post_data_json)
        route.fulfill(json={**state, "problem": None, "tutor_open": True})

    page.route("**/api/admin/safety-contact/confirm", confirmed)
    banner.get_by_label("Code from the email").press("Enter")
    expect(banner).to_have_count(0)
    assert typed == [{"code": "ABCD-2345"}]


def test_admin_is_told_when_unfinished_deletions_cannot_be_checked(admin_page):
    page = admin_page
    page.route(
        "**/api/admin/chat-deletions",
        lambda route: route.fulfill(status=503, json={"detail": "Try later"}),
    )
    page.click('[data-v="audit"]')
    page.click('[data-v="overview"]')
    banner = page.locator("#main .msg-warning")
    expect(banner).to_contain_text("Could not check")

    done = {"unfinished": 0, "since": None, "reason": None}
    _answer(page, "**/api/admin/chat-deletions", done)
    banner.locator('button:text-is("Check again")').click()
    expect(banner).to_have_count(0)


def test_admin_is_told_when_a_deleted_childs_chats_remain(admin_page):
    page = admin_page
    child = {"profile_id": "child-a", "name": "Ann", "age": 9, "is_active": True}
    _answer(page, "**/api/admin/profiles/all*", {"profiles": [child], "total": 1})
    page.route(
        "**/api/admin/profiles/child-a",
        lambda route: route.fulfill(json={"success": True, "chats_removed": False}),
    )
    page.click('[data-v="students"]')
    page.locator('#main tbody button:text-is("Delete")').click()
    page.locator('[role="alertdialog"] button:text-is("Delete")').click()
    expect(page.locator(".toast-error").last).to_contain_text("still has the chats")


def test_menu_shows_how_many_safety_alerts_are_waiting(parent_page):
    page = parent_page
    alerts = [
        {"alert_id": i, "severity": "major", "alert_type": "bullying", "message": "x"}
        for i in (1, 2)
    ]
    _answer(page, "**/api/safety/alerts/**", {"alerts": alerts})
    _answer(page, "**/api/safety/alerts/*/acknowledge", {"success": True})
    badge = page.locator(".sidebar [data-safety-badge]")

    page.evaluate("location.hash = '#/safety'")
    page.wait_for_selector(".alert-card", timeout=10000)
    assert badge.is_visible()
    assert badge.inner_text() == "2"

    page.locator('.alert-card button:has-text("Acknowledge")').first.click()
    expect(page.locator(".alert-card")).to_have_count(1, timeout=10000)
    assert badge.inner_text() == "1"


def _use_skip_link(page) -> str:
    """Follow the skip link by keyboard and return the id of what has focus."""
    page.focus(".skip-link")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    return page.evaluate("document.activeElement.id")


def test_skip_link_keeps_the_current_page(parent_page, admin_page):
    parent_page.evaluate("location.hash = '#/children'")
    parent_page.wait_for_selector("text=Ann", timeout=10000)
    assert _use_skip_link(parent_page) == "main-content"
    assert parent_page.is_visible("#add-child-btn")
    assert parent_page.evaluate("location.hash") == "#/children"

    admin_page.click('[data-v="users"]')
    admin_page.wait_for_selector('button:has-text("Provision Family")', timeout=10000)
    assert _use_skip_link(admin_page) == "main"
    assert admin_page.is_visible('button:has-text("Provision Family")')
    assert admin_page.evaluate("location.hash") == "#/users"


def test_parent_gets_a_chat_login_for_a_child(live_stack, parent_context):
    """Add a child, read the login, make a new password, without the admin page."""
    base_url = live_stack["url"]
    _OwuiStubHandler.has_administrator = True
    page = parent_context
    page.set_viewport_size({"width": 390, "height": 844})
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    try:
        page.goto(f"{base_url}/dashboard#/children")
        page.click("#add-child-btn")
        page.fill("#new-name", "Sky Rivera")
        page.fill("#new-age", "14")
        page.select_option("#new-grade", "9th")
        page.click('.modal button[type="submit"]')

        page.wait_for_selector(".chat-credentials", timeout=10000)
        login = page.inner_text(".chat-credentials")
        assert "sky@snflwr.local" in login
        first_password = page.locator(".login-row dd").nth(2).inner_text()
        assert re.fullmatch("[a-z]{9,18}", first_password)

        # A stray tap beside the card must not lose the password.
        page.mouse.click(5, 5)
        assert page.is_visible(".chat-credentials")
        page.click('.modal button:has-text("Continue")')
        page.wait_for_selector(".sfx-modal", timeout=10000)
        assert "Not every report reaches you" in page.inner_text(".sfx-held-back")
        page.keyboard.press("Escape")

        card = page.locator(".profile-card", has_text="Sky Rivera")
        card.wait_for(timeout=10000)
        assert "No chat login" not in card.inner_text()
        card.locator('button:has-text("New Chat Password")').click()
        page.click('button:has-text("Make New Password")')
        page.wait_for_selector(".chat-credentials", timeout=10000)
        assert page.locator(".login-row dd").nth(2).inner_text() != first_password
        assert "signed out on every device" in page.inner_text(".modal-body")
        page.click('.modal button:has-text("Done")')
        page.wait_for_selector(".chat-credentials", state="detached", timeout=5000)

        # The check for signs of harm did not run on some messages. The parent is
        # sent to the chats, and the safety banner does not blame the child.
        conn = sqlite3.connect(str(live_stack["db_path"]))
        sky = conn.execute(
            "SELECT profile_id FROM child_profiles ORDER BY created_at DESC LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO safety_incidents (profile_id, incident_type, severity, "
            "content_snippet, timestamp, resolved) VALUES "
            "(?, 'disclosure_check_unavailable', 'minor', '', ?, 0)",
            (sky, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()
        page.goto(f"{base_url}/dashboard#/overview")
        notice = page.locator(".alert-card", has_text="not fully checked")
        notice.wait_for(timeout=10000)
        assert "Sky Rivera" in notice.inner_text()
        assert notice.locator("a").get_attribute("href").endswith(sky)
        notice.locator('button:has-text("I Have Read Them")').click()
        notice.wait_for(state="detached", timeout=10000)

        assert page_errors == [], f"Unexpected JS errors: {page_errors}"
    finally:
        page.set_viewport_size({"width": 1280, "height": 840})


@pytest.fixture
def phone(live_stack, browser_instance, parent_page):
    """The signed-in parent on a phone, with one child's chats and one report."""
    stored = json.dumps(parent_page.evaluate("({...sessionStorage})"))
    ctx = browser_instance.new_context(
        viewport={"width": 390, "height": 844},
        is_mobile=True,
        has_touch=True,
        storage_state=parent_page.context.storage_state(),
    )
    page = ctx.new_page()
    page.add_init_script(f"Object.assign(sessionStorage, {stored})")
    page.set_default_timeout(10000)
    _answer(page, "**/api/profiles/parent/**", {"profiles": _CHILDREN})
    alert = {"severity": "major", "alert_type": "bullying", "message": "x"}
    _answer(page, "**/api/safety/alerts/**", {"alerts": [{"alert_id": 1, **alert}]})
    incident = {"incident_id": 1, "severity": "major", "incident_type": "bullying"}
    _answer(page, "**/api/safety/incidents/**", {"incidents": [incident]})
    _answer(page, "**/api/analytics/usage/**", {"total_sessions": 14})
    sessions = [
        {"session_id": f"s{day}", "started_at": f"2026-12-{day:02}T15:00:00Z"}
        for day in range(1, 15)
    ]
    _answer(page, "**/api/analytics/activity/**", {"sessions": sessions})
    _answer(page, "**/api/analytics/messages/**", {"messages": []})
    page.goto(f"{live_stack['url']}/dashboard")
    yield page
    ctx.close()


# What a thumb can't use on the open page: controls that are off the screen, that are
# smaller than 44 pixels, or that make an iPhone zoom in when they are tapped.
_UNUSABLE = """(width) => {
  const wide = document.documentElement.scrollWidth - width;
  const found = wide > 0 ? [`the page is ${wide}px too wide`] : [];
  for (const node of document.querySelectorAll('button, a.btn, input, select, textarea')) {
    const box = node.getBoundingClientRect();
    if (!box.width) continue;
    const name = node.id || node.textContent;
    if (box.left < 0 || box.right > width) found.push(`${name}: off the screen`);
    if (box.height < 44 || box.width < 44) found.push(`${name}: too small`);
    if (node.matches('input, select, textarea') && parseFloat(getComputedStyle(node).fontSize) < 16)
      found.push(`${name}: an iPhone zooms in`);
  }
  return found;
}"""


@pytest.mark.parametrize("width", [320, 390, 768])
def test_every_control_can_be_used_on_a_phone_or_tablet(phone, width):
    phone.set_viewport_size({"width": width, "height": 844})
    ready = {
        "overview": ".profile-quick-links",
        "safety": ".alert-card",
        "safety?profileId=child-a&profileName=Ann": ".table-actions",
        "activity": 'button:text-is("View")',
        "children": "#add-child-btn",
        "vault": "#vault-search-q",
        "settings": "#settings-logout-btn",
    }
    for view, control in ready.items():
        phone.evaluate("(view) => { location.hash = '#/' + view; }", view)
        phone.wait_for_selector(control)
        assert phone.evaluate(_UNUSABLE, width) == [], view

    signed_out = phone.context.new_page()
    signed_out.set_viewport_size({"width": width, "height": 844})
    signed_out.goto(phone.url.split("#")[0])
    signed_out.wait_for_selector("#login-form")
    assert signed_out.evaluate(_UNUSABLE, width) == []
    signed_out.tap("#show-register")
    signed_out.wait_for_selector("#register-form")
    assert signed_out.evaluate(_UNUSABLE, width) == []


def test_the_alert_count_leaves_the_phone_menu_in_place(phone):
    safety = phone.locator('.nav-bottom [data-view="safety"]')
    expect(safety.locator("[data-safety-badge]")).to_be_visible()
    icons = phone.locator(".nav-bottom .nav-icon")
    tops = {round(icons.nth(i).bounding_box()["y"]) for i in range(icons.count())}
    assert max(tops) - min(tops) <= 2
    badge = safety.locator("[data-safety-badge]").bounding_box()
    assert badge["y"] + badge["height"] <= 844


def test_the_dates_under_the_chart_do_not_overlap(phone):
    phone.evaluate("location.hash = '#/activity'")
    phone.wait_for_selector(".chart-container svg")
    boxes = phone.eval_on_selector_all(
        ".chart-container svg text",
        "nodes => nodes.filter(n => n.textContent.includes('/'))"
        ".map(n => n.getBoundingClientRect()).map(b => [b.left, b.right])",
    )
    assert len(boxes) > 2
    assert all(a[1] < b[0] for a, b in zip(boxes, boxes[1:]))


# ---------------------------------------------------------------------------
# A parent deletes the account
# ---------------------------------------------------------------------------


def test_the_owner_is_told_why_the_account_stays(parent_page):
    page = parent_page
    refused = page.locator("#delete-account-refused")
    expect(refused).to_contain_text("This account runs snflwr.ai")
    expect(refused).to_contain_text("Delete All Data")
    expect(page.locator("#delete-account-btn")).to_have_count(0)


@pytest.fixture
def second_parent(live_stack, browser_instance, parent_context):
    """A parent with two children, on a phone, who is not the owner."""
    ctx = browser_instance.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    page = ctx.new_page()
    page.set_default_timeout(10000)
    email = f"parent-{uuid.uuid4().hex[:8]}@snflwr.test"
    page.goto(f"{live_stack['url']}/dashboard", wait_until="networkidle")
    page.tap("#show-register")
    page.fill("#reg-email", email)
    page.fill("#reg-password", "StrongPass123!")
    page.fill("#reg-password-confirm", "StrongPass123!")
    page.tap('#register-form button[type="submit"]')
    page.wait_for_selector("text=Account created!")
    page.fill("#email", email)
    page.fill("#password", "StrongPass123!")
    page.tap("#login-btn")
    page.wait_for_selector("text=Welcome Back")
    for name in ("Robin", "Kim"):
        status = page.evaluate(
            """async (name) => {
              const { apiRequest } = await import('/dashboard/static/core/api.js');
              const { getParentId } = await import('/dashboard/static/core/session.js');
              const child = await apiRequest('POST', '/api/profiles/', {
                parent_id: getParentId(), name, age: 14, grade_level: '9th',
              });
              return child.name;
            }""",
            name,
        )
        assert status == name
    yield page
    ctx.close()


def test_a_parent_deletes_the_account(live_stack, second_parent):
    page = second_parent
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    parent_id = page.evaluate(
        "import('/dashboard/static/core/session.js').then(m => m.getParentId())"
    )
    assert parent_id
    page.evaluate("location.hash = '#/settings'")
    page.tap("#delete-account-btn")

    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("everything about")
    expect(dialog).to_contain_text("Backup copies, for up to 30 days")
    for name in ("Robin", "Kim"):
        expect(dialog.locator("#delete-account-who")).to_contain_text(name)
    for width in (320, 390, 768):
        page.set_viewport_size({"width": width, "height": 844})
        found = page.evaluate(_UNUSABLE, width)
        assert [f for f in found if "zooms" in f or "too wide" in f] == [], width
        for control in dialog.locator("button, input").all():
            box = control.bounding_box()
            assert box["height"] >= 44 and box["x"] >= 0, control
            assert box["x"] + box["width"] <= width, control
    page.set_viewport_size({"width": 390, "height": 844})

    with page.expect_download() as download:
        dialog.get_by_label("Export Kim's data").tap()
    assert json.loads(download.value.path().read_text())["profile"]["name"] == "Kim"

    delete = dialog.get_by_role("button", name="Delete account permanently")
    delete.tap()
    expect(dialog.get_by_role("alert")).to_contain_text("Type your password")
    page.fill("#delete-account-password", "Wrong-Pass1!")
    delete.tap()
    expect(dialog.get_by_role("alert")).to_contain_text("Nothing was deleted")
    page.fill("#delete-account-password", "StrongPass123!")
    delete.tap()

    title = page.get_by_role("heading", name="Your account is deleted")
    expect(title).to_be_focused()
    expect(page.locator(".account-deleted")).to_contain_text("could not send")
    page.reload()
    page.wait_for_selector("#login-form")

    conn = sqlite3.connect(str(live_stack["db_path"]))
    left = [
        conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE parent_id = ?", (parent_id,)
        ).fetchone()[0]
        for table in ("accounts", "child_profiles")
    ]
    conn.close()
    assert left == [0, 0]
    assert page_errors == []


def test_a_session_that_ended_asks_once_and_shows_the_sign_in(second_parent):
    """Signing out used to be refused, which signed the parent out again, for ever."""
    page = second_parent
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/logout" in r.url else None)
    page.evaluate("sessionStorage.setItem('sf_token', 'x'.repeat(64))")
    page.evaluate("location.hash = '#/children'")
    page.wait_for_selector("#login-form")
    page.wait_for_timeout(500)
    assert len(asked) <= 1


# For somebody who hears the page or works without a mouse -------------------------------

_SPOKEN = """() => {
  window.spoken = [];
  for (const region of document.querySelectorAll('.sr-only[aria-live]')) {
    new MutationObserver(() => {
      if (region.textContent) window.spoken.push(region.textContent);
    }).observe(region, { childList: true, characterData: true, subtree: true });
  }
}"""


def _wait_until_said(page, words: str) -> None:
    page.wait_for_function(
        "(words) => window.spoken.some((said) => said.includes(words))", arg=words
    )


def _focused(page) -> str:
    """What has the focus, as a screen reader would name it."""
    return page.evaluate("""() => {
      const now = document.activeElement;
      return now.getAttribute('aria-label') || now.id || now.className || now.tagName;
    }""")


def test_every_page_says_which_one_it_is(parent_page, admin_page):
    """Nothing is loaded anew, so a screen reader is told by nothing else."""
    parent_page.evaluate(_SPOKEN)
    for view, name in (("children", "Children"), ("safety", "Safety")):
        parent_page.evaluate("(view) => { location.hash = '#/' + view; }", view)
        _wait_until_said(parent_page, f"{name} page")
        assert parent_page.title() == f"{name} · snflwr.ai Parent Dashboard"

    admin_page.evaluate(_SPOKEN)
    for view, name in (("audit", "System Log"), ("overview", "Dashboard")):
        admin_page.click(f'[data-v="{view}"]')
        _wait_until_said(admin_page, f"{name} page")
        assert admin_page.title() == f"{name} · snflwr.ai Admin Dashboard"


def test_no_two_buttons_on_a_page_have_the_same_name(parent_page):
    page = parent_page
    alerts = [
        {
            "alert_id": i,
            "profile_id": child["profile_id"],
            "severity": "major",
            "alert_type": "bullying",
            "message": "x",
            "timestamp": "2026-12-24T15:00:00Z",
        }
        for i, child in enumerate(_CHILDREN)
    ]
    _answer(page, "**/api/safety/alerts/**", {"alerts": alerts})
    for view, ready in (
        ("overview", ".profile-quick-links"),
        ("children", ".profile-actions"),
        ("safety", ".alert-card"),
    ):
        page.evaluate("(view) => { location.hash = '#/' + view; }", view)
        page.wait_for_selector(ready)
        names = page.eval_on_selector_all(
            "main button, main a.btn",
            "(all) => all.map((node) => node.getAttribute('aria-label') || node.textContent)",
        )
        assert len(names) > 3
        assert sorted(names) == sorted(set(names)), view


def test_the_chosen_range_and_what_it_found_are_said(parent_page):
    page = parent_page
    page.evaluate("location.hash = '#/safety?profileId=child-a&profileName=Ann'")
    ranges = page.get_by_role("group", name="Time range")
    expect(ranges.get_by_role("button", pressed=True)).to_have_text("30 days")
    page.evaluate(_SPOKEN)
    ranges.get_by_role("button", name="7 days").press("Enter")
    expect(ranges.get_by_role("button", pressed=True)).to_have_text("7 days")
    _wait_until_said(page, "0 incidents in the last 7 days")


def test_the_place_is_kept_when_what_was_pressed_goes_away(parent_page):
    page = parent_page
    page.evaluate(_SPOKEN)
    alerts = [
        {"alert_id": i, "severity": "major", "alert_type": "bullying", "message": "x"}
        for i in (1, 2)
    ]
    _answer(page, "**/api/safety/alerts/**", {"alerts": alerts})
    _answer(page, "**/api/safety/alerts/*/acknowledge", {"success": True})
    page.evaluate("location.hash = '#/safety'")
    page.locator('.alert-card button:has-text("Acknowledge")').first.press("Enter")
    expect(page.locator(".alert-card")).to_have_count(1)
    _wait_until_said(page, "Alert acknowledged")
    assert _focused(page) == "alerts-list"

    # A page that is drawn again with the same button gives it back.
    _answer(page, "**/api/profiles/child-a", {"success": True})
    page.evaluate("location.hash = '#/children'")
    page.get_by_role("button", name="Edit Ann").press("Enter")
    page.select_option("#edit-grade", "4th")
    page.locator("#edit-name").press("Enter")
    _wait_until_said(page, "Profile updated")
    expect(page.get_by_role("button", name="Edit Ann")).to_be_focused()


def test_a_wrong_field_is_named_and_reached(parent_page):
    page = parent_page
    page.evaluate("location.hash = '#/children'")
    page.click("#add-child-btn")
    page.fill("#new-name", "Cleo")
    page.fill("#new-age", "3")
    page.keyboard.press("Enter")
    age = page.locator("#new-age")
    expect(age).to_be_focused()
    expect(age).to_have_attribute("aria-invalid", "true")
    described = age.get_attribute("aria-describedby").split()
    said = " ".join(page.locator(f"#{note}").inner_text() for note in described)
    assert "Age must be between 5 and 18" in said
    assert "goes up by itself" in said

    age.fill("9")
    assert age.get_attribute("aria-invalid") is None

    # The Tab key stays in the dialog, both ways round.
    for key in ("Tab", "Shift+Tab"):
        for _ in range(9):
            page.keyboard.press(key)
            assert page.evaluate("!!document.activeElement.closest('.modal')")
    page.keyboard.press("Escape")
    expect(page.locator("#add-child-btn")).to_be_focused()


def test_a_question_closed_with_the_keyboard_is_answered_with_no(admin_page):
    page = admin_page
    child = {"profile_id": "child-a", "name": "Ann", "age": 9, "is_active": True}
    _answer(page, "**/api/admin/profiles/all*", {"profiles": [child], "total": 1})
    deleted = []
    page.route(
        "**/api/admin/profiles/child-a",
        lambda route: (deleted.append(1), route.fulfill(json={"success": True})),
    )
    page.click('[data-v="students"]')
    delete = page.get_by_role("button", name="Delete Ann")
    delete.press("Enter")
    expect(page.get_by_role("alertdialog")).to_contain_text("Permanently delete Ann")
    page.keyboard.press("Escape")
    expect(page.get_by_role("alertdialog")).to_have_count(0)
    expect(delete).to_be_focused()
    assert deleted == []


def test_filtering_a_list_says_how_many_are_left(admin_page):
    page = admin_page
    students = [
        {"profile_id": f"child-{n}", "name": n, "age": 9, "is_active": True}
        for n in ("Ann", "Anna", "Ben")
    ]
    _answer(page, "**/api/admin/profiles/all*", {"profiles": students, "total": 3})
    page.click('[data-v="students"]')
    page.wait_for_selector(".row-check-prof")
    page.evaluate(_SPOKEN)
    page.get_by_role("searchbox").press_sequentially("an")
    _wait_until_said(page, "2 students")


def test_an_emailed_page_starts_at_its_heading(live_stack, browser_instance):
    """A form that took the focus at once would skip what the parent agrees to."""
    ctx = browser_instance.new_context()
    page = ctx.new_page()
    base = live_stack["url"]
    page.goto(f"{base}/api/parental-consent/voice/verify?token=x&profile_id=y")
    heading = page.get_by_role("heading", level=1)
    expect(heading).to_have_text("Speaking to the Tutor")
    expect(heading).to_be_focused()
    page.get_by_role("button", name="Allow Speaking").click()
    name = page.locator("#consent-signature")
    expect(name).to_be_focused()
    expect(name).to_have_attribute("aria-invalid", "true")
    ctx.close()


def test_a_child_can_be_added_as_soon_as_the_button_works(parent_page):
    """A press while the page still loads must not be lost without a word."""
    page = parent_page
    slow = {"profiles": _CHILDREN}

    def answer_late(route):
        page.wait_for_timeout(400)
        route.fulfill(json=slow)

    page.route("**/api/profiles/parent/*?include_inactive=true", answer_late)
    page.evaluate("location.hash = '#/children'")
    page.click("#add-child-btn")
    expect(page.locator("#new-name")).to_be_focused()
