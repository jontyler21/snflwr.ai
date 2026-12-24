"""Unit tests for core.updater, scripts/update_packages.py, and admin updates API."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import core.updater as updater
from core.authentication import AuthSession


def _make_fake_repo(tmp_path: Path) -> Path:
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "__init__.py").write_text('__version__ = "1.2.0"\n')
    (tmp_path / "requirements.txt").write_text(
        "# Core\n"
        "fastapi==0.135.1              # web framework\n"
        "uvicorn[standard]==0.34.3     # asgi\n"
        "python-json-logger==2.0.7     # keep 2.x\n"
    )
    (tmp_path / "requirements.lock").write_text(
        "fastapi==0.135.1 \\\n"
        "    --hash=sha256:aaa\n"
        "uvicorn==0.34.3 \\\n"
        "    --hash=sha256:bbb\n"
        "python-json-logger==2.0.7 \\\n"
        "    --hash=sha256:ccc\n"
    )
    (tmp_path / "website").mkdir()
    (tmp_path / "website" / "package.json").write_text(
        json.dumps(
            {
                "name": "website",
                "dependencies": {"next": "^15.5.18", "react": "^19.0.0"},
            },
            indent=2,
        )
        + "\n"
    )
    return tmp_path


def _fake_http_get(url: str, _timeout: float = 8.0):
    from urllib.parse import urlparse

    if urlparse(url).hostname == "api.github.com":
        return 200, {
            "tag_name": "v1.3.0",
            "html_url": "https://github.com/jontyler21/snflwr.ai/releases/tag/v1.3.0",
            "published_at": "2026-12-19T00:00:00Z",
        }
    if "/pypi/fastapi/" in url:
        return 200, {
            "info": {"version": "0.168.3"},
            "releases": {"0.135.1": [{}], "0.168.3": [{}]},
        }
    if "/pypi/uvicorn/" in url:
        return 200, {
            "info": {"version": "0.58.0"},
            "releases": {"0.34.3": [{}], "0.58.0": [{}]},
        }
    if "/pypi/python-json-logger/" in url:
        return 200, {
            "info": {"version": "4.2.0"},
            "releases": {"2.0.7": [{}], "4.2.0": [{}]},
        }
    if "registry.npmjs.org/next" in url:
        return 200, {"versions": {"15.5.18": {}, "15.5.31": {}, "16.5.3": {}}}
    if "registry.npmjs.org/react" in url:
        return 200, {"versions": {"19.0.0": {}, "19.3.1": {}}}
    return 404, {}


def test_check_all_updates_respects_holds_and_release_detection(tmp_path: Path):
    repo = _make_fake_repo(tmp_path)
    report = updater.check_all_updates(
        repo, include_major=False, check_network=True, http_get=_fake_http_get
    )

    assert report.release.current_version == "1.2.0"
    assert report.release.latest_version == "1.3.0"
    assert report.release.update_available is True
    assert report.lock_sync.in_sync is True

    by_name = {p.name: p for p in report.packages}
    assert by_name["fastapi"].target == "0.168.3"
    assert by_name["fastapi"].has_safe_update is True
    # python-json-logger is explicitly held on 2.x
    assert by_name["python-json-logger"].target == "2.0.7"
    assert by_name["python-json-logger"].latest == "4.2.0"
    assert by_name["python-json-logger"].has_safe_update is False
    assert by_name["python-json-logger"].held_reason is not None
    # next updates to 15.5.31 while holding 16.5.3
    assert by_name["next"].target == "15.5.31"
    assert by_name["next"].latest == "16.5.3"


def test_major_holds_are_not_older_than_the_pinned_versions():
    """A hold below the current pin offers no updates at all, security fixes included."""
    stale = []
    for manifest in updater.PYTHON_MANIFESTS:
        for line in (updater.REPO_ROOT / manifest).read_text().splitlines():
            match = updater._PIN_LINE_RE.match(line)
            hold = match and updater.PYTHON_MAJOR_HOLDS.get(
                updater.canon_name(match["name"])
            )
            if hold and int(match["version"].split(".")[0]) > hold[0]:
                stale.append(f"{manifest}: {match['name']}=={match['version']}")

    package = json.loads(
        (updater.REPO_ROOT / "website" / "package.json").read_text(encoding="utf-8")
    )
    for section in ("dependencies", "devDependencies"):
        for name, spec in package[section].items():
            hold = updater.NPM_MAJOR_HOLDS.get(name)
            if hold and int(spec.lstrip("^~").split(".")[0]) > hold[0]:
                stale.append(f"website/package.json: {name}@{spec}")

    assert stale == []


def test_rewrite_requirements_preserves_extras_and_comments(tmp_path: Path):
    req = tmp_path / "requirements.txt"
    req.write_text(
        "uvicorn[standard]==0.34.3     # ASGI server\n"
        "pydantic[email]==2.12.5       # Data validation\n"
    )
    changes = updater.rewrite_requirements_file(
        req, {"uvicorn": "0.58.0", "pydantic": "2.14.4"}
    )
    assert len(changes) == 2
    text = req.read_text()
    assert "uvicorn[standard]==0.58.0     # ASGI server" in text
    assert "pydantic[email]==2.14.4       # Data validation" in text


def test_apply_updates_rolls_back_atomically_on_lock_compile_failure(tmp_path: Path):
    repo = _make_fake_repo(tmp_path)
    orig_req = (repo / "requirements.txt").read_text()
    orig_pkg = (repo / "website" / "package.json").read_text()

    with patch.object(
        updater,
        "recompile_requirements_lock",
        return_value=(False, "simulated resolver error"),
    ):
        result = updater.apply_updates(repo, http_get=_fake_http_get)

    assert result["success"] is False
    assert result["rolled_back"] is True
    assert (repo / "requirements.txt").read_text() == orig_req
    assert (repo / "website" / "package.json").read_text() == orig_pkg


def test_admin_updates_api_requires_admin_and_returns_report():
    from api.middleware.auth import require_admin
    from api.server import app

    client = TestClient(app)
    # Unauthenticated request rejected
    unauth = client.get("/api/admin/updates/status?offline=true")
    assert unauth.status_code in (401, 403)

    admin_session = AuthSession(
        user_id="admin-1",
        role="admin",
        session_token="tok",
        email="admin@snflwr.test",
    )
    app.dependency_overrides[require_admin] = lambda: admin_session
    try:
        with patch("api.routes.admin.audit_log"):
            resp = client.get("/api/admin/updates/status?offline=true&refresh=true")
        assert resp.status_code == 200
        body = resp.json()
        assert body["lock_sync"]["in_sync"] is True
        assert "apply" in body["commands"]
        assert "release" in body
    finally:
        app.dependency_overrides.pop(require_admin, None)


def test_a_pin_for_other_systems_can_be_updated_but_is_not_missing_from_the_lock(
    tmp_path: Path,
):
    """The lock is made for the Docker image, so it leaves out the Windows driver."""
    (tmp_path / "requirements.txt").write_text(
        'driver-linux==1.0; sys_platform == "linux" and platform_machine == "x86_64"\n'
        'driver==2.0; sys_platform != "linux" or platform_machine != "x86_64"\n',
        encoding="utf-8",
    )
    (tmp_path / "requirements.lock").write_text("driver-linux==1.0\n", encoding="utf-8")

    assert updater.check_lockfile_sync(tmp_path).problems == []
    assert "driver" in updater.parse_python_pins(tmp_path / "requirements.txt")
