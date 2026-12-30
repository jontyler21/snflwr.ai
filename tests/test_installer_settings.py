"""What the installer writes into .env, and what it asks before the first start."""

import subprocess
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values

from installer import cli
from installer import config as installer_config

STICK = "/media/pat/Pat's blue stick/SnflwrAI"


ANSWERS = {
    "DATABASE_TYPE": "sqlite",
    "SNFLWR_DATA_DIR": STICK,
    "ENCRYPTION_KEY_PATH": STICK,
    "LOG_PATH": f"{STICK}/logs",
    "JWT_SECRET_KEY": "j" * 64,
}


@pytest.fixture
def written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(installer_config.platform, "system", lambda: "Linux")
    installer_config.create_env_file(ANSWERS)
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
    """A backslash before a quote would be read as part of the value."""
    monkeypatch.setattr(installer_config.platform, "system", lambda: "Windows")
    folder = r"C:\Users\Pat Martinez\SnflwrAI"
    assert installer_config._path_value(folder) == folder


def test_running_the_installer_again_keeps_the_keys_to_the_data(written):
    """The installer itself says "run this installer again" when Ollama is missing."""
    kept = {
        "DB_ENCRYPTION_KEY": "d" * 43,
        "MASTER_KEY_PASSPHRASE": "m" * 43,
        "WEBUI_SECRET_KEY": "w" * 43,
        "SMTP_PASSWORD": "p#ss 'word'",
    }
    with open(written, "a", encoding="utf-8") as env:
        env.write("# Opens the data. Never change it.\n")
        env.writelines(f'{name}="{value}"\n' for name, value in kept.items())
    moved = {**ANSWERS, "SNFLWR_DATA_DIR": "/home/pat/SnflwrAI"}

    for _ in range(2):
        installer_config.create_env_file(moved)

    values = dotenv_values(written)
    assert {name: values[name] for name in kept} == kept
    assert values["SNFLWR_DATA_DIR"] == "/home/pat/SnflwrAI"
    text = written.read_text(encoding="utf-8")
    assert text.count("SNFLWR_DATA_DIR=") == 1
    assert "# Opens the data. Never change it.\n" in text


def test_a_backup_of_the_settings_never_replaces_an_earlier_one(written):
    contents = []
    for number in range(3):
        contents.append(written.read_text(encoding="utf-8"))
        installer_config.create_env_file({**ANSWERS, "JWT_SECRET_KEY": str(number) * 64})

    names = [".env.backup", ".env.backup.1", ".env.backup.2"]
    backups = [written.with_name(name) for name in names]
    assert [backup.read_text(encoding="utf-8") for backup in backups] == contents
    assert sorted(path.name for path in written.parent.iterdir()) == [".env", *names]
    if sys.platform != "win32":
        assert {path.stat().st_mode & 0o777 for path in [written, *backups]} == {0o600}


def test_settings_survive_when_the_new_ones_cant_be_written(written, monkeypatch):
    before = written.read_bytes()

    def full_disk(*_):
        raise OSError("No space left on device")

    monkeypatch.setattr(installer_config.os, "replace", full_disk)
    with pytest.raises(OSError):
        installer_config.create_env_file(ANSWERS)
    assert written.read_bytes() == before
    assert not list(written.parent.glob("*.tmp"))


@pytest.mark.parametrize(
    "again, window",
    [
        ({"OLLAMA_DEFAULT_MODEL": "small"}, None),
        ({"OLLAMA_DEFAULT_MODEL": "small", "INFERENCE_NUM_CTX": 8192}, "8192"),
        ({}, "24576"),
    ],
    ids=["model changed, not measured", "model changed, measured", "Ollama not found"],
)
def test_the_context_window_belongs_to_the_model(written, again, window):
    model = {"OLLAMA_DEFAULT_MODEL": "large", "INFERENCE_NUM_CTX": 24576}
    installer_config.create_env_file({**ANSWERS, **model})
    installer_config.create_env_file({**ANSWERS, **again})
    values = dotenv_values(written)
    assert values.get("INFERENCE_NUM_CTX") == window
    assert values["OLLAMA_DEFAULT_MODEL"] == again.get("OLLAMA_DEFAULT_MODEL", "large")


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

    monkeypatch.setattr(cli, "refuse_a_computer_that_cannot_tutor", lambda: None)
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
