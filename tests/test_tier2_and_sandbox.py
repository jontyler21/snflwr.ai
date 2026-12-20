"""Tests for Pyodide browser-WASM code sandbox lock and Tier 2 supplemental apps:
1. Both home & enterprise Compose files pin Open WebUI code execution to client-side
   Pyodide (zero server-side execution; server Jupyter locked off).
2. Tier 2 Compose overlay (Uptime Kuma v2 + opt-in allowlisted SearXNG) enforces
   strict network isolation from Ollama and default-OFF live search.
3. SearXNG K-12 allowlist regex in docker/searxng/settings.yml allows curated
   educational domains and drops all non-allowlisted domains.
4. Study Vault spaced-repetition flashcard extraction and real Anki (.apkg & .tsv)
   export (excluding non-compliant S9051B notes) + /api/vault/flashcards endpoints.
"""

from __future__ import annotations

import io
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import vault as vault_routes
from core.study_vault import (
    StudyVault,
    collect_profile_flashcards,
    export_flashcards_apkg,
    export_flashcards_tsv,
)

ROOT = Path(__file__).resolve().parents[1]
HOME_COMPOSE = ROOT / "docker" / "compose" / "docker-compose.home.yml"
ENT_COMPOSE = ROOT / "docker" / "compose" / "docker-compose.yml"
TIER2_COMPOSE = ROOT / "docker" / "compose" / "docker-compose.tier2.yml"
SEARXNG_SETTINGS = ROOT / "docker" / "searxng" / "settings.yml"


# --------------------------------------------------------------------------- #
# 1. Pyodide client-side WebAssembly code sandbox guarantee
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("compose_path", [HOME_COMPOSE, ENT_COMPOSE])
def test_open_webui_code_execution_pinned_to_pyodide_sandbox(compose_path: Path) -> None:
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    env = set(data["services"]["open-webui"]["environment"])
    assert "USER_PERMISSIONS_FEATURES_CODE_INTERPRETER=true" in env
    assert "ENABLE_CODE_EXECUTION=true" in env
    assert "CODE_EXECUTION_ENGINE=pyodide" in env
    assert "ENABLE_CODE_INTERPRETER=true" in env
    assert "CODE_INTERPRETER_ENGINE=pyodide" in env
    # Server-side Jupyter must be locked empty
    assert "CODE_EXECUTION_JUPYTER_URL=" in env
    assert "CODE_INTERPRETER_JUPYTER_URL=" in env


# --------------------------------------------------------------------------- #
# 2. Tier 2 Compose isolation & SearXNG K-12 allowlist regex verification
# --------------------------------------------------------------------------- #


def test_tier2_compose_isolation_and_defaults() -> None:
    data = yaml.safe_load(TIER2_COMPOSE.read_text(encoding="utf-8"))
    services = data["services"]

    for svc in ("snflwr-uptime", "snflwr-search"):
        assert svc in services
        nets = services[svc].get("networks", [])
        assert "snflwr-frontend-net" in nets
        assert "snflwr-backend-net" not in nets

    assert "louislam/uptime-kuma:${UPTIME_KUMA_IMAGE_TAG:-2}" == services["snflwr-uptime"]["image"]
    assert "search" in services["snflwr-search"].get("profiles", [])

    owui_env = services["open-webui"]["environment"]
    assert "ENABLE_RAG_WEB_SEARCH=${SEARCH_ENABLED:-false}" in owui_env
    assert "RAG_WEB_SEARCH_ENGINE=searxng" in owui_env


def test_searxng_k12_strict_safesearch_and_domain_allowlist() -> None:
    cfg = yaml.safe_load(SEARXNG_SETTINGS.read_text(encoding="utf-8"))
    assert cfg["search"]["safe_search"] == 2
    assert cfg["plugins"]["searx.plugins.hostnames.SXNGPlugin"]["active"] is True

    remove_patterns = [re.compile(p, re.IGNORECASE) for p in cfg["hostnames"]["remove"]]

    def is_removed(host: str) -> bool:
        return any(rx.search(host) for rx in remove_patterns)

    # Curated K-12 educational domains MUST pass
    for allowed_host in (
        "simple.wikipedia.org",
        "en.wikipedia.org",
        "www.khanacademy.org",
        "phet.colorado.edu",
        "mit.edu",
        "www.nasa.gov",
        "www.britannica.com",
        "docs.python.org",
        "developer.mozilla.org",
        "openstax.org",
        "www.loc.gov",
        "www.si.edu",
    ):
        assert not is_removed(allowed_host), f"Expected K-12 host allowed: {allowed_host}"

    # Open-web / social / arbitrary / spoofed domains MUST be removed
    for blocked_host in (
        "www.reddit.com",
        "www.tiktok.com",
        "facebook.com",
        "youtube.com",
        "example.com",
        "evil-edu.com",
        "wikipedia.org.evil.net",
        "random-unvetted-site.xyz",
    ):
        assert is_removed(blocked_host), f"Expected non-allowlisted host removed: {blocked_host}"


