"""scripts/install_gpu_watchdog.sh must actually schedule the GPU watchdog.

The watchdog existed for months while nothing on a docker deploy ever ran it, so an
apt daily-upgrade daemon-reload left the tutor on CPU for ~6 hours unnoticed. These
tests drive the installer against a fake `crontab` backed by a temp file, and check
that deploy.sh invokes it -- a watchdog that is never scheduled is the original bug.

Found on 2026-12-28: Arch has no cron, so the watchdog was not scheduled there. The
systemd timer was tried with a real `systemd --user`; here a fake one notes the calls.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
INSTALLER = REPO / "scripts" / "install_gpu_watchdog.sh"
TAG = "# snflwr-gpu-watchdog (managed by scripts/install_gpu_watchdog.sh)"

EXISTING = (
    'MAILTO=""\n'
    "# WorldMonitor: refresh feeds\n"
    "0 4 * * * /opt/worldmonitor/run-seeders.sh >> /tmp/seed.log 2>&1\n"
)


@pytest.fixture
def fake_crontab(tmp_path):
    table = tmp_path / "crontab.txt"
    fake = tmp_path / "crontab"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'TABLE="{table}"\n'
        'if [ "$1" = "-l" ]; then\n'
        '  [ -f "$TABLE" ] || { echo "no crontab for user" >&2; exit 1; }\n'
        '  cat "$TABLE"\n'
        'elif [ "$1" = "-" ]; then\n'
        '  cat > "$TABLE"\n'
        "fi\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return fake, table


@pytest.fixture
def fake_systemd(tmp_path):
    """What `systemctl` was asked, and where the units go."""
    calls = tmp_path / "systemctl.txt"
    fake = tmp_path / "systemctl"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{calls}"\n'
        '[ -z "${FAILS:-}" ] || [[ "$*" != *"$FAILS"* ]]\n'
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    units = tmp_path / "units"
    env = {
        "SYSTEMCTL_CMD": str(fake),
        "LOGINCTL_CMD": "true",
        "SNFLWR_SYSTEMD_DIR": str(units),
        "GPU_WATCHDOG_INTERVAL": "120",
    }
    return env, units, lambda: calls.read_text().splitlines()


def run(fake, **env):
    """By default cron runs and systemd doesn't, whatever this computer has."""
    e = {
        **os.environ,
        "CRONTAB_CMD": str(fake),
        "PGREP_CMD": "true",
        "SYSTEMCTL_CMD": "no-such-systemctl",
        "SNFLWR_SYSTEMD_DIR": str(Path(fake).parent / "units"),
        **env,
    }
    return subprocess.run(
        ["bash", str(INSTALLER)], capture_output=True, text=True, env=e, timeout=30
    )


def watchdog_lines(text):
    return [
        l for l in text.splitlines() if "gpu_watchdog.sh" in l and not l.startswith("#")
    ]


def test_installs_into_an_empty_crontab(fake_crontab):
    fake, table = fake_crontab
    r = run(fake)
    assert r.returncode == 0, r.stderr
    text = table.read_text()
    assert text.count(TAG) == 1
    (line,) = watchdog_lines(text)
    assert line.startswith("*/2 * * * * ")
    assert str(REPO / "scripts" / "gpu_watchdog.sh") in line
    assert str(REPO / "logs" / "gpu_watchdog.log") in line
    # cron's PATH is minimal; docker and nvidia-smi must be reachable
    assert "PATH=/usr/local/bin:/usr/bin:/bin" in line


def test_preserves_existing_entries(fake_crontab):
    fake, table = fake_crontab
    table.write_text(EXISTING)
    assert run(fake).returncode == 0
    text = table.read_text()
    for original in EXISTING.strip().splitlines():
        assert original in text
    assert len(watchdog_lines(text)) == 1


def test_is_idempotent(fake_crontab):
    fake, table = fake_crontab
    table.write_text(EXISTING)
    for _ in range(3):
        assert run(fake).returncode == 0
    text = table.read_text()
    assert text.count(TAG) == 1
    assert len(watchdog_lines(text)) == 1
    assert text.count("run-seeders.sh") == 1


