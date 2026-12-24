#!/usr/bin/env python3
"""Start snflwr.ai the way a home install without Docker does, on this system.

Run after ``pip install -r requirements.txt``. Windows and Mac have their own
encryption driver, and no other job installs it. This starts the API with an empty
data folder, waits until it answers, and starts it again with what the first start
made. It checks that the database is encrypted, opens with its key and stays closed
with another one. Windows also reads text in its own encoding unless told otherwise,
so it checks that the parent dashboard arrives as it was written and that the
tutor's instructions can be read.
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
START_SECONDS = 120


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _settings(data: Path, port: int) -> dict[str, str]:
    return {
        **os.environ,
        "ENVIRONMENT": "development",
        "SNFLWR_DATA_DIR": str(data),
        "LOG_PATH": str(data / "logs"),
        "DB_TYPE": "sqlite",
        "DB_ENCRYPTION_ENABLED": "true",
        "DB_ENCRYPTION_KEY": secrets.token_hex(32),
        "JWT_SECRET_KEY": secrets.token_hex(32),
        "INTERNAL_API_KEY": secrets.token_hex(32),
        "PARENT_DASHBOARD_PASSWORD": secrets.token_urlsafe(16) + "aA1!",
        "REDIS_ENABLED": "false",
        "API_HOST": "127.0.0.1",
        "API_PORT": str(port),
        "API_RELOAD": "false",
    }


def _wait_until_it_answers(server: subprocess.Popen, port: int) -> dict:
    give_up = time.monotonic() + START_SECONDS
    while time.monotonic() < give_up:
        if server.poll() is not None:
            raise SystemExit(f"The API stopped with code {server.returncode}.")
        try:
            url = f"http://127.0.0.1:{port}/health"
            with urllib.request.urlopen(url, timeout=5) as answer:  # nosec B310
                return json.load(answer)
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    raise SystemExit(f"The API didn't answer within {START_SECONDS} seconds.")


def _check_dashboard(port: int) -> None:
    url = f"http://127.0.0.1:{port}/dashboard"
    with urllib.request.urlopen(url, timeout=30) as answer:  # nosec B310
        page = answer.read().decode("utf-8")
    written = ROOT / "api" / "static" / "dashboard" / "index.html"
    if page != written.read_text(encoding="utf-8"):
        raise SystemExit("The parent dashboard isn't shown as it was written.")


def _check_instructions() -> None:
    from core.inference import modelfile

    if not modelfile.load().persona:
        raise SystemExit("The tutor's instructions are empty.")


def _check_database(path: Path, key: str) -> None:
    from storage.encrypted_db_adapter import test_encryption_key

    if path.read_bytes()[:15] == b"SQLite format 3":
        raise SystemExit("The database is not encrypted.")
    if not test_encryption_key(path, key):
        raise SystemExit("The database doesn't open with its own key.")
    if test_encryption_key(path, secrets.token_hex(32)):
        raise SystemExit("The database opens with a wrong key.")


def _start_and_stop(port: int, settings: dict[str, str]) -> dict:
    server = subprocess.Popen(  # nosec B603
        [sys.executable, "-m", "api.server"], cwd=ROOT, env=settings
    )
    try:
        health = _wait_until_it_answers(server, port)
        _check_dashboard(port)
        return health
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def main() -> int:
    # Windows can't delete a log file that is still being closed.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        data = Path(folder) / "SnflwrAI"
        data.mkdir()
        port = _free_port()
        settings = _settings(data, port)
        _start_and_stop(port, settings)
        # Again, with the database and the key file that the first start made.
        health = _start_and_stop(port, settings)
        os.environ.update(settings)
        sys.path.insert(0, str(ROOT))
        _check_instructions()
        _check_database(data / "snflwr.db", settings["DB_ENCRYPTION_KEY"])
    print(
        f"The API started twice ({health.get('status')}), with an encrypted database."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
