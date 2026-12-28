"""The home HTTPS gateway: its certificate authority, compose wiring and routes."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from scripts import home_gateway_ca as ca

ROOT = Path(__file__).resolve().parents[1]
CADDYFILE = (ROOT / "docker/caddy/Caddyfile.home").read_text()
SERVICES = yaml.safe_load(
    (ROOT / "docker/compose/docker-compose.home.yml").read_text()
)["services"]
DEPLOY = (ROOT / "deploy.sh").read_text()


def _env(service):
    return dict(item.split("=", 1) for item in SERVICES[service]["environment"])


# --- certificate authority ---------------------------------------------------


def test_ca_is_limited_to_home_addresses(tmp_path):
    cert, reason = ca.ensure_ca(tmp_path, "192.168.1.50")
    assert reason
    constraints = cert.extensions.get_extension_for_class(x509.NameConstraints)
    assert constraints.critical
    assert ca.covers(cert, "192.168.1.50") and ca.covers(cert, "den.local")
    for outside in ("google.com", "notlocal", "8.8.8.8", "local.evil.com"):
        assert not ca.covers(cert, outside), outside


def test_ca_key_is_private_and_never_in_the_served_folder(tmp_path):
    ca.ensure_ca(tmp_path, "localhost")
    key = tmp_path / "snflwr-ca/private/root.key"
    assert key.stat().st_mode & 0o777 == 0o600
    served = {p.name for p in (tmp_path / "snflwr-ca/public").iterdir()}
    assert served == {"snflwr-home.crt", "fingerprint.txt"}


def test_ca_survives_restarts_and_address_changes(tmp_path):
    first, _ = ca.ensure_ca(tmp_path, "192.168.1.50")
    again, reason = ca.ensure_ca(tmp_path, "10.0.0.7")
    assert reason is None and again == first


@pytest.mark.parametrize("host", ["203.0.113.9", "tutor.example.org"])
def test_ca_covers_an_address_outside_the_home_ranges_when_asked(tmp_path, host):
    ca.ensure_ca(tmp_path, "192.168.1.50")
    stale = tmp_path / "caddy/pki/authorities/local/intermediate.crt"
    stale.parent.mkdir(parents=True)
    stale.write_text("signed by the old root")
    cert, reason = ca.ensure_ca(tmp_path, host)
    assert host in reason and ca.covers(cert, host)
    assert not stale.exists()


@pytest.mark.parametrize("name", ["public/snflwr-home.crt", "private/root.key"])
def test_damaged_ca_is_replaced(tmp_path, name):
    ca.ensure_ca(tmp_path, "localhost")
    (tmp_path / "snflwr-ca" / name).write_text("garbage")
    cert, reason = ca.ensure_ca(tmp_path, "localhost")
    assert "cannot be read" in reason
    key = serialization.load_pem_private_key(
        (tmp_path / "snflwr-ca/private/root.key").read_bytes(), None
    )
    assert key.public_key() == cert.public_key()


def test_expiring_ca_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "VALIDITY", timedelta(days=5))
    ca.ensure_ca(tmp_path, "localhost")
    monkeypatch.undo()
    cert, reason = ca.ensure_ca(tmp_path, "localhost")
    assert "expire" in reason
    assert cert.not_valid_after_utc > datetime.now(timezone.utc) + timedelta(days=3000)


# --- compose -----------------------------------------------------------------


def test_only_the_gateway_is_published_to_the_network():
    lan = {
        name
        for name, svc in SERVICES.items()
        for port in svc.get("ports", [])
        if not str(port).startswith("127.0.0.1:")
    }
    # open-webui is LAN-visible only when WEBUI_BIND says so (see below).
    assert lan == {"open-webui", "snflwr-gateway"}
    assert SERVICES["open-webui"]["ports"] == [
        "${WEBUI_BIND:+${WEBUI_BIND}:}${WEBUI_PORT:-3000}:8080"
    ]


def test_gateway_cannot_reach_ollama():
    assert SERVICES["snflwr-gateway"]["networks"] == ["snflwr-frontend-net"]
    assert SERVICES["snflwr-gateway-ca"]["network_mode"] == "none"


def test_backup_sidecar_gets_every_email_setting_the_api_gets():
    """It sends the parents' daily digest, and had no email settings at all."""
    api, sidecar = _env("snflwr-api"), _env("backup-cron")
    keys = {k for k in api if k.startswith("SMTP_")} | {"ADMIN_EMAIL", "BASE_URL"}
    assert len(keys) == 9
    keys.add("SNFLWR_TIMEZONE")  # the digest had its times in UTC
    assert {k: sidecar.get(k) for k in keys} == {k: api[k] for k in keys}


