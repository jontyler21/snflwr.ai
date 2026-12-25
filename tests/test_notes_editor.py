"""The Study Vault's notes editor (SilverBullet) never runs without a sign-in."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
START = ROOT / "docker/silverbullet/start.sh"
FILES = ("docker-compose.home.yml", "docker-compose.yml")


@pytest.fixture(params=FILES)
def editor(request):
    path = ROOT / "docker/compose" / request.param
    return yaml.safe_load(path.read_text())["services"]["snflwr-vault"]


def test_the_version_is_fixed_and_no_setting_changes_it(editor):
    assert editor["image"] == "ghcr.io/silverbulletmd/silverbullet:2.12.1-slim"


def test_it_starts_with_our_script_and_opens_only_on_this_computer(editor):
    assert editor["entrypoint"][-1] == "/start-vault.sh"
    assert "../silverbullet/start.sh:/start-vault.sh:ro" in editor["volumes"]
    assert all(port.startswith("127.0.0.1:") for port in editor["ports"])


def test_it_gets_the_sign_in_and_runs_no_programs(editor):
    assert set(editor["environment"]) == {
        "SB_USER=${VAULT_AUTH_USER:-}",
        "SB_SHELL_BACKEND=off",
    }


def _sign_in(tmp_path, given):
    """Run the start script as the container does. Returns the sign-in in effect."""
    # The container's own commands: whoever owns the folder is asked of `stat`.
    fakes = {"stat": "echo 0", "silverbullet": 'echo "login=$SB_USER folder=$1"'}
    for name, does in fakes.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{does}\n")
        (tmp_path / name).chmod(0o755)
    script = tmp_path / "start.sh"
    script.write_text(
        START.read_text().replace("/silverbullet /space", "silverbullet /space")
    )
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
    if given is not None:
        env["SB_USER"] = given
    result = subprocess.run(
        ["sh", str(script)], env=env, capture_output=True, text=True, check=True
    )
    assert result.stdout.endswith("folder=/space\n")
    closed = "The notes editor is closed" in result.stdout
    return result.stdout.split("login=")[1].split(" folder=")[0], closed


def test_the_sign_in_that_was_set_is_used(tmp_path):
    assert _sign_in(tmp_path, "parent:abcd-efgh") == ("parent:abcd-efgh", False)


@pytest.mark.parametrize("given", [None, "", "parent", "parent:", ":abcd"])
def test_without_a_sign_in_nobody_can_open_it(tmp_path, given):
    login, closed = _sign_in(tmp_path, given)
    name, password = login.split(":")
    assert closed and name == "nobody" and len(password) == 48
    assert _sign_in(tmp_path, given)[0] != login
