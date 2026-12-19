"""
Parent/Admin Dashboard Routes
Serves the self-contained dashboard SPA for managing child profiles,
viewing safety alerts, and monitoring analytics.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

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


@router.get("/dashboard", response_class=HTMLResponse)
async def serve_dashboard():
    """Serve the parent/admin dashboard SPA"""
    html_path = DASHBOARD_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text())


@router.get("/dashboard/", response_class=HTMLResponse)
async def serve_dashboard_trailing():
    """Handle trailing slash"""
    html_path = DASHBOARD_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text())


@router.get("/verify-email", response_class=HTMLResponse)
async def serve_verify_email_page():
    """Serve the email-verification landing page linked from account emails."""
    return render_action_page("verify-email", "Verify Email")


@router.get("/reset-password", response_class=HTMLResponse)
async def serve_reset_password_page():
    """Serve the password-reset form linked from forgot-password emails."""
    return render_action_page("reset-password", "Reset Password")


@router.get("/preferences/email")
async def redirect_email_preferences():
    """Redirect email preferences links from emails to the dashboard settings view."""
    return RedirectResponse(url="/dashboard#/settings", status_code=302)
