"""The chat page's data is backed up where it is only in a Docker volume.

`docker` is replaced by a small program that runs the same Python code on a folder, so
that everything but Docker itself is the real thing.
"""

import json
import os
import sqlite3
import stat
import sys
import tarfile
import time
from pathlib import Path

import pytest

from config import system_config
from scripts import backup_database
from storage import chat_page_container
from storage.app_data_backup import AppDataBackupError

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in is a script")

STAND_IN = """#!{python}
import json, os, subprocess, sys
folder, log = {folder!r}, {log!r}
arguments = sys.argv[1:]
with open(log, "a") as f:
    f.write(json.dumps(arguments) + "\\n")
if arguments[:2] == ["container", "inspect"]:
    if arguments[2] != "open-webui":
        sys.exit("Error: No such container: " + arguments[2])
    running = os.path.exists(folder + ".running")
    print(json.dumps([{{"Image": "sha256:abc", "State": {{"Running": running}}}}]))
    sys.exit(0)
at = arguments.index("-c")
script, data = arguments[at + 1], arguments[at + 2]
assert data == "/app/backend/data"
sys.exit(subprocess.run([sys.executable, "-c", script, folder, *arguments[at + 3:]]).returncode)
"""


@pytest.fixture
def page(tmp_path, monkeypatch):
    """The volume of a running chat page, whose last chat is still in the -wal file."""
    folder = tmp_path / "volume"
    (folder / "uploads").mkdir(parents=True)
    (folder / "uploads" / "essay.txt").write_text("my essay")
    os.symlink("/etc/passwd", folder / "uploads" / "link")
    database = sqlite3.connect(folder / "webui.db")
    database.execute("PRAGMA journal_mode = WAL")
    database.execute("CREATE TABLE chat (id TEXT)")
    database.execute("INSERT INTO chat VALUES ('first')")
    database.commit()

    programs = tmp_path / "bin"
    programs.mkdir()
    docker = programs / "docker"
    log = tmp_path / "docker.log"
    docker.write_text(
        STAND_IN.format(python=sys.executable, folder=str(folder), log=str(log))
    )
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}")
    for name in ("OWUI_DATA_PATH", "OWUI_BACKUP_ENABLED", "OWUI_PG_BACKUP_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OWUI_CONTAINER", "open-webui")
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path / "backups"))
    yield folder
    database.close()


def chats(database: Path) -> list:
    connection = sqlite3.connect(database)
    try:
        return [row[0] for row in connection.execute("SELECT id FROM chat ORDER BY id")]
    finally:
        connection.close()


def saved(tmp_path: Path, kind: str) -> Path:
    (found,) = (tmp_path / "backups").glob(f"snflwr_{kind}_*")
    return found


def test_a_page_in_use_is_saved_sealed_and_put_back(page, tmp_path):
    manager = backup_database.DatabaseBackup()
    results = manager.backup_open_webui()
    assert {kind: ok for kind, (ok, _) in results.items()} == {
        "webui": True,
        "uploads": True,
    }, results
    backups = tmp_path / "backups"
    for file in backups.iterdir():
        assert b"my essay" not in file.read_bytes() and file.suffix == ".sealed"
        assert not file.name.startswith("."), "a readable copy was left behind"

    # What happens to it afterwards is undone by a restore, and kept.
    webui, uploads = saved(tmp_path, "webui"), saved(tmp_path, "uploads")
    with sqlite3.connect(page / "webui.db") as database:
        database.execute("INSERT INTO chat VALUES ('second')")
    database.close()
    (page / "uploads" / "essay.txt").write_text("spoiled")
    (page / "uploads" / "later.txt").write_text("later")
    assert backup_database.restore_file(manager, webui)
    assert backup_database.restore_file(manager, uploads)
    assert chats(page / "webui.db") == ["first"]
    assert sorted(p.name for p in (page / "uploads").iterdir()) == ["essay.txt"]
    assert (page / "uploads" / "essay.txt").read_text() == "my essay"
    assert not list(page.glob(".snflwr*"))
    assert len(list(backups.glob("snflwr_replaced_*"))) == 2


