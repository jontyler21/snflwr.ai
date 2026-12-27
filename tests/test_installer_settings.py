"""What the installer writes into .env, and what it asks before the first start."""

import subprocess
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values

from installer import cli
from installer import config as installer_config

STICK = "/media/pat/Pat's blue stick/SnflwrAI"


@pytest.fixture
def written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(installer_config.platform, "system", lambda: "Linux")
    installer_config.create_env_file(
        {
            "DATABASE_TYPE": "sqlite",
            "SNFLWR_DATA_DIR": STICK,
            "ENCRYPTION_KEY_PATH": STICK,
            "LOG_PATH": f"{STICK}/logs",
            "JWT_SECRET_KEY": "j" * 64,
        }
    )
    return tmp_path / ".env"


@pytest.mark.skipif(sys.platform == "win32", reason="bash reads it on Linux and Mac")
def test_a_folder_with_a_space_reaches_the_start_script_and_python(written):
    """start_snflwr.sh reads .env as a shell script, and config.py with dotenv."""
    read = subprocess.run(
        ["bash", "-ec", f"source '{written}'; printf '%s\\n' \"$SNFLWR_DATA_DIR\""],
        capture_output=True,
        text=True,
    )
    assert (read.returncode, read.stdout, read.stderr) == (0, f"{STICK}\n", "")
    values = dotenv_values(written)
    assert values["SNFLWR_DATA_DIR"] == values["ENCRYPTION_KEY_PATH"] == STICK
    assert values["LOG_PATH"] == f"{STICK}/logs"


def test_windows_gets_the_folder_as_it_is(tmp_path, monkeypatch):
    """START_SNFLWR.bat keeps quotes as part of the value."""
    monkeypatch.setattr(installer_config.platform, "system", lambda: "Windows")
    folder = r"C:\Users\Pat Martinez\SnflwrAI"
    assert installer_config._path_value(folder) == folder


def test_the_installer_asks_for_email_and_the_outside_adult(monkeypatch):
    ran = []
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, **options: ran.append((command, options))
    )
    cli.set_up_alerts()
    steps = [[Path(command[1]).name, *command[2:]] for command, _ in ran]
    assert steps == [
        ["start_settings.py"],
        ["home_setup.py", "email", "--env-file", ".env"],
        ["home_setup.py", "contact", "--env-file", ".env", "--api-container="],
    ]
    for command, options in ran:
        assert Path(command[1]).is_file()
        assert options["env"]["SNFLWR_SETUP_COMMAND"] == cli.start_command()


def test_a_computer_that_cannot_tutor_ends_the_installer_before_it_sets_up_anything(
    monkeypatch,
):
    def refuse(**_):
        raise cli.UnsupportedHardwareError("no certified tutor fits 8.0 GB VRAM")

    monkeypatch.setattr(cli, "setup_ollama", refuse)
    for name in ("ensure_venv", "check_system_requirements", "configure_firewall"):
        monkeypatch.setattr(cli, name, lambda: None)
    for name in ("check_python_version", "check_dependencies"):
        monkeypatch.setattr(cli, name, lambda: True)
    monkeypatch.setattr(
        cli, "create_env_file", lambda _: pytest.fail("it went on installing")
    )
    with pytest.raises(SystemExit) as ended:
        cli.main()
    assert ended.value.code == 1
