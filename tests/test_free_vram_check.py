"""The installer sizes the tutor to the card memory that is free, not sold.

Measured 2026-12-23 on a 24 GB card that also drives a desktop: the tutor loaded
at 24576 with 42 MiB to spare, after running out of memory on its first try. Only
the card's total had been checked. FREE_IDLE_GB is what that machine had free.
"""

import re
import subprocess
from pathlib import Path

import pytest

import scripts.certified_tutor as certified_tutor
from core import serving_plan
from core.serving_plan import CERTIFIED_BACKBONES

ROOT = Path(__file__).resolve().parents[1]
TUTOR = CERTIFIED_BACKBONES[0]
FREE_IDLE_GB = 21958 / 1024


def _run(capsys, monkeypatch, free_gb, *extra):
    monkeypatch.setattr(certified_tutor, "detect_free_vram_gb", lambda: free_gb)
    rc = certified_tutor.main(["--vram-gb", "24", "--check-free", *extra])
    return rc, capsys.readouterr().out.strip()


def test_the_measured_desktop_card_gets_the_smaller_window():
    assert TUTOR.windows_that_fit(FREE_IDLE_GB) == (TUTOR.num_ctx,)


def test_an_idle_card_gets_every_validated_window_largest_first():
    assert TUTOR.windows_that_fit(23.5) == (TUTOR.validated_ceiling, TUTOR.num_ctx)


def test_a_window_with_no_measured_footprint_is_never_offered():
    entry = serving_plan.CertifiedBackbone(
        model="m",
        base="b",
        engine="ollama",
        num_ctx=16384,
        vram_gb=21.0,
        sealed_on="2026-09-17",
        note="",
        max_validated_num_ctx=24576,
    )
    assert entry.windows_that_fit(48.0) == (16384,)


def test_a_card_that_is_too_full_is_refused_with_what_to_do(capsys, monkeypatch):
    rc, out = _run(capsys, monkeypatch, 12.0)
    assert rc == 4
    assert "12.0 GB is free" in out
    assert "Close games" in out


def test_a_configured_window_that_fits_is_kept(capsys, monkeypatch):
    rc, out = _run(capsys, monkeypatch, 23.5, "--current-num-ctx", str(TUTOR.num_ctx))
    assert rc == 0
    assert out.split("\t")[2] == str(TUTOR.num_ctx)


def test_a_configured_window_that_no_longer_fits_is_lowered(capsys, monkeypatch):
    rc, out = _run(
        capsys,
        monkeypatch,
        FREE_IDLE_GB,
        "--current-num-ctx",
        str(TUTOR.validated_ceiling),
    )
    assert rc == 0
    assert out.split("\t")[2] == str(TUTOR.num_ctx)


def test_unknown_free_memory_is_not_a_full_card(capsys, monkeypatch):
    rc, out = _run(capsys, monkeypatch, None)
    assert rc == 0
    assert out.split("\t")[2] == str(TUTOR.num_ctx)


def test_a_card_that_is_too_small_is_still_a_different_answer(capsys, monkeypatch):
    monkeypatch.setattr(certified_tutor, "detect_free_vram_gb", lambda: 7.0)
    assert certified_tutor.main(["--vram-gb", "8", "--check-free"]) == 3


@pytest.mark.parametrize(
    "stdout, expected",
    [("21958\n", 21958 / 1024), ("100\n21958\n", 21958 / 1024), ("[N/A]\n", None)],
)
def test_free_memory_is_read_from_the_emptiest_card(monkeypatch, stdout, expected):
    class Result:
        returncode = 0

    Result.stdout = stdout
    monkeypatch.setattr(serving_plan.shutil, "which", lambda _: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(serving_plan.subprocess, "run", lambda *a, **k: Result())
    assert serving_plan.detect_free_vram_gb() == expected


def test_deploy_stops_on_a_full_card_before_it_changes_anything():
    text = (ROOT / "deploy.sh").read_text()
    branch = re.search(r'elif \[\[ "\$CERT_RC" -eq 4 \]\]; then\n(.*?)\nelse\n', text, re.S)
    assert branch, "deploy.sh does not handle a card that is too full"
    assert "exit 1" in branch.group(1)
    assert text.index('"$CERT_RC" -eq 4') < text.index("INFERENCE_NUM_CTX=${CERT_CTX}")


@pytest.mark.parametrize("name", ["deploy.sh", "start_snflwr.sh", "start_snflwr.ps1"])
def test_every_start_path_checks_free_memory(name):
    assert "--check-free" in (ROOT / name).read_text()


@pytest.mark.parametrize(
    "name", ["docker/compose/docker-compose.home.yml", "start_snflwr.sh"]
)
def test_the_image_reader_stays_off_the_card(name):
    """It never fits on a 24 GB card, and students cannot send images."""
    text = (ROOT / name).read_text()
    assert "LLAMA_ARG_MMPROJ_OFFLOAD:-false" in text


def test_importing_the_script_leaves_logging_on():
    """The script silences its own log lines, which callers would read as output."""
    import logging

    assert certified_tutor.__name__ != "__main__"
    assert logging.root.manager.disable == logging.NOTSET


# --- what an earlier install holds on the card is not another program -----------


def _measure(rc, running="true", env=""):
    """Run the part of deploy.sh that measures, and return what it did in order."""
    text = (ROOT / "deploy.sh").read_text()
    part = text[text.index("CERT_ARGS=(--vram-gb") : text.index('CERT_MODEL=""\n')]
    script = "\n".join(
        [
            "set -euo pipefail",
            "exec 3>&2",
            'info() { echo "info"; }; warn() { echo "warn $*"; }; sleep() { :; }',
            f'docker() {{ echo "$1" >&3; [ "$1" != inspect ] || echo {running}; }}',
            f"python3() {{ echo measure >&3; {'kill -TERM $$' if rc is None else f'return {rc}'}; }}",
            f"DETECTED_VRAM_GB=24; SCRIPT_DIR=.; ENV_FILE={env or '/nonexistent'}",
            part,
            'echo "rc $CERT_RC" >&3',
        ]
    )
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    return [line for line in out.stderr.splitlines() if line]


@pytest.mark.parametrize("rc", [0, 3, 4])
def test_deploy_measures_without_its_own_tutor_on_the_card(rc):
    """Measured 2026-12-24: right after a start of the computer the tutor was still
    loading, and ./deploy.sh told the family to close other programs."""
    assert _measure(rc) == ["inspect", "stop", "measure", "start", f"rc {rc}"]


def test_a_deploy_that_is_stopped_while_measuring_starts_the_tutor_again():
    assert _measure(None) == ["inspect", "stop", "measure", "start"]


def test_a_first_install_has_nothing_to_pause():
    assert _measure(0, running="false") == ["inspect", "measure", "rc 0"]


def test_a_card_that_an_arbiter_empties_is_not_measured(tmp_path):
    env = tmp_path / "env"
    env.write_text("SNFLWR_GPU_ARBITER_URL=http://arbiter:11460\n")
    assert _measure(0, env=env) == ["measure", "rc 0"]
