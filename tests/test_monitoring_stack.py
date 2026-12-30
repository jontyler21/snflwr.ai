"""The Prometheus, Alertmanager and Grafana that a school can start.

Each of them names metrics, settings and files of the others. A wrong name shows nowhere:
the alert just never comes.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MONITORING = ROOT / "enterprise" / "monitoring"
_NAME = re.compile(r"\bsnflwr_[a-z0-9_]+")


def _yaml(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


@pytest.fixture
def exported():
    """The names that /metrics really has."""
    from api.routes.metrics import PrometheusMetrics

    metrics = PrometheusMetrics()
    works = AsyncMock(return_value=True)

    async def text():
        with patch("api.routes.metrics.db_manager") as db, patch.multiple(
            metrics,
            _tutor_works=works,
            _safety_model_works=works,
            _harm_check_works=works,
            _email_works=works,
        ), patch(
            "core.card_watch.status",
            lambda: [{"card": 1, "part": "tutor", "up": True, "reason": None}],
        ), patch("api.routes.metrics.system_config") as config:
            config.SMTP_ENABLED = True
            config.APP_DATA_DIR = "/"
            db.execute_read.return_value = [{"count": 1}]
            return await metrics.generate_all_metrics()

    import asyncio

    return asyncio.run(text())


def test_every_alert_and_chart_uses_a_metric_that_exists(exported):
    rules = _yaml("enterprise/monitoring/alerts.yml")["groups"][0]["rules"]
    dashboard = json.loads((MONITORING / "grafana/snflwr.json").read_text("utf-8"))
    asked = [rule["expr"] for rule in rules]
    for panel in dashboard["panels"]:
        assert panel["datasource"]["uid"] == "snflwr-prometheus", panel["title"]
        asked += [target["expr"] for target in panel["targets"]]
    names = {name for expression in asked for name in _NAME.findall(expression)}
    assert names, "nothing is asked"
    missing = {n for n in names if not re.search(rf"^{n}[ {{]", exported, re.M)}
    assert not missing

    for service in re.findall(r'service="(\w+)"', "\n".join(asked)):
        assert f'snflwr_service_up{{service="{service}"}} 1' in exported


def test_prometheus_and_the_api_get_the_same_token():
    prometheus = _yaml("enterprise/monitoring/prometheus.yml")
    job = prometheus["scrape_configs"][0]
    api = _yaml("docker/compose/docker-compose.yml")["services"]["snflwr-api"]
    port = next(e for e in api["environment"] if e.startswith("API_PORT="))
    assert job["static_configs"][0]["targets"] == [f"snflwr-api:{port.split('=')[1]}"]
    token = "PROMETHEUS_METRICS_TOKEN"
    assert f"{token}=${{{token}:-}}" in api["environment"]

    stack = _yaml("docker/compose/docker-compose.monitoring.yml")["services"]
    assert any(e.startswith(f"{token}=${{{token}:?") for e in stack["prometheus"]["environment"])
    written = job["authorization"]["credentials_file"]
    assert written in stack["prometheus"]["command"][0]


def test_only_grafana_is_reachable_and_only_from_the_server():
    stack = _yaml("docker/compose/docker-compose.monitoring.yml")["services"]
    assert "ports" not in stack["prometheus"] and "ports" not in stack["alertmanager"]
    assert all(p.startswith("127.0.0.1:") for p in stack["grafana"]["ports"])


def test_the_files_that_the_stack_mounts_exist():
    stack = _yaml("docker/compose/docker-compose.monitoring.yml")["services"]
    mounted = [
        volume.split(":")[0]
        for service in stack.values()
        for volume in service["volumes"]
        if volume.startswith(".")
    ]
    assert mounted
    for path in mounted:
        assert (ROOT / "docker/compose" / path).is_file(), path


@pytest.mark.skipif(os.name == "nt", reason="it runs in a Linux container")
def test_alertmanager_gets_the_mail_settings_as_they_are(tmp_path):
    script = (MONITORING / "start-alertmanager.sh").read_text(encoding="utf-8")
    script = script.replace("/tmp/", f"{tmp_path}/")
    script = script.replace("exec /bin/alertmanager", "true")
    settings = {
        "SMTP_HOST": "mail.example.org",
        "SMTP_PORT": "2465",
        "SMTP_USERNAME": "o'brien@example.org",
        "SMTP_PASSWORD": "p'a$s \"w\\o#rd",
        "SMTP_FROM_EMAIL": "alerts@example.org",
        "SMTP_USE_TLS": "true",
        "SMTP_USE_SSL": "true",
        "ADMIN_EMAIL": "admin@example.org",
    }
    subprocess.run(["sh", "-c", script], env={**os.environ, **settings}, check=True)
    config = yaml.safe_load((tmp_path / "alertmanager.yml").read_text("utf-8"))
    assert config["global"] == {
        "smtp_smarthost": "mail.example.org:2465",
        "smtp_from": "alerts@example.org",
        "smtp_auth_username": "o'brien@example.org",
        "smtp_auth_password_file": f"{tmp_path}/smtp-password",
        "smtp_require_tls": True,
        "smtp_force_implicit_tls": True,
    }
    assert (tmp_path / "smtp-password").read_text("utf-8") == settings["SMTP_PASSWORD"]
    receiver = config["receivers"][0]
    assert receiver["name"] == config["route"]["receiver"]
    assert receiver["email_configs"][0]["to"] == "admin@example.org"


def test_the_setup_wizard_writes_what_the_stack_needs():
    stack = (ROOT / "docker/compose/docker-compose.monitoring.yml").read_text("utf-8")
    wizard = (ROOT / "scripts/setup_production.py").read_text(encoding="utf-8")
    for name in ("PROMETHEUS_METRICS_TOKEN", "GRAFANA_PASSWORD"):
        assert f"{{{name}:?" in stack
        assert f'"{name}=' in wizard