def test_nothing_is_replaced_under_a_running_page(page, tmp_path, caplog):
    manager = backup_database.DatabaseBackup()
    manager.backup_open_webui()
    Path(f"{page}.running").touch()
    before = (page / "webui.db").read_bytes()
    assert not backup_database.restore_file(manager, saved(tmp_path, "webui"))
    assert "docker stop open-webui" in caplog.text
    assert (page / "webui.db").read_bytes() == before


def test_a_page_that_cannot_be_reached_fails_the_run(page, monkeypatch):
    monkeypatch.setenv("OWUI_CONTAINER", "gone")
    results = backup_database.DatabaseBackup().backup_open_webui()
    assert results["webui"][0] is False and results["uploads"][0] is False
    assert "No such container" in results["webui"][1]


def test_no_docker_at_all(page, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    ok, reason = backup_database.DatabaseBackup().backup_open_webui()["webui"]
    assert not ok and "docker was not found" in reason


def test_a_damaged_database_is_reported_and_leaves_nothing(page, tmp_path):
    for file in page.glob("webui.db*"):
        file.unlink()
    (page / "webui.db").write_bytes(b"not a database at all" * 100)
    ok, reason = backup_database.DatabaseBackup().backup_open_webui()["webui"]
    assert not ok and "file is not a database" in reason
    assert list((tmp_path / "backups").iterdir()) == []


def test_a_copy_that_hangs_ends(page, monkeypatch, tmp_path):
    monkeypatch.setattr(chat_page_container, "_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(chat_page_container, "_SAVE", "import time; time.sleep(4)")
    began = time.monotonic()
    with pytest.raises(AppDataBackupError, match="too long"):
        chat_page_container.fetch("open-webui", tmp_path)
    assert time.monotonic() - began < 10


def test_a_transfer_that_breaks_off_changes_nothing(page, tmp_path, monkeypatch):
    new = tmp_path / "new"
    new.mkdir()
    (new / "webui.db").write_bytes(b"x" * 100_000)

    def cut(member):
        raise tarfile.TarError("cut")

    monkeypatch.setattr(chat_page_container, "_owned_by_root", cut)
    with pytest.raises(AppDataBackupError):
        chat_page_container.put_back("open-webui", new, "webui.db")
    assert chats(page / "webui.db") == ["first"]


def test_only_a_name_goes_to_docker(page, tmp_path):
    for name in ("--privileged", "a b", "../x"):
        with pytest.raises(AppDataBackupError, match="not the name"):
            chat_page_container.fetch(name, tmp_path)
    assert not (tmp_path / "docker.log").exists()


def test_the_container_gets_no_network_and_no_other_folder(page, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    chat_page_container.fetch("open-webui", target)
    call = json.loads((tmp_path / "docker.log").read_text().splitlines()[-1])
    assert call[:9] == [
        "run", "--rm", "--interactive", "--network", "none",
        "--volumes-from", "open-webui", "--entrypoint", "python",
    ]
    assert sorted(p.name for p in target.rglob("*")) == [
        "essay.txt", "uploads", "webui.db",
    ]


def test_a_named_folder_comes_first(page, monkeypatch, tmp_path):
    monkeypatch.setenv("OWUI_DATA_PATH", str(tmp_path))
    manager = backup_database.DatabaseBackup()
    assert manager.owui_container == "" and manager.owui_backup_enabled is False


def test_what_a_killed_run_left_goes_the_next_day(page, tmp_path):
    manager = backup_database.DatabaseBackup()
    left = tmp_path / "backups" / ".snflwr_chat_page_abc.partial"
    left.mkdir()
    (left / "webui.db").write_text("chats")
    manager.cleanup_old_backups()
    assert left.exists(), "another run may still be using it"
    yesterday = time.time() - 90_000
    os.utime(left, (yesterday, yesterday))
    manager.cleanup_old_backups()
    assert not left.exists()


def test_the_copy_is_private_while_it_exists(page):
    manager = backup_database.DatabaseBackup()
    with manager.chat_page_data() as folder:
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not folder.exists()


def test_an_empty_backup_path_means_the_usual_one(page, monkeypatch):
    monkeypatch.setenv("BACKUP_PATH", "")
    manager = backup_database.DatabaseBackup()
    assert manager.backup_path == Path(system_config.APP_DATA_DIR) / "backups"
