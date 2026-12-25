"""Supplemental Learning Suite Apps Status API (/api/apps).

Reports the configuration, compliance guarantees, launch URLs, and offline
library archive inventory for the bundled Tier 1 self-hosted apps:
  - SilverBullet Study Vault (MIT)
  - Caddy Auto-HTTPS Gateway (Apache 2.0)
  - Speaches Offline Voice STT/TTS (MIT, CPU-only, COPPA local-only audio)
  - Excalidraw Visual Whiteboard (MIT, static zero-telemetry)
  - Kiwix-Serve Offline K-12 Reference Library (GPLv3)

[LOCKED] SECURED: Requires an authenticated parent or admin session.
"""

from __future__ import annotations

import os
from pathlib import Path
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


def _library_dir() -> Path:
    configured = (
        os.getenv("LIBRARY_DATA_DIR", "").strip() or system_config.LIBRARY_DATA_DIR
    )
    if configured:
        return Path(configured)
    data_dir = os.getenv("SNFLWR_DATA_DIR", "").strip() or str(
        getattr(system_config, "DATA_DIR", "./data")
    )
    return Path(data_dir) / "library"


def _installed_zim_files(lib_dir: Path) -> List[Dict[str, Any]]:
    if not lib_dir.exists():
        return []
    files: List[Dict[str, Any]] = []
    for p in sorted(lib_dir.glob("*.zim")):
        if p.is_file():
            files.append(
                {
                    "filename": p.name,
                    "size_mb": round(p.stat().st_size / (1024 * 1024), 1),
                }
            )
    return files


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
    library_enabled = _bool_env("LIBRARY_ENABLED", system_config.LIBRARY_ENABLED)
    uptime_enabled = _bool_env("UPTIME_ENABLED", system_config.UPTIME_ENABLED)
    search_enabled = _bool_env("SEARCH_ENABLED", system_config.SEARCH_ENABLED)

    lib_dir = _library_dir()
    zims = _installed_zim_files(lib_dir)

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
    library_url = (
        f"{proxy_url}/library"
        if proxy_enabled and proxy_url
        else os.getenv("LIBRARY_URL", system_config.LIBRARY_URL)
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
            "name": "Pyodide Browser WASM Code Sandbox",
            "license": "MPL-2.0",
            "tier": "core",
            "enabled": True,
            "url": None,  # Runs directly inside Open WebUI student browser tab
            "description": "Client-side WebAssembly Python sandbox for math, science plots, and AP CS inside the student's browser.",
            "compliance": "Zero server-side execution; server Jupyter locked OFF; no host/LAN access",
            "details": {"engine": "pyodide", "server_side_execution": False},
        },
        {
            "id": "proxy",
            "name": "Caddy Auto-HTTPS Gateway",
            "license": "Apache-2.0",
            "tier": "tier1",
            "enabled": proxy_enabled,
            "url": proxy_url if proxy_enabled else None,
            "description": "Unified HTTPS entry point for Student Chat, Parent Portal, Study Vault, Whiteboard, and Library across home Wi-Fi devices.",
            "compliance": "HSTS + local TLS (enables SilverBullet PWA & microphone access)",
            "details": {},
        },
        {
            "id": "voice",
            "name": "Speaches Offline Voice (STT + TTS)",
            "license": "MIT",
            "tier": "tier1",
            "enabled": voice_enabled,
            "url": None,  # Accessed automatically inside Open WebUI chat
            "description": "CPU-only local Speech-to-Text (faster-whisper) and Read-Aloud TTS (Kokoro/Piper) for K-5 early readers and accessibility.",
            "compliance": "COPPA local-only audio (zero voiceprints leave LAN; 0 VRAM used)",
            "details": {
                "stt_model": os.getenv(
                    "VOICE_STT_MODEL", system_config.VOICE_STT_MODEL
                ),
                "tts_model": os.getenv(
                    "VOICE_TTS_MODEL", system_config.VOICE_TTS_MODEL
                ),
            },
        },
        {
            "id": "whiteboard",
            "name": "Excalidraw Visual Whiteboard",
            "license": "MIT",
            "tier": "tier1",
            "enabled": whiteboard_enabled,
            "url": whiteboard_url,
            "description": "Static hand-drawn math, geometry, and science diagram scratchpad with browser-local autosave.",
            "compliance": "Zero telemetry, zero backend, isolated from Ollama",
            "details": {},
        },
        {
            "id": "library",
            "name": "Kiwix Offline Reference Library",
            "license": "GPL-3.0",
            "tier": "tier1",
            "enabled": library_enabled or len(zims) > 0,
            "url": library_url,
            "description": "Curated ad-free offline K-12 archives (Simple English Wikipedia, PhET Science Sims, Project Gutenberg Classics).",
            "compliance": "100% offline curated .zim packs (zero open-web exposure)",
            "details": {
                "installed_archives": len(zims),
                "archives": zims,
                "download_command": "python3 scripts/download_offline_library.py --pack starter",
            },
        },
        {
            "id": "uptime",
            "name": "Uptime Kuma v2 Monitoring",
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
        {
            "id": "search",
            "name": "Allowlisted K-12 SearXNG",
            "license": "AGPL-3.0",
            "tier": "tier2",
            "enabled": search_enabled,
            "url": (
                os.getenv("SEARCH_URL", system_config.SEARCH_URL)
                if search_enabled
                else None
            ),
            "description": "Optional live reference search strictly restricted to SafeSearch=2 and vetted educational domains (.edu, Khan Academy, NASA, Britannica, Wikipedia, OpenStax).",
            "compliance": "Default OFF (--profile search); non-allowlisted domains dropped",
            "details": {"safe_search": 2, "allowlist_enforced": True},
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
