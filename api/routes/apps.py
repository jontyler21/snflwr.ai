"""Supplemental Learning Suite Apps Status API (/api/apps).

Reports the configuration, compliance guarantees and launch URLs of the bundled
Tier 1 self-hosted apps:
  - SilverBullet Study Vault (MIT)
  - Caddy Auto-HTTPS Gateway (Apache 2.0)
  - Speaches offline voice (MIT, CPU-only)
  - Whiteboard (Excalidraw, MIT)

[LOCKED] SECURED: Requires an authenticated parent or admin session.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from api.middleware.auth import get_current_session
from api.routes.vault import vault_status_for
from config import system_config
from core.authentication import AuthSession

router = APIRouter()


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.lower() in ("1", "true", "yes")


@router.get("/status")
def get_supplemental_apps_status(
    auth_session: AuthSession = Depends(get_current_session),
) -> Dict[str, Any]:
    """Return status, licenses, compliance badges, and URLs for Tier 1 apps."""
    vault_info = vault_status_for(auth_session)
    proxy_enabled = _bool_env("PROXY_ENABLED", system_config.PROXY_ENABLED)
    proxy_url = (os.getenv("PROXY_URL", system_config.PROXY_URL) or "").rstrip("/")

    voice_enabled = _bool_env("VOICE_ENABLED", system_config.VOICE_ENABLED)
    whiteboard_enabled = _bool_env(
        "WHITEBOARD_ENABLED", system_config.WHITEBOARD_ENABLED
    )
    uptime_enabled = _bool_env("UPTIME_ENABLED", system_config.UPTIME_ENABLED)

    # Prefer unified HTTPS gateway subpaths when Caddy is enabled unless an explicit URL overrides
    vault_url = (
        f"{proxy_url}/vault"
        if proxy_enabled and proxy_url
        else vault_info["silverbullet_url"]
    )
    whiteboard_url = (
        f"{proxy_url}/whiteboard"
        if proxy_enabled and proxy_url
        else os.getenv("WHITEBOARD_URL", system_config.WHITEBOARD_URL)
    )

    apps: List[Dict[str, Any]] = [
        {
            "id": "vault",
            "name": "SilverBullet Study Vault",
            "license": "MIT",
            "tier": "core",
            "enabled": vault_info["enabled"],
            "url": vault_url,
            "description": "Self-hosted Markdown vault synced with the tutor's academic-only working memory + built-in Anki (.apkg / .tsv) flashcard export.",
            "compliance": "NY S9051B & COPPA academic-only filter",
            "details": {
                "total_notes": vault_info["total_notes"],
                "profiles_with_notes": vault_info["profiles_with_notes"],
                "anki_export": True,
            },
        },
        {
            "id": "code_sandbox",
            "name": "Python in the chat",
            "license": "MPL-2.0",
            "tier": "core",
            "enabled": True,
            "url": None,  # Runs directly inside Open WebUI student browser tab
            "description": "Runs small Python programs for math, science and drawings inside the child's browser.",
            "compliance": "Zero server-side execution; server Jupyter locked OFF; no host access",
            "details": {"engine": "pyodide", "server_side_execution": False},
        },
        {
            "id": "proxy",
            "name": "Caddy Auto-HTTPS Gateway",
            "license": "Apache-2.0",
            "tier": "tier1",
            "enabled": proxy_enabled,
            "url": proxy_url if proxy_enabled else None,
            "description": "Unified HTTPS entry point for Student Chat, Parent Portal, Study Vault, and Whiteboard across home Wi-Fi devices.",
            "compliance": "HSTS + local TLS (enables SilverBullet PWA & microphone access)",
            "details": {},
        },
        {
            "id": "voice",
            "name": "Read aloud (Speaches)",
            "license": "MIT",
            "tier": "tier1",
            "enabled": voice_enabled,
            "url": None,  # Accessed automatically inside Open WebUI chat
            "description": "Reads the tutor's answers aloud. The sound is made on the computer that runs snflwr.ai.",
            "compliance": "It gets the tutor's answers, never a child's voice",
            "details": {
                "tts_model": os.getenv(
                    "VOICE_TTS_MODEL", system_config.VOICE_TTS_MODEL
                ),
            },
        },
        {
            "id": "whiteboard",
            "name": "Whiteboard (Excalidraw)",
            "license": "MIT",
            "tier": "tier1",
            "enabled": whiteboard_enabled,
            "url": whiteboard_url,
            "description": "A place to draw math and science by hand. Drawings stay in the browser.",
            "compliance": "The page can talk to nobody but this server",
            "details": {},
        },
        {
            "id": "uptime",
            "name": "Status page (Uptime Kuma)",
            "license": "MIT",
            "tier": "tier2",
            "enabled": uptime_enabled,
            "url": (
                os.getenv("UPTIME_URL", system_config.UPTIME_URL)
                if uptime_enabled
                else None
            ),
            "description": "Self-hosted status dashboard and push-heartbeat alerting for snflwr-api, Ollama, and backup-cron.",
            "compliance": "Loopback-only admin UI; isolated from Ollama backend network",
            "details": {},
        },
    ]

    return {
        "compose_overlays": [
            "docker/compose/docker-compose.tier1.yml",
            "docker/compose/docker-compose.tier2.yml",
        ],
        "compose_overlay": "docker/compose/docker-compose.tier1.yml",
        "apps": apps,
    }
