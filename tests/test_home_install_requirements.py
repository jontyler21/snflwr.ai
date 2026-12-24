"""A home install without Docker can install what it needs, on each system.

``sqlcipher3-binary`` has files for Linux on x86-64 and for nothing else. As the
only pin it stopped ``pip install -r requirements.txt`` on Windows, which the
README names as supported, and on every Mac.
"""

import re
import subprocess
from importlib import metadata
from pathlib import Path

import pytest
from installer import cli, dependencies, deployment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements.txt"

SYSTEMS = {
    "Windows": ("win32", "Windows", "AMD64"),
    "Mac with Apple silicon": ("darwin", "Darwin", "arm64"),
    "Mac with Intel": ("darwin", "Darwin", "x86_64"),
    "Linux on x86-64": ("linux", "Linux", "x86_64"),
    "Linux on ARM": ("linux", "Linux", "aarch64"),
}


def _database_drivers(system):
    sys_platform, platform_system, machine = SYSTEMS[system]
    here = {
        "sys_platform": sys_platform,
        "platform_system": platform_system,
        "platform_machine": machine,
    }
    chosen = []
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if not line.lower().startswith("sqlcipher"):
            continue
        requirement = Requirement(line)
        if requirement.marker is None or requirement.marker.evaluate(here):
            chosen.append(requirement.name)
    return chosen


@pytest.mark.parametrize("system", SYSTEMS)
def test_each_system_gets_the_encryption_driver_that_exists_for_it(system):
    expected = "sqlcipher3-binary" if system == "Linux on x86-64" else "sqlcipher3"
    assert _database_drivers(system) == [expected]


def test_the_installer_notices_a_missing_encryption_driver(monkeypatch):
    """Without the driver a home database would be written unencrypted."""
    real_import = __import__

    def no_driver(name, *args, **kwargs):
        if name == "sqlcipher3":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    installed = []
    monkeypatch.setattr("builtins.__import__", no_driver)
    monkeypatch.setattr(dependencies, "ask_yes_no", lambda *a, **k: True)
    monkeypatch.setattr(
        subprocess, "run", lambda command, **kwargs: installed.append(command)
    )

    assert dependencies.check_dependencies() is True
    assert len(installed) == 1


@pytest.mark.parametrize("on_a_stick", [False, True])
def test_the_installer_says_where_the_key_is(monkeypatch, capsys, on_a_stick):
    """It called every folder a USB drive, and never named the file with the key."""
    monkeypatch.setenv("SNFLWR_DATA_DIR", "/home/pat/SnflwrAI")
    monkeypatch.delenv("DB_TYPE", raising=False)
    monkeypatch.setattr(cli, "check_ollama_installed", lambda: True)

    cli.show_next_steps({"DATABASE_TYPE": "sqlite", "USB_STORAGE": on_a_stick})

    said = capsys.readouterr().out
    assert "keep a copy of .env somewhere else" in said
    assert ("USB drive" in said) is on_a_stick
    assert ("study notes on it are plain text" in said) is on_a_stick


def test_data_goes_to_a_stick_only_when_asked_for(monkeypatch, tmp_path):
    """Pressing Enter must not put a child's data on whatever is plugged in."""
    stick = tmp_path / "stick"
    stick.mkdir()
    monkeypatch.setattr(deployment, "detect_usb_drives", lambda: [stick])
    monkeypatch.setattr(deployment.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        deployment, "ask_yes_no", lambda question, default=True: default
    )

    config = deployment.setup_family_deployment()

    assert config["SNFLWR_DATA_DIR"] == str(tmp_path / "SnflwrAI")
    assert "USB_STORAGE" not in config
    assert list(stick.iterdir()) == []


def _oldest_python_that_can_install():
    """The minor version of Python 3 that every pinned package accepts."""
    pins = [
        Requirement(line.split(" #")[0].strip())
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith(("#", "-"))
    ]
    accepted = []
    for pin in pins:
        try:
            wants = metadata.metadata(pin.name)["Requires-Python"]
        except metadata.PackageNotFoundError:  # the driver of another system
            continue
        accepted.append(SpecifierSet(wants or ""))
    return next(
        minor
        for minor in range(8, 20)
        if all(wants.contains(f"3.{minor}.99") for wants in accepted)
    )


@pytest.mark.parametrize(
    "script",
    [
        "installer/detection.py",
        "setup.sh",
        "setup.bat",
        "start_snflwr.sh",
        "start_snflwr.ps1",
        "START_SNFLWR.bat",
    ],
)
def test_no_script_accepts_a_python_that_cannot_install(script):
    """With 3.10 the check passed, and pip then stopped with a wall of text."""
    text = (REQUIREMENTS.parent / script).read_text(encoding="utf-8")
    asked = re.findall(r"\(3, (\d+)\)|REQUIRED_PYTHON_MINOR=(\d+)", text)
    assert asked
    needed = _oldest_python_that_can_install()
    assert {int(a or b) for a, b in asked} == {needed}
    assert f"3.{needed - 1}" not in text
