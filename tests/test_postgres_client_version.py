"""One PostgreSQL major version, everywhere backups are made or tested.

A dump must be made and restored by the server's own major version. pg_dump
refuses a newer server, and a dump from a newer client sets parameters an older
server rejects: on 2026-12-21 the weekly restore drill failed because the runner's
client 18 emitted transaction_timeout, which PostgreSQL 16 does not have.

What docker-compose.yml runs is the reference. Changing the major version there
needs a data migration for existing installs, and these tests then name every
other place that has to move with it.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker" / "compose" / "docker-compose.yml"
WORKFLOWS = ROOT / ".github" / "workflows"


def _major(image: str) -> str:
    match = re.search(r"postgres(?:ql)?:(\d+)", image)
    assert match, f"no PostgreSQL major version in image {image!r}"
    return match.group(1)


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text())


SERVER_MAJOR = _major(_compose()["services"]["postgres"]["image"])


def test_image_installs_the_servers_client_version():
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    assert re.findall(r"^ARG PG_MAJOR=(\d+)$", dockerfile, re.MULTILINE) == [SERVER_MAJOR]
    assert '"postgresql-client-${PG_MAJOR}"' in dockerfile


@pytest.mark.parametrize(
    "manifest", ["postgres-deployment.yaml", "postgres-cnpg.yaml"]
)
def test_kubernetes_runs_the_same_major(manifest):
    text = (ROOT / "enterprise" / "k8s" / manifest).read_text()
    images = re.findall(r"^\s*(?:image|imageName):\s*(\S*postgres\S*)", text, re.MULTILINE)
    assert images and {_major(image) for image in images} == {SERVER_MAJOR}


def _ci_service_images():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            for service in (job.get("services") or {}).values():
                if "postgres" in service["image"]:
                    yield f"{path.name}:{name}", service["image"]


def test_ci_tests_against_the_production_major():
    images = dict(_ci_service_images())
    assert len(images) >= 3, f"found only {images} — parser bug?"
    wrong = {job: image for job, image in images.items() if _major(image) != SERVER_MAJOR}
    assert not wrong, f"production runs PostgreSQL {SERVER_MAJOR}, but CI uses {wrong}"


def test_ci_never_installs_the_runners_default_client():
    for path in WORKFLOWS.glob("*.yml"):
        assert not re.search(r"install[^\n]*\bpostgresql-client\b", path.read_text()), (
            f"{path.name} installs whatever client the runner image ships; "
            "use scripts/ci/install_postgres_client.sh"
        )


# ---------------------------------------------------------------------------
# the Compose worker that runs the scheduled backup
# ---------------------------------------------------------------------------


def _worker() -> dict:
    return _compose()["services"]["celery-worker"]


def _worker_env() -> dict:
    return dict(entry.split("=", 1) for entry in _worker()["environment"])


def test_worker_writes_backups_to_a_named_volume():
    """Without one they lived in the container layer and died with it."""
    target = _worker_env()["BACKUP_PATH"]
    sources = [v.split(":")[0] for v in _worker()["volumes"] if v.split(":")[1] == target]
    assert sources and sources[0] in _compose()["volumes"]


def test_worker_receives_the_documented_backup_settings():
    """A setting that stops at the env file is silently ignored: an operator who
    turned the off-host copy on would have had local backups only."""
    example = (ROOT / ".env.production.example").read_text()
    documented = set(
        re.findall(
            r"^((?:BACKUP|OFFHOST|RCLONE|OWUI_PG)_\w+|OWUI_DB_PASSWORD)=",
            example,
            re.MULTILINE,
        )
    )
    assert {"BACKUP_HEARTBEAT_URL", "OFFHOST_BACKUP_ENABLED"} <= documented
    assert documented <= set(_worker_env())


def test_worker_backs_up_the_open_webui_database_by_default():
    """Student accounts and chat history live there, not in snflwr_db."""
    assert _worker_env()["OWUI_PG_BACKUP_ENABLED"] == "${OWUI_PG_BACKUP_ENABLED:-true}"
