"""Log files are deleted by age, not only by size (LOG_FILE_RETENTION_DAYS).

A home server fills 60 MB of log in years, and the lines hold children's profile ids,
so deleted children stayed in them for as long.
"""

import logging
import os
import time
from pathlib import Path

import pytest

from utils.logger import LoggerManager, ProcessSafeRotatingFileHandler, SafetyLogger

DAY = 86400


@pytest.fixture
def logs(tmp_path):
    """The logging of one process, in a folder of its own."""
    manager = object.__new__(LoggerManager)
    manager.log_dir = tmp_path
    manager.safety_logger = SafetyLogger(tmp_path)
    app = logging.getLogger("test_log_file_retention")
    app.propagate = False
    # Two handlers write to errors.log, as in the real process.
    names = ["snflwr.log", "errors.log", "errors.log"]
    handlers = [
        ProcessSafeRotatingFileHandler(tmp_path / n, maxBytes=10_000, backupCount=5)
        for n in names
    ]
    for handler in handlers:
        app.addHandler(handler)
    manager.file_handlers = handlers
    manager.app = app
    yield manager
    for handler in handlers:
        app.removeHandler(handler)
        handler.close()


def _age(path: Path, days: float) -> None:
    when = time.time() - days * DAY
    os.utime(path, (when, when))


def _days_pass(folder: Path, days: float) -> None:
    for path in folder.iterdir():
        when = path.stat().st_mtime - days * DAY
        os.utime(path, (when, when))


def _text(folder: Path) -> str:
    return "".join(p.read_text() for p in sorted(folder.iterdir()) if p.is_file())


def test_a_line_is_gone_after_30_days_although_the_log_is_in_use(logs, tmp_path):
    logs.delete_old_logs(30)
    logs.app.error("day 0")
    logs.safety_logger.log_incident("bullying", "child-of-day-0", "text", "major")
    for day in range(1, 32):
        _days_pass(tmp_path, 1)
        logs.app.error("later line")
        logs.safety_logger.log_incident("bullying", "later-child", "text", "major")
        logs.delete_old_logs(30)
        if day == 20:
            assert "day 0" in _text(tmp_path)
            assert "child-of-day-0" in _text(tmp_path)
    text = _text(tmp_path)
    assert "day 0" not in text
    assert "child-of-day-0" not in text
    assert "later line" in text and "later-child" in text


def test_nothing_is_lost_when_a_file_is_put_aside(logs, tmp_path):
    logs.app.error("first")
    logs.delete_old_logs(30)  # from an earlier version: nobody knows how old it is
    logs.app.error("second")
    assert (tmp_path / "errors.log.1").read_text() == "first\nfirst\n"
    assert (tmp_path / "errors.log").read_text() == "second\nsecond\n"


def test_a_second_run_changes_nothing(logs, tmp_path):
    logs.app.error("first")
    logs.safety_logger.log_incident("bullying", "child", "text", "major")
    logs.delete_old_logs(30)
    before = sorted(p.name for p in tmp_path.iterdir())
    logs.delete_old_logs(30)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_other_files_in_the_folder_stay(logs, tmp_path):
    other = tmp_path / "gpu_watchdog.log"
    other.write_text("x")
    _age(other, 400)
    logs.delete_old_logs(30)
    assert other.exists()


def test_a_file_that_cannot_be_deleted_is_reported(logs, tmp_path, monkeypatch):
    old = tmp_path / "snflwr.log.3"
    old.write_text("old")
    _age(old, 40)

    def refuse(self, missing_ok=False):
        raise PermissionError(f"not yours: {self.name}")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(OSError, match="not yours"):
        logs.delete_old_logs(30)


def test_the_real_process_covers_all_its_files():
    from utils.logger import logger_manager

    names = {Path(h.baseFilename).name for h in logger_manager.file_handlers}
    assert names == {"snflwr.log", "snflwr.json.log", "errors.log"}
