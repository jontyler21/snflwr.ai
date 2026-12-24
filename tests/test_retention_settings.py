"""The retention periods an operator sets must reach the processes that delete.

SAFETY_LOG_RETENTION_DAYS and two others stood in .env.example since the first
release, but nothing read them. Each setting is checked at every place it passes.
"""

import re
from pathlib import Path

import pytest
import yaml

from config import safety_config

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker" / "compose"

SETTINGS = sorted(
    set(re.findall(r'_retention_days\(\s*"([A-Z_]+)"', (ROOT / "config.py").read_text()))
)
# The consent email, which the API sends, says how long backups are kept.
BACKUPS = ["BACKUP_RETENTION_DAYS", "OFFHOST_RETENTION_DAYS"]


def _environment(file, service):
    entries = yaml.safe_load((COMPOSE / file).read_text())["services"][service][
        "environment"
    ]
    return dict(entry.split("=", 1) for entry in entries)


def test_the_settings_are_found():
    assert len(SETTINGS) == 9


@pytest.mark.parametrize(
    "file, service, names",
    [
        ("docker-compose.home.yml", "snflwr-api", SETTINGS + BACKUPS),
        ("docker-compose.home.yml", "backup-cron", SETTINGS + BACKUPS),
        ("docker-compose.yml", "snflwr-api", SETTINGS + BACKUPS),
        ("docker-compose.yml", "celery-worker", SETTINGS + BACKUPS),
    ],
)
def test_compose_passes_every_period(file, service, names):
    environment = _environment(file, service)
    for name in names:
        passed = re.fullmatch(rf"\$\{{{name}:-(\d*)\}}", environment.get(name, ""))
        assert passed, f"{service} in {file} does not get {name}"
        if name in SETTINGS:
            assert passed[1] == "", "the default belongs in config.py only"


def test_kubernetes_sets_every_period_to_its_default():
    (settings, *_) = yaml.safe_load_all(
        (ROOT / "enterprise" / "k8s" / "configmap.yaml").read_text()
    )
    for name in SETTINGS:
        assert settings["data"].get(name) == str(getattr(safety_config, name)), name


@pytest.mark.parametrize("file", [".env.example", ".env.production.example"])
def test_the_examples_show_every_period(file):
    text = (ROOT / file).read_text()
    for name in SETTINGS:
        found = re.search(rf"^{name}=(\d+)$", text, re.M)
        assert found, f"{file} does not show {name}"
        assert int(found[1]) == getattr(safety_config, name)


def test_only_one_place_runs_the_cleanup():
    """At home the backup container does it, right after the backup."""
    home = _environment("docker-compose.home.yml", "snflwr-api")
    assert home["MAINTENANCE_IN_API"] == "false"
    for script in ("start_snflwr.sh", "start_snflwr.ps1", "START_SNFLWR.bat"):
        text = (ROOT / script).read_text(encoding="utf-8")
        setting = re.search(r"MAINTENANCE_IN_API\W+true", text)
        assert setting, f"{script} starts an API that never cleans up"
        assert setting.start() < text.rindex("-m api.server"), script
