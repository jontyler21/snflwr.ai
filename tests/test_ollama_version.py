"""One version of Ollama for every kind of install, and an update that brings it.

The safety checks and the tutor are measured with one version. A home keeps the version
that it was installed with in .env.home, so deploy.sh has to move it on.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RELEASE = re.search(
    r'^OLLAMA_RELEASE="(\d+\.\d+\.\d+)"$', (ROOT / "deploy.sh").read_text(), re.M
).group(1)


@pytest.mark.parametrize(
    "path, name",
    [
        ("docker/compose/docker-compose.home.yml", "ollama/ollama:${OLLAMA_IMAGE_TAG:-%s}"),
        ("docker/Dockerfile.ollama", "FROM ollama/ollama:%s\n"),
        ("enterprise/k8s/ollama-deployment.yaml", "image: ollama/ollama:%s "),
        ("enterprise/k8s/jobs/install-models.yaml", "image: ollama/ollama:%s "),
        ("scripts/guarded_upgrade.sh", 'get_env_var OLLAMA_IMAGE_TAG "%s"'),
    ],
)  # fmt: skip
def test_every_install_gets_the_version_that_was_tested(path, name):
    text = (ROOT / path).read_text()
    assert name % RELEASE in text
    others = re.findall(r"^[^#\n]*ollama/ollama:(\d+\.\d+\.\d+)", text, re.M)
    assert set(others) <= {RELEASE}


def _deploy(folder, env_file, download="exit 0"):
    """What deploy.sh leaves in .env.home, and what it says."""
    script = (ROOT / "deploy.sh").read_text()
    start = script.index("# --- Newer Ollama ---")
    block = script[start : script.index("\n# The chat page keeps its own copy", start)]
    docker = folder / "docker"
    docker.write_text(f'#!/usr/bin/env bash\necho "docker $*"\n{download}\n')
    docker.chmod(0o755)
    env = folder / "env"
    env.write_text(env_file)
    said = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            'section() { :; }; info() { echo "$*"; }; warn() { echo "$*"; }\n' + block,
        ],
        cwd=folder,
        env={
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            "ENV_FILE": "env",
            "OLLAMA_RELEASE": RELEASE,
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return env.read_text(), said


@pytest.mark.parametrize("installed", ["0.30.9", "0.30.10", "0.9.6"])
def test_an_older_ollama_is_replaced(tmp_path, installed):
    env, said = _deploy(tmp_path, f"A=1\nOLLAMA_IMAGE_TAG={installed}\nB=2\n")
    assert env == f"A=1\nOLLAMA_IMAGE_TAG={RELEASE}\nB=2\n"
    assert f"docker pull ollama/ollama:{RELEASE}" in said


# The last two were chosen by hand.
@pytest.mark.parametrize("installed", [RELEASE, "0.100.0", "0.30.9-rocm"])
def test_the_same_a_newer_or_another_kind_of_ollama_stays(tmp_path, installed):
    env, said = _deploy(tmp_path, f"OLLAMA_IMAGE_TAG={installed}\n")
    assert env == f"OLLAMA_IMAGE_TAG={installed}\n"
    assert said == ""


@pytest.mark.parametrize("env_file", ["A=1\n", "A=1\nOLLAMA_IMAGE_TAG=\n"])
def test_the_version_is_written_down_where_it_is_missing(tmp_path, env_file):
    env, _ = _deploy(tmp_path, env_file)
    assert env.rstrip("\n").splitlines()[-1] == f"OLLAMA_IMAGE_TAG={RELEASE}"


def test_without_the_download_the_tutor_keeps_the_version_it_has(tmp_path):
    before = "OLLAMA_IMAGE_TAG=0.30.9\n"
    env, said = _deploy(tmp_path, before, download="exit 1")
    assert env == before
    assert "0.30.9 stays for now" in said