# --------------------------------------------------------------------------- #
# 3. Spaced-repetition flashcards & Anki (.apkg / .tsv) export
# --------------------------------------------------------------------------- #


def test_flashcard_extraction_and_real_anki_apkg_export(tmp_path: Path) -> None:
    vault = StudyVault(root_dir=tmp_path / "vault")

    # 1. Q/A format
    vault.save_note(
        "student_1",
        title="Algebra Quiz",
        subject="math",
        tags=["algebra"],
        content="Q: What is the slope-intercept form?\nA: y = mx + b\nQ: What does m represent?\nA: The slope of the line.",
    )
    # 2. Term :: Definition format
    vault.save_note(
        "student_1",
        title="Biology Vocab",
        subject="science",
        tags=["cells"],
        content="Mitosis :: Cell division producing two identical daughter cells.\nOsmosis :: Diffusion of water across a semipermeable membrane.",
    )
    # 3. Direct non-compliant SilverBullet file (MUST be excluded from flashcards!)
    (vault.root_dir / "student_1" / "diary.md").write_text(
        "Q: How do I feel?\nA: I feel depressed and my therapist changed my meds.\n",
        encoding="utf-8",
    )

    cards = collect_profile_flashcards("student_1", vault=vault)
    assert len(cards) == 4
    assert all("depressed" not in c.back.lower() for c in cards)

    # Verify TSV format
    tsv = export_flashcards_tsv(cards)
    assert tsv.startswith("#separator:tab\n#html:false\n#tags column:3\n")
    assert "Mitosis\tCell division producing two identical daughter cells." in tsv

    # Verify real .apkg ZIP + SQLite collection.anki2 schema & rows
    apkg_bytes = export_flashcards_apkg(cards, deck_name="Test K-12 Deck")
    with zipfile.ZipFile(io.BytesIO(apkg_bytes), "r") as zf:
        names = set(zf.namelist())
        assert names == {"collection.anki2", "media"}
        assert zf.read("media") == b"{}"
        db_bytes = zf.read("collection.anki2")

    with tempfile.NamedTemporaryFile(suffix=".anki2") as tmp_db:
        tmp_db.write(db_bytes)
        tmp_db.flush()
        conn = sqlite3.connect(tmp_db.name)
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        card_count = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        conn.close()
    assert note_count == 4
    assert card_count == 4


def test_vault_flashcard_api_endpoints(tmp_path: Path) -> None:
    vault = StudyVault(root_dir=tmp_path / "vault")
    vault.save_note(
        "student_api",
        title="Fractions",
        subject="math",
        content="Numerator :: The top number of a fraction showing parts counted.",
    )

    app = FastAPI()
    app.include_router(vault_routes.router, prefix="/api/vault")
    fake_session = SimpleNamespace(user_id="p1", email="p@example.com", role="parent")
    from api.middleware.auth import VerifyProfileAccess, get_current_session

    app.dependency_overrides[get_current_session] = lambda: fake_session
    app.dependency_overrides[VerifyProfileAccess] = lambda: fake_session
    client = TestClient(app)

    with patch.object(vault_routes, "study_vault", vault):
        preview = client.get("/api/vault/student_api/flashcards")
        assert preview.status_code == 200
        assert preview.json()["count"] == 1

        apkg = client.get("/api/vault/student_api/flashcards/export", params={"format": "apkg"})
        assert apkg.status_code == 200
        assert apkg.headers["content-disposition"].endswith('.apkg"')
        assert zipfile.is_zipfile(io.BytesIO(apkg.content))

        tsv = client.get("/api/vault/student_api/flashcards/export", params={"format": "anki_tsv"})
        assert tsv.status_code == 200
        assert "#separator:tab" in tsv.text
