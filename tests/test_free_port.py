"""scripts/free_port.py: only an earlier snflwr.ai server is ever stopped."""

import importlib.util
import socket
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parent.parent

_SPEC = importlib.util.spec_from_file_location(
    "free_port", ROOT / "scripts" / "free_port.py"
)
free_port = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(free_port)

_LISTEN = """
import socket, sys, time
s = socket.socket()
s.bind(("127.0.0.1", 0))
s.listen()
print(s.getsockname()[1], flush=True)
time.sleep(60)
"""
_CONNECT = """
import socket, sys, time
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
print("connected", flush=True)
time.sleep(60)
"""


@pytest.fixture
def program():
    """Starts Python programs, and ends them after the test."""
    started = []

    def start(code, *args, cwd=None):
        process = subprocess.Popen(
            [sys.executable, "-c", code, *args],
            stdout=subprocess.PIPE,
            text=True,
            cwd=cwd,
        )
        started.append(process)
        return process, process.stdout.readline().strip()

    yield start
    for process in started:
        process.kill()
        process.wait()
        process.stdout.close()


@pytest.fixture(autouse=True)
def _no_long_wait(monkeypatch):
    monkeypatch.setattr(free_port, "RELEASE_SECONDS", 0)
    monkeypatch.setattr(free_port, "STOP_SECONDS", 5)


def test_a_free_port_is_fine():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert free_port.main([str(port), "--stop-earlier-snflwr"]) == 0


def test_another_program_keeps_running_and_is_named(program, tmp_path, capsys):
    process, port = program(_LISTEN, cwd=tmp_path)

    assert free_port.main([port, "--stop-earlier-snflwr"]) == 1

    assert process.poll() is None
    message = capsys.readouterr().err
    assert f"process {process.pid}" in message
    assert port in message


def test_an_earlier_server_is_stopped_but_not_the_browser(program):
    server, port = program(_LISTEN, "-m", "api.server")
    browser, _ = program(_CONNECT, port)

    assert free_port.main([port, "--stop-earlier-snflwr"]) == 0

    assert server.wait(timeout=5) is not None
    assert browser.poll() is None


def test_without_the_option_nothing_is_stopped(program):
    server, port = program(_LISTEN, "api.server")

    assert free_port.main([port]) == 1

    assert server.poll() is None


def test_a_worker_that_outlived_the_server_is_ours(program, tmp_path):
    ours, _ = program(_LISTEN, "multiprocessing.spawn", cwd=ROOT)
    other, _ = program(_LISTEN, "multiprocessing.spawn", cwd=tmp_path)

    assert free_port.is_snflwr(psutil.Process(ours.pid))
    assert not free_port.is_snflwr(psutil.Process(other.pid))


def test_the_start_scripts_stop_nothing_by_port():
    """They once ended whatever used the port, a parent's browser included."""
    for name in ("start_snflwr.sh", "start_snflwr.ps1", "START_SNFLWR.bat"):
        text = (ROOT / name).read_text(encoding="utf-8").replace("\\", "/")
        assert "scripts/free_port.py 39150 --stop-earlier-snflwr" in text, name
        assert "scripts/free_port.py 3000" in text, name
        assert "lsof" not in text and "Get-NetTCPConnection" not in text, name
