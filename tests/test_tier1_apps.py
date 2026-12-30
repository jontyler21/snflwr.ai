"""Tests for the Tier 1 Supplemental Apps Suite:
- docker-compose.tier1.yml structure, images, loopback binding, and network isolation
  (none of Caddy, Speaches, the whiteboard, or Kiwix may join snflwr-backend-net / Ollama)
- docker/caddy/Caddyfile reverse-proxy routes and TLS/HSTS headers
- scripts/download_offline_library.py pack catalog, bundle expansion, and host safety
- /api/apps/status REST endpoint (including Proxy URL rewriting and .zim detection)
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import apps as apps_routes
from api.routes import vault as vault_routes
from core.study_vault import StudyVault
from scripts import download_offline_library as dl_lib

ROOT = Path(__file__).resolve().parents[1]
TIER1_COMPOSE = ROOT / "docker" / "compose" / "docker-compose.tier1.yml"
CADDYFILE = ROOT / "docker" / "caddy" / "Caddyfile"


def test_tier1_compose_services_and_network_isolation() -> None:
    data = yaml.safe_load(TIER1_COMPOSE.read_text(encoding="utf-8"))
    services = data["services"]

    for svc in (
        "snflwr-proxy",
        "snflwr-voice",
        "snflwr-voice-model",
        "snflwr-whiteboard",
        "snflwr-library",
    ):
        assert svc in services, f"missing {svc}"
        nets = services[svc].get("networks", [])
        assert "snflwr-frontend-net" in nets
        assert (
            "snflwr-backend-net" not in nets
        ), f"{svc} must NEVER join snflwr-backend-net (Ollama isolation)"

    # Open WebUI wired to local offline Speaches voice server
    owui_env = services["open-webui"]["environment"]
    # It only reads aloud. Speech becomes text in the chat page (voice_input.py).
    assert not [line for line in owui_env if line.startswith("AUDIO_STT")]
    assert "AUDIO_TTS_OPENAI_API_BASE_URL=http://snflwr-voice:8000/v1" in owui_env

    # Speaches runs CPU-only so it never steals tutor/guardian VRAM
    voice_env = services["snflwr-voice"]["environment"]
    assert "WHISPER__INFERENCE_DEVICE=cpu" in voice_env

    # Kiwix uses the opt-in 'library' profile so empty ./data/library never crash-loops
    assert "library" in services["snflwr-library"].get("profiles", [])
    # Nobody but this computer reaches a page that asks for no password.
    ports = [p for name in services for p in services[name].get("ports", [])]
    everywhere = [p for p in ports if not p.startswith("127.0.0.1:")]
    assert everywhere == [
        "${PROXY_HTTP_PORT:-8080}:80",
        "${PROXY_HTTPS_PORT:-8443}:443",
    ]


def test_the_simulations_are_all_that_the_library_shows() -> None:
    """Older versions downloaded Wikipedia, which has pages that no safety check reads."""
    services = yaml.safe_load(TIER1_COMPOSE.read_text(encoding="utf-8"))["services"]
    library = services["snflwr-library"]
    pattern = library["command"][-1]
    assert "--blockexternal" in library["command"]
    assert fnmatchcase("phet_en_all_2026-11.zim", pattern)
    for older in ("wikipedia_en_simple_all_mini_2026-10.zim", "wiktionary_en.zim"):
        assert not fnmatchcase(older, pattern)
    assert [p.prefix for p in dl_lib.CATALOG.values()] == ["phet_en_all_"]


def test_the_simulations_can_call_nobody() -> None:
    """Each asks phet.colorado.edu for a newer version when it opens. Kiwix can't
    forbid it, so it has no port of its own and the gateway does."""
    services = yaml.safe_load(TIER1_COMPOSE.read_text(encoding="utf-8"))["services"]
    assert "ports" not in services["snflwr-library"]
    text = CADDYFILE.read_text(encoding="utf-8")
    snippet = re.search(r"\n\(simulations\) \{\n(.*?)\n\}", text, re.DOTALL)
    assert snippet and "reverse_proxy snflwr-library:8080" in snippet[1]
    policy = re.search(r'Content-Security-Policy "([^"]+)"', snippet[1])
    assert policy and policy[1].startswith("default-src 'self' ")
    assert "http" not in policy[1] and "*" not in policy[1]
    assert text.count("snflwr-library") == 1
    assert text.count("\timport simulations") == 2


def test_caddyfile_routes_all_tier1_surfaces() -> None:
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "Strict-Transport-Security" in text
    assert "reverse_proxy snflwr-api:39150" in text
    assert "reverse_proxy snflwr-vault:3000" in text
    assert "reverse_proxy snflwr-whiteboard:8080" in text
    assert "reverse_proxy snflwr-library:8080" in text
    assert "reverse_proxy open-webui:8080" in text


def _caddy_backend(path: str) -> str:
    """Which backend the Caddyfile sends ``path`` to: snflwr-api or Open WebUI."""
    text = CADDYFILE.read_text(encoding="utf-8")
    block = re.search(r"@snflwr_pages \{\s*path ([^\n]+)", text)
    regexes = re.findall(r"@snflwr_\w+ path_regexp (\S+)", text)
    assert block and len(regexes) == 2
    if any(fnmatchcase(path, pattern) for pattern in block[1].split()):
        return "snflwr-api"
    if any(re.search(pattern, path) for pattern in regexes):
        return "snflwr-api"
    return "open-webui"


def test_caddyfile_sends_every_snflwr_api_route_to_snflwr_api() -> None:
    from api.server import app

    # Defined by both services; behind the shared address they are Open WebUI's.
    shared = {"/api/version", "/api/embeddings"}
    # "/" shows chat here, and Prometheus scrapes /metrics inside the network.
    not_exposed = {"/", "/metrics"}

    paths = {re.sub(r"\{[^}]+\}", "x", p) for p in app.openapi()["paths"]}
    paths |= {
        "/api/ws/monitor",
        "/dashboard",
        "/dashboard/static/app.js",
        "/admin",
        "/admin/static/admin.js",
        "/static/fonts/Roboto-Variable.ttf",
    }
    assert len(paths) > 50
    missed = {
        p for p in paths - shared - not_exposed if _caddy_backend(p) != "snflwr-api"
    }
    assert missed == set()


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/auth",
        "/c/123",
        "/api/config",
        "/api/version",
        "/api/models",
        "/api/v1/auths/signin",
        "/api/v1/chats/",
        "/api/chat/completions",
        "/api/chat/completed",
        "/api/v1/chats/1/runs/cancel",
        "/ws/socket.io/",
        "/static/favicon.png",
    ],
)
def test_caddyfile_leaves_open_webui_its_own_routes(path: str) -> None:
    """With /api/* sent to snflwr-api, /api/config was a 404 and chat never loaded."""
    assert _caddy_backend(path) == "open-webui"


def test_caddyfile_never_pins_https_on_a_home_name() -> None:
    """HSTS ignores the port, so on localhost it also breaks http://localhost:3000."""
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "@home_name host localhost *.local" in text
    assert "@public_name not host localhost *.local" in text
    assert 'header @home_name Strict-Transport-Security "max-age=0"' in text
    assert re.findall(r"Strict-Transport-Security \"max-age=31536000", text) == [
        'Strict-Transport-Security "max-age=31536000'
    ]
    assert "header @public_name Strict-Transport-Security" in text


def test_offline_library_catalog_and_download_host_safety(tmp_path: Path) -> None:
    starter = dl_lib.expand_pack_selection("starter")
    keys = [p.key for p in starter]
    assert keys == ["phet_science"]

    with pytest.raises(ValueError):
        dl_lib.expand_pack_selection("nonexistent_pack")

    # Must refuse untrusted hosts or non-.zim filenames
    with pytest.raises(ValueError):
        dl_lib.download_file("https://evil.example.com/foo.zim", tmp_path)
    with pytest.raises(ValueError):
        dl_lib.download_file("https://download.kiwix.org/zim/not_a_zim.exe", tmp_path)

    # Detects installed .zim files
    fake_zim = tmp_path / "phet_en_all_2026-01.zim"
    fake_zim.write_bytes(b"0" * (2 * 1024 * 1024))
    installed = dl_lib.list_installed_zims(tmp_path)
    assert len(installed) == 1
    assert installed[0]["filename"] == "phet_en_all_2026-01.zim"
    assert installed[0]["size_mb"] == 2.0


def test_apps_status_endpoint_reports_all_apps_and_proxy_urls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    (lib_dir / "phet_en_all_2026-11.zim").write_bytes(b"x" * 1024)
    (lib_dir / "wikipedia_en_simple_all_mini_2026-10.zim").write_bytes(b"x" * 1024)

    vault = StudyVault(root_dir=tmp_path / "vault")
    vault.save_note("c1", title="Fractions", content="1/2 + 1/4 = 3/4.")

    app = FastAPI()
    app.include_router(apps_routes.router, prefix="/api/apps")
    fake_session = SimpleNamespace(user_id="p1", email="p@example.com", role="parent")
    from api.middleware.auth import get_current_session

    app.dependency_overrides[get_current_session] = lambda: fake_session
    client = TestClient(app)

    monkeypatch.setenv("PROXY_ENABLED", "true")
    monkeypatch.setenv("PROXY_URL", "https://snflwr.local:8443")
    monkeypatch.setenv("VOICE_ENABLED", "true")
    monkeypatch.setenv("WHITEBOARD_ENABLED", "true")
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(lib_dir))

    with patch.object(vault_routes, "study_vault", vault), patch.object(
        vault_routes, "auth_manager"
    ) as auth:
        auth.db.execute_query.return_value = []
        resp = client.get("/api/apps/status")

    assert resp.status_code == 200
    payload = resp.json()
    by_id = {a["id"]: a for a in payload["apps"]}
    assert set(by_id.keys()) == {
        "vault",
        "code_sandbox",
        "proxy",
        "voice",
        "whiteboard",
        "library",
        "uptime",
    }
    assert by_id["vault"]["url"] == "https://snflwr.local:8443/vault"
    assert by_id["whiteboard"]["url"] == "https://snflwr.local:8443/whiteboard"
    assert by_id["library"]["url"] == "https://snflwr.local:8443/library"
    assert by_id["library"]["enabled"] is True
    assert by_id["library"]["details"]["installed_archives"] == 1
    assert by_id["voice"]["enabled"] is True

    # Without the gateway. A settings file from before 1.7.0 leaves out the path.
    monkeypatch.setenv("PROXY_ENABLED", "false")
    for address in ("http://localhost:3002", "http://localhost:3002/library/"):
        monkeypatch.setenv("LIBRARY_URL", address)
        with patch.object(vault_routes, "study_vault", vault), patch.object(
            vault_routes, "auth_manager"
        ) as auth:
            auth.db.execute_query.return_value = []
            apps_now = client.get("/api/apps/status").json()["apps"]
        urls = {a["id"]: a["url"] for a in apps_now}
        assert urls["library"] == "http://localhost:3002/library"
    assert "never a child's voice" in by_id["voice"]["compliance"]


def test_nobody_on_the_network_can_make_the_first_account() -> None:
    """Whoever makes it runs the install."""
    text = CADDYFILE.read_text(encoding="utf-8")
    blocked = re.search(r"@first_account path ([^\n]+)", text)
    assert blocked and set(blocked[1].split()) == {
        "/api/system/setup",
        "/api/v1/auths/signup",
    }
    assert re.search(r"handle @first_account \{\s*respond \"[^\"]+\" 403\s*\}", text)


def test_the_api_signs_in_to_the_chat_page_only_from_inside() -> None:
    """core/chat_page_access.py. Neither half of it is open to the network."""
    closed = r"handle /api/v1/auths/oauth/\* \{\s*respond \"Not found\" 404\s*\}"
    for name in ("Caddyfile", "Caddyfile.home"):
        assert re.search(closed, (CADDYFILE.parent / name).read_text(encoding="utf-8"))
    assert _caddy_backend("/api/chat-page/userinfo") == "open-webui"