def test_api_and_backups_share_the_key_passphrase():
    """A backup carries the master key locked with it, so both must agree."""
    api, sidecar = _env("snflwr-api"), _env("backup-cron")
    expected = "${MASTER_KEY_PASSPHRASE:-}"
    assert api["MASTER_KEY_PASSPHRASE"] == expected
    assert sidecar["MASTER_KEY_PASSPHRASE"] == expected
    assert sidecar["KEY_BACKUP_ENABLED"] == "${KEY_BACKUP_ENABLED:-true}"


def test_dashboard_registration_is_closed_at_home():
    value = _env("snflwr-api")["PARENT_REGISTRATION_ENABLED"]
    assert value == "${PARENT_REGISTRATION_ENABLED:-false}"


def test_the_safety_service_is_the_only_model_provider():
    """Open WebUI enables an OpenAI connection by default; it would skip safety."""
    owui = _env("open-webui")
    assert owui["OLLAMA_BASE_URL"] == "http://snflwr-api:39150"
    assert owui["ENABLE_OPENAI_API"] == "false"
    assert owui["ENABLE_TETHER"] == "false"


# --- routes ------------------------------------------------------------------


def _dashboard_paths():
    return re.search(r"@dashboard path (.+)", CADDYFILE).group(1).split()


def _allowed(path):
    return any(
        path.startswith(p[:-1]) if p.endswith("*") else path == p
        for p in _dashboard_paths()
    )


def test_every_path_the_dashboards_call_is_allowed():
    static = ROOT / "api/static"
    called = {
        match
        for folder in ("dashboard", "admin")
        for path in (static / folder).rglob("*.js")
        if "tests" not in path.parts
        for match in re.findall(r"['\"`](/api/[a-z-]+/[^'\"`$?]*)", path.read_text())
    }
    assert len(called) > 20
    blocked = {p for p in called if not _allowed(p)}
    assert blocked == {"/api/system/setup"}, "first-run setup is local only"


@pytest.mark.parametrize(
    "path",
    [
        "/api/chat",
        "/api/chat/send",
        "/api/generate",
        "/api/tags",
        "/api/pull",
        "/api/internal/profile-for-user/x",
        "/api/metrics",
        "/api/inference/plan",
        "/api/thin-client/config",
        "/api/system/setup",
        "/docs",
        "/openapi.json",
    ],
)
def test_the_model_proxy_and_internals_are_not_exposed(path):
    assert not _allowed(path)


def test_no_hsts_because_it_would_break_localhost():
    directives = [
        line for line in CADDYFILE.splitlines() if not line.strip().startswith("#")
    ]
    assert "Strict-Transport-Security" not in "\n".join(directives)


# --- deploy.sh ---------------------------------------------------------------


def test_new_installs_start_closed():
    template = DEPLOY[DEPLOY.index('cat > "$ENV_FILE" <<EOF') :]
    template = template[: template.index("\nEOF\n")]
    assert "\nWEBUI_BIND=127.0.0.1\n" in template
    assert "\nENABLE_SIGNUP=false\n" in template


def test_network_is_let_in_last():
    """After the owner exists, the safety check and the provider lock-down."""
    steps = [
        "--scale snflwr-gateway=0",
        'home_setup.py" owner',
        "|| SMOKE_RC=$?",
        "|| SEED_RC=$?",
        "up -d snflwr-gateway",
    ]
    assert all(DEPLOY.count(step) == 1 for step in steps)
    gateway = DEPLOY.index(steps[-1])
    assert DEPLOY.index(steps[0]) < DEPLOY.index(steps[1]) < gateway
    assert max(DEPLOY.index(steps[2]), DEPLOY.index(steps[3])) < gateway


def test_ca_script_is_in_the_image():
    dockerfile = (ROOT / "docker/Dockerfile").read_text()
    assert "scripts/home_gateway_ca.py ./scripts/home_gateway_ca.py" in dockerfile


def test_api_knows_the_chat_addresses_it_shows_to_parents():
    api = _env("snflwr-api")
    assert api["OPEN_WEBUI_URL"] == (
        "${OPEN_WEBUI_URL:-http://localhost:${WEBUI_PORT:-3000}}"
    )
    assert api["WEBUI_PORT"] == "${WEBUI_PORT:-3000}"
