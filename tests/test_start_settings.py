"""An install that starts with start_snflwr gets the secrets that it lacks, once."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
MADE = {"MASTER_KEY_PASSPHRASE", "WEBUI_SECRET_KEY", "INTERNAL_API_KEY"}
# config.py adds these itself, the first time that it is read.
FROM_CONFIG = {"JWT_SECRET_KEY", "DB_ENCRYPTION_KEY"}


@pytest.fixture
def install(tmp_path):
    """A folder with the files that the script needs, and a way to run it."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "start_settings.py", tmp_path / "scripts")
    for name in ("config.py", "resource_detection.py"):
        shutil.copy(ROOT / name, tmp_path)
    shutil.copytree(
        ROOT / "utils", tmp_path / "utils", ignore=shutil.ignore_patterns("__pycache__")
    )
    data = tmp_path / "data"
    data.mkdir()

    def run(**environment):
        return subprocess.run(
            [sys.executable, "scripts/start_settings.py"],
            cwd=tmp_path,
            env={
                "PATH": "/usr/bin:/bin",
                "SNFLWR_DATA_DIR": str(data),
                "PYTHONIOENCODING": "utf-8",
                **environment,
            },
            capture_output=True,
            text=True,
        )

    run.env, run.data = tmp_path / ".env", data
    return run


def test_it_adds_what_is_missing_once(install):
    install.env.write_text("SMTP_HOST=mail.example.com", encoding="utf-8")
    first = install()
    assert first.returncode == 0, first.stderr
    values = dotenv_values(install.env)
    assert values.keys() - FROM_CONFIG == {"SMTP_HOST"} | MADE
    assert values["SMTP_HOST"] == "mail.example.com"
    assert all(len(values[name]) >= 32 for name in MADE)
    assert len({values[name] for name in MADE}) == len(MADE)
    assert not any(values[name] in first.stdout + first.stderr for name in MADE)

    before = install.env.read_bytes()
    again = install()
    assert again.returncode == 0 and "Added" not in again.stdout
    assert install.env.read_bytes() == before


def test_a_value_that_is_there_stays(install):
    install.env.write_text("WEBUI_SECRET_KEY=mine\nMASTER_KEY_PASSPHRASE=\n")
    assert install().returncode == 0
    values = dotenv_values(install.env)
    assert values["WEBUI_SECRET_KEY"] == "mine"
    assert len(values["MASTER_KEY_PASSPHRASE"]) >= 32
    assert install.env.read_text().count("WEBUI_SECRET_KEY") == 1


def test_a_value_from_the_environment_counts(install):
    done = install(MASTER_KEY_PASSPHRASE="from outside", WEBUI_SECRET_KEY="also", INTERNAL_API_KEY="too")
    assert done.returncode == 0
    assert not MADE & dotenv_values(install.env).keys()


def test_a_locked_key_never_gets_a_new_passphrase(install):
    (install.data / ".encryption_key").write_bytes(b"snflwr-wrapped-v1:abc:def")
    done = install()
    assert done.returncode == 0 and "Put your copy of it back" in done.stderr
    added = MADE & dotenv_values(install.env).keys()
    assert added == MADE - {"MASTER_KEY_PASSPHRASE"}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no file modes")
def test_nobody_else_can_read_the_file(install):
    install.env.write_text("A=b\n")
    install.env.chmod(0o644)
    install()
    assert install.env.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "script", ["start_snflwr.sh", "start_snflwr.ps1", "START_SNFLWR.bat"]
)
def test_each_start_script_uses_it_first_and_turns_the_backup_on(script):
    text = (ROOT / script).read_text(encoding="utf-8").replace("\\", "/")
    settings = text.index("python scripts/start_settings.py")
    assert settings < text.index("python -m database.init_db")
    start = text.index("python -m api.server") if ".ps1" not in script else (
        text.index('"-m api.server"')
    )
    assert settings < start
    for setting in ("BACKUP_IN_API", "MAINTENANCE_IN_API", "OWUI_CONTAINER"):
        assert text.index(setting) < start


def test_the_container_has_the_name_that_the_start_scripts_give():
    compose = yaml.safe_load(
        (ROOT / "frontend/open-webui/docker-compose.yaml").read_text(encoding="utf-8")
    )
    page = compose["services"]["open-webui"]
    assert page["container_name"] == "open-webui"
    assert "open-webui:/app/backend/data" in page["volumes"]
    # No value that everybody knows.
    (secret,) = [e for e in page["environment"] if e.startswith("WEBUI_SECRET_KEY=")]
    assert secret.startswith("WEBUI_SECRET_KEY=${WEBUI_SECRET_KEY:?")
