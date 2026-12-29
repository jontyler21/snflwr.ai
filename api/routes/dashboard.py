"""
Parent/Admin Dashboard Routes
Serves the self-contained dashboard SPA for managing child profiles,
viewing safety alerts, and monitoring analytics.
"""

import asyncio
import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

from config import system_config
from safety import crisis_referral_counter
from utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()

DASHBOARD_DIR = Path(__file__).parent.parent / "static" / "dashboard"


def render_action_page(page_key: str, title: str) -> HTMLResponse:
    """Render a strict-CSP HTML shell for emailed action links."""
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title} — snflwr.ai</title>
  <link rel="icon" type="image/png" href="/dashboard/static/icon.png">
  <link rel="stylesheet" href="/dashboard/static/tokens.css">
  <link rel="stylesheet" href="/dashboard/static/dashboard.css">
</head>
<body data-page="{page_key}">
  <main id="action-root"></main>
  <script type="module" src="/dashboard/static/action-pages.js"></script>
</body>
</html>
"""
    return HTMLResponse(content=html_doc)


def _referral_sentence(year: int) -> str:
    """Last year's number of crisis referrals, where printing it is safe."""
    if not system_config.is_school():
        # A held-back report must not show itself here as a number that went up.
        return (
            "The total is not shown on a home install, because in a family it could "
            "reveal what a child wrote."
        )
    from storage.database import db_manager

    try:
        total = sum(crisis_referral_counter.year_counts(db_manager, year).values())
    except Exception as exc:
        logger.error("Crisis-referral total could not be read: %s", exc)
        return f"This school's total for {year} can't be read right now."
    amount = "fewer than 10" if total < 10 else f"{total:,}"
    return f"At this school, replies sent a student to 988 {amount} times in {year}."


def render_crisis_protocol() -> HTMLResponse:
    """The published crisis protocol, the same text as on the website."""
    protocol: Dict[str, Any] = json.loads(
        (DASHBOARD_DIR / "crisis-protocol.json").read_text(encoding="utf-8")
    )
    parts = [f"<p>{escape(protocol['intro'])}</p>"]
    for section in protocol["sections"]:
        parts.append(f"<h2>{escape(section['heading'])}</h2>")
        parts += [f"<p>{escape(text)}</p>" for text in section.get("paragraphs", [])]
        if section.get("items"):
            items = "".join(f"<li>{escape(text)}</li>" for text in section["items"])
            parts.append(f"<ul>{items}</ul>")
    last_year = datetime.now(timezone.utc).year - 1
    parts.append(f"<p>{escape(_referral_sentence(last_year))}</p>")
    title = escape(protocol["title"])
    return HTMLResponse(content=f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title} — snflwr.ai</title>
  <link rel="icon" type="image/png" href="/dashboard/static/icon.png">
  <link rel="stylesheet" href="/dashboard/static/tokens.css">
  <link rel="stylesheet" href="/dashboard/static/dashboard.css">
</head>
<body>
  <main class="public-document">
    <h1>{title}</h1>
    {"".join(parts)}
    <p><small>Last changed {escape(protocol["updated"])}.</small></p>
  </main>
</body>
</html>
""")


@router.get("/dashboard/crisis-protocol", response_class=HTMLResponse)
async def serve_crisis_protocol():
    """Public: a child, a parent or a school can read it without signing in."""
    return await asyncio.to_thread(render_crisis_protocol)


@router.get("/dashboard", response_class=HTMLResponse)
async def serve_dashboard():
    """Serve the parent/admin dashboard SPA"""
    html_path = DASHBOARD_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@router.get("/dashboard/", response_class=HTMLResponse)
async def serve_dashboard_trailing():
    """Handle trailing slash"""
    html_path = DASHBOARD_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@router.get("/verify-email", response_class=HTMLResponse)
async def serve_verify_email_page():
    """Serve the email-verification landing page linked from account emails."""
    return render_action_page("verify-email", "Verify Email")


@router.get("/reset-password", response_class=HTMLResponse)
async def serve_reset_password_page():
    """Serve the password-reset form linked from forgot-password emails."""
    return render_action_page("reset-password", "Reset Password")


@router.get("/dashboard/safety")
async def redirect_safety():
    """Digests sent before 1.6.0 link here."""
    return RedirectResponse(url="/dashboard#/safety", status_code=302)


@router.get("/preferences/email")
async def redirect_email_preferences():
    """Redirect email preferences links from emails to the dashboard settings view."""
    return RedirectResponse(url="/dashboard#/settings", status_code=302)