def test_off_removes_only_the_managed_entry(fake_crontab):
    fake, table = fake_crontab
    table.write_text(EXISTING)
    assert run(fake).returncode == 0
    r = run(fake, SNFLWR_GPU_WATCHDOG="off")
    assert r.returncode == 0, r.stderr
    text = table.read_text()
    assert TAG not in text
    assert watchdog_lines(text) == []
    assert "run-seeders.sh" in text


def test_missing_crontab_fails_loudly(tmp_path):
    r = run(tmp_path / "no-such-crontab")
    assert r.returncode != 0
    assert "schedule it manually" in r.stderr


def test_a_computer_without_cron_gets_a_systemd_timer(tmp_path, fake_systemd):
    env, units, calls = fake_systemd
    r = run(tmp_path / "no-such-crontab", **env)
    assert r.returncode == 0, r.stderr
    service = (units / "snflwr-gpu-watchdog.service").read_text()
    timer = (units / "snflwr-gpu-watchdog.timer").read_text()
    assert f'"{REPO}/scripts/gpu_watchdog.sh"' in service
    assert f"StandardOutput=append:{REPO}/logs/gpu_watchdog.log" in service
    assert "PATH=/usr/local/bin:/usr/bin:/bin" in service
    # It starts with the computer, runs soon, and again after each check.
    assert "WantedBy=timers.target" in timer
    assert "OnActiveSec=120" in timer and "OnUnitInactiveSec=120" in timer
    assert any(c.endswith("enable snflwr-gpu-watchdog.timer") for c in calls())
    assert any(c.endswith("restart snflwr-gpu-watchdog.timer") for c in calls())


def test_a_crontab_that_nothing_reads_is_not_enough(fake_crontab, fake_systemd):
    """Arch installs cronie without starting it."""
    fake, table = fake_crontab
    table.write_text(EXISTING)
    assert run(fake).returncode == 0
    env, units, _calls = fake_systemd
    assert run(fake, PGREP_CMD="false", **env).returncode == 0
    assert (units / "snflwr-gpu-watchdog.timer").exists()
    assert table.read_text().strip() == EXISTING.strip()


def test_cron_replaces_the_timer_once_it_runs(fake_crontab, fake_systemd):
    fake, table = fake_crontab
    env, units, calls = fake_systemd
    assert run(fake, PGREP_CMD="false", **env).returncode == 0
    assert run(fake, **env).returncode == 0
    assert len(watchdog_lines(table.read_text())) == 1
    assert list(units.iterdir()) == []
    assert any("disable --now snflwr-gpu-watchdog.timer" in c for c in calls())


def test_off_removes_the_timer(tmp_path, fake_systemd):
    env, units, _calls = fake_systemd
    assert run(tmp_path / "no-such-crontab", **env).returncode == 0
    r = run(tmp_path / "no-such-crontab", SNFLWR_GPU_WATCHDOG="off", **env)
    assert r.returncode == 0, r.stderr
    assert list(units.iterdir()) == []


def test_a_timer_that_does_not_start_fails_loudly(tmp_path, fake_systemd):
    env, units, _calls = fake_systemd
    r = run(tmp_path / "no-such-crontab", FAILS="restart", **env)
    assert r.returncode != 0
    assert "schedule it manually" in r.stderr
    assert list(units.iterdir()) == []


def test_a_first_check_that_fails_is_said(tmp_path, fake_systemd):
    env, units, _calls = fake_systemd
    r = run(tmp_path / "no-such-crontab", FAILS=" start ", **env)
    assert r.returncode == 0
    assert "the first check failed" in r.stderr
    assert (units / "snflwr-gpu-watchdog.timer").exists()


def test_the_timer_goes_on_after_a_logout_or_says_that_it_does_not(
    tmp_path, fake_systemd
):
    if os.getuid() == 0:
        pytest.skip("root's units don't belong to a login")
    env, _units, _calls = fake_systemd
    r = run(tmp_path / "no-such-crontab", **{**env, "LOGINCTL_CMD": "false"})
    assert r.returncode == 0
    assert "sudo loginctl enable-linger" in r.stderr


def test_deploy_sh_schedules_the_watchdog():
    """A watchdog nothing runs is the defect this file exists for."""
    deploy = (REPO / "deploy.sh").read_text()
    assert "scripts/install_gpu_watchdog.sh" in deploy
