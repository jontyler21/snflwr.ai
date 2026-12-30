"""Setup and start on one computer, where Windows and a Mac differ from Linux.

What these scripts do is tried on real Windows and Mac machines by
scripts/ci/home_walk/walk.py. Here is what went wrong there and must not come back.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from core import serving_plan
from installer import cli, config, firewall, ollama_setup

from scripts import install_packages

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = (ROOT / "start_snflwr.ps1").read_text(encoding="utf-8")


def _code(text):
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


# --- Windows --------------------------------------------------------------------


def test_the_batch_file_leaves_the_work_to_the_powershell_script():
    """The two had drifted apart: one of them never downloaded the disclosure model."""
    batch = (ROOT / "START_SNFLWR.bat").read_text(encoding="utf-8")
    assert '-File "%~dp0start_snflwr.ps1" %OPTION%' in batch
    assert not re.search(r"python|ollama|docker", batch, re.I)
    taken = re.search(r"ValidateSet\((.*?)\)", POWERSHELL, re.S)[1]
    for option in re.findall(r"-Setup ([\w-]+)", batch):
        assert f'"{option}"' in taken


def test_no_program_can_end_the_powershell_script_by_writing_an_error():
    """Windows PowerShell ends a script at the first line that a program writes to its
    error output, when that output is redirected. 1.6.1 stopped there at its first start.
    """
    redirected = [line.strip() for line in _code(POWERSHELL) if "2>" in line]
    helpers = re.findall(
        r'^function [\w-]+ \{\n(?:(?!^\}).*\n)*?    \$ErrorActionPreference = "Continue"\n'
        r"((?:(?!^\}).*\n)*)",
        POWERSHELL,
        re.M,
    )
    in_helpers = [
        line.strip() for body in helpers for line in body.splitlines() if "2>" in line
    ]
    # The last one is not PowerShell's: cmd writes the server's log with it.
    others = [line for line in redirected if line not in in_helpers]
    assert len(others) == 1 and "-m api.server > logs\\api.log 2>&1" in others[0]


def test_every_web_request_works_without_internet_explorer():
    requests = [line for line in _code(POWERSHELL) if "Invoke-WebRequest" in line]
    assert requests and all("-UseBasicParsing" in line for line in requests)


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_says_how_much_memory_there_is():
    from installer import detection

    assert detection._windows_memory_bytes() > 2**30


# --- the graphics card ----------------------------------------------------------


@pytest.mark.parametrize(
    "system, vram_gb, says",
    [
        ("Darwin", 0.0, "a Mac has no such card"),
        ("Windows", 0.0, "this computer has none"),
        ("Linux", 12.0, "card has 12 GB"),
    ],
)
def test_the_refusal_says_what_is_there_and_what_is_needed(
    monkeypatch, system, vram_gb, says
):
    monkeypatch.setattr(serving_plan.platform, "system", lambda: system)
    text = serving_plan.hardware_refusal(vram_gb)
    assert says in text and "at least 22 GB" in text


def test_the_installer_asks_for_the_card_before_it_installs_anything(
    monkeypatch, capsys
):
    """A Mac got Docker, the packages and Ollama before it was refused."""
    monkeypatch.setattr(serving_plan, "_detect_vram_gb", lambda: 8.0)
    for name in ("BASE_MODEL", "OLLAMA_DEFAULT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    for name in ("ensure_venv", "check_system_requirements", "configure_firewall"):
        monkeypatch.setattr(cli, name, lambda name=name: pytest.fail(name))
    with pytest.raises(SystemExit) as ended:
        cli.main()
    assert ended.value.code == 1
    assert "card has 8 GB" in capsys.readouterr().out


def test_a_model_that_the_operator_chose_is_not_refused(monkeypatch):
    monkeypatch.setattr(serving_plan, "_detect_vram_gb", lambda: 0.0)
    monkeypatch.setenv("BASE_MODEL", "gemma4:e4b")
    ollama_setup.refuse_a_computer_that_cannot_tutor()
    assert ollama_setup.choose_model() == "gemma4:e4b"


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script")
@pytest.mark.parametrize("vram_gb, installs", [(0, False), (24, True)])
def test_the_start_script_asks_for_the_card_before_it_installs_ollama(
    tmp_path, vram_gb, installs
):
    text = (ROOT / "start_snflwr.sh").read_text(encoding="utf-8")
    part = text[
        text.index(
            "# The installer writes the certified tutor's own name"
        ) : text.index("# Only the API talks to Ollama")
    ]
    # Only the programs that this part needs, and no Ollama.
    (tmp_path / "python").symlink_to(sys.executable)
    (tmp_path / "uname").write_text("#!/bin/sh\necho Linux\n")
    (tmp_path / "curl").write_text("#!/bin/sh\necho 'echo installed'\n")
    for name in ("uname", "curl"):
        (tmp_path / name).chmod(0o755)
    (tmp_path / "sh").symlink_to("/bin/sh")
    done = subprocess.run(
        ["/bin/bash", "-ec", part],
        cwd=ROOT,
        env={"PATH": str(tmp_path), "VRAM_GB": str(vram_gb)},
        capture_output=True,
        text=True,
    )
    assert ("installed" in done.stdout) is installs, done.stderr
    assert (done.returncode == 0) is installs
    assert ("NVIDIA graphics card" in done.stderr) is not installs


# --- packages -------------------------------------------------------------------


@pytest.fixture
def environment(tmp_path, monkeypatch):
    """A virtual environment that is empty, and the calls of pip."""
    wanted = tmp_path / "requirements.txt"
    wanted.write_text("one==1\n")
    monkeypatch.setattr(install_packages, "REQUIREMENTS", wanted)
    monkeypatch.setattr(install_packages.sys, "prefix", str(tmp_path))
    calls = []
    result = {"code": 0}

    def run(command, **_):
        calls.append(command)
        return subprocess.CompletedProcess(command, result["code"])

    monkeypatch.setattr(install_packages.subprocess, "run", run)
    return wanted, calls, result


def test_an_update_gets_its_new_packages(environment):
    """Only a missing fastapi started pip, so an update kept the old packages."""
    wanted, calls, _ = environment
    assert install_packages.main() == 0 and len(calls) == 1
    assert install_packages.main() == 0 and len(calls) == 1
    wanted.write_text("one==2\n")
    assert install_packages.main() == 0 and len(calls) == 2


def test_packages_that_could_not_be_installed_are_tried_again(environment, capsys):
    _, calls, result = environment
    result["code"] = 1
    assert install_packages.main() == 1
    assert "internet connection" in capsys.readouterr().err
    result["code"] = 0
    assert install_packages.main() == 0 and len(calls) == 2


def test_packages_never_go_into_the_python_of_the_system(environment, monkeypatch):
    _, calls, _ = environment
    monkeypatch.setattr(
        install_packages.sys, "base_prefix", install_packages.sys.prefix
    )
    assert install_packages.main() == 2 and not calls


@pytest.mark.parametrize("script", ["start_snflwr.sh", "start_snflwr.ps1"])
def test_each_start_looks_for_new_packages_before_it_uses_one(script):
    text = (ROOT / script).read_text(encoding="utf-8")
    assert text.index("scripts/install_packages.py") < text.index(
        "scripts/start_settings.py"
    )


# --- data and network -----------------------------------------------------------


def test_data_that_this_env_cannot_open_is_explained(monkeypatch, tmp_path, capsys):
    """A family that installed again in a new folder got a page of Python."""

    class Locked:
        def initialize_database(self):
            raise ValueError("Unable to decrypt database.")

    monkeypatch.setattr("storage.database.DatabaseManager", Locked)
    monkeypatch.setenv("SNFLWR_DATA_DIR", str(tmp_path))
    assert config.initialize_database() is False
    said = capsys.readouterr().out
    assert str(tmp_path) in said and "copy the .env of the earlier install" in said


def test_nobody_on_the_network_reaches_the_models_directly():
    """Ollama answers without looking at what a child writes."""
    assert 11434 not in dict(firewall.SNFLWR_PORTS)
    for script in ("start_snflwr.sh", "start_snflwr.ps1"):
        assert "OLLAMA_HOST" not in (ROOT / script).read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
def test_the_mac_can_open_the_file_with_a_double_click():
    assert os.access(ROOT / "Start snflwr.command", os.X_OK)


def test_a_container_can_read_the_scripts_of_a_windows_install():
    """Git for Windows gives text files Windows line ends unless it is told not to."""
    scripts = subprocess.check_output(
        ["git", "ls-files", "*.sh", "*.py", "*.modelfile"], cwd=ROOT, text=True
    ).split()
    told = subprocess.check_output(
        ["git", "check-attr", "eol", "--", *scripts], cwd=ROOT, text=True
    )
    assert {line.rsplit(": ", 1)[1] for line in told.splitlines()} == {"lf"}
    # An update leaves the line ends of a file that is the same in both versions.
    start = (ROOT / "start_snflwr.ps1").read_text(encoding="utf-8")
    assert start.index("$chatPageStart, $lines.Replace") < start.index('"up", "-d"')
