"""Unit tests for the Open WebUI Postgres backup/restore (mocked pg_dump/pg_restore)."""
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest


@pytest.fixture(autouse=True)
def _without_key_backup(monkeypatch):
    """The locked key copy has its own tests, in test_key_backup.py."""
    monkeypatch.setenv("KEY_BACKUP_ENABLED", "false")


@pytest.fixture
def backup_obj(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path))
    monkeypatch.setenv("OWUI_PG_BACKUP_ENABLED", "true")
    monkeypatch.setenv("OWUI_DB_PASSWORD", "owui-secret")
    monkeypatch.setenv("COMPRESS_BACKUPS", "false")
    from scripts.backup_database import DatabaseBackup
    return DatabaseBackup()


def test_owui_pg_backup_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path))
    monkeypatch.delenv("OWUI_PG_BACKUP_ENABLED", raising=False)
    from scripts.backup_database import DatabaseBackup
    assert DatabaseBackup().owui_pg_backup_enabled is False


def test_backup_postgresql_defaults_unchanged(backup_obj):
    """No-arg call must still target the snflwr DB and name the file snflwr_postgres_*."""
    captured = {}

    def fake_run(cmd, **kwargs):
        if cmd[0] == "pg_restore":  # the read-back check
            return MagicMock(returncode=0, stderr="")
        captured["cmd"] = cmd
        Path(cmd[cmd.index("-f") + 1]).write_text("dump")
        return MagicMock(returncode=0, stderr="")

    with patch("scripts.backup_database.subprocess.run", side_effect=fake_run):
        ok, result = backup_obj.backup_postgresql()
    assert ok is True
    assert "snflwr_postgres_" in result
    # Defaults must still target the primary snflwr DB/user, not openwebui.
    from config import system_config
    assert captured["cmd"][captured["cmd"].index("-d") + 1] == system_config.POSTGRES_DB
    assert captured["cmd"][captured["cmd"].index("-U") + 1] == system_config.POSTGRES_USER


def test_backup_postgresql_targets_openwebui_with_owui_creds(backup_obj):
    captured = {}

    def fake_run(cmd, **kwargs):
        if cmd[0] == "pg_restore":  # the read-back check
            return MagicMock(returncode=0, stderr="")
        captured["cmd"] = cmd
        captured["pgpassword"] = kwargs.get("env", {}).get("PGPASSWORD")
        Path(cmd[cmd.index("-f") + 1]).write_text("dump")
        return MagicMock(returncode=0, stderr="")

    with patch("scripts.backup_database.subprocess.run", side_effect=fake_run):
        ok, result = backup_obj.backup_postgresql(
            db_name="openwebui", user="openwebui",
            password="owui-secret", label="owui_postgres")
    assert ok is True
    assert "snflwr_owui_postgres_" in result
    assert captured["cmd"][captured["cmd"].index("-d") + 1] == "openwebui"
    assert captured["cmd"][captured["cmd"].index("-U") + 1] == "openwebui"
    assert captured["pgpassword"] == "owui-secret"


def test_backup_postgresql_fails_closed_on_error(backup_obj):
    with patch("scripts.backup_database.subprocess.run",
               return_value=MagicMock(returncode=1, stderr="boom")):
        ok, result = backup_obj.backup_postgresql(db_name="openwebui", user="openwebui",
                                                  password="x", label="owui_postgres")
    assert ok is False
    assert "boom" in result


def test_restore_postgresql_targets_openwebui(tmp_path, monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["pgpassword"] = kwargs.get("env", {}).get("PGPASSWORD")
        return MagicMock(returncode=0, stderr="")

    dump = tmp_path / "snflwr_owui_postgres_x.sql"
    dump.write_text("dump")
    from scripts.backup_database import restore_postgresql
    with patch("scripts.backup_database.subprocess.run", side_effect=fake_run):
        ok = restore_postgresql(dump, db_name="openwebui", user="openwebui", password="owui-secret")
    assert ok is True
    assert captured["cmd"][0] == "pg_restore"
    assert captured["cmd"][captured["cmd"].index("-d") + 1] == "openwebui"
    assert captured["pgpassword"] == "owui-secret"


# ---------------------------------------------------------------------------
# a failed dump must look like a failure, on disk and in the return value
# ---------------------------------------------------------------------------


def _fake_pg(dump_rc=0, check_rc=0):
    """pg_dump that writes a file whatever its status, as the real one does."""

    def run(cmd, **kwargs):
        if cmd[0] == "pg_restore":
            return MagicMock(returncode=check_rc, stderr="unexpected end of file")
        Path(cmd[cmd.index("-f") + 1]).write_text("half a dump")
        return MagicMock(returncode=dump_rc, stderr="connection lost")

    return run


@pytest.mark.parametrize("compress", [True, False])
def test_failed_pg_dump_leaves_no_file(backup_obj, tmp_path, compress):
    backup_obj.compress_backups = compress
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg(dump_rc=1)):
        ok, reason = backup_obj.backup_postgresql()
    assert not ok and reason == "connection lost"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("compress", [True, False])
def test_unreadable_dump_fails_and_leaves_no_file(backup_obj, tmp_path, compress):
    """pg_dump exiting 0 is not proof: the dump is read back before it counts."""
    backup_obj.compress_backups = compress
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg(check_rc=1)):
        ok, reason = backup_obj.backup_postgresql()
    assert not ok and "unexpected end of file" in reason
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("compress,suffix", [(True, ".sql.gz"), (False, ".sql")])
def test_good_dump_leaves_only_the_final_file(backup_obj, tmp_path, compress, suffix):
    backup_obj.compress_backups = compress
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg()):
        ok, path = backup_obj.backup_postgresql()
    assert ok and path.endswith(suffix)
    assert [str(p) for p in tmp_path.iterdir()] == [path]


def test_dump_and_restore_use_the_apps_tls_mode(backup_obj, tmp_path, monkeypatch):
    from config import system_config
    from scripts.backup_database import restore_postgresql

    monkeypatch.setattr(system_config, "POSTGRES_SSLMODE", "verify-full")
    seen = {}

    def run(cmd, **kwargs):
        if "env" in kwargs:
            seen[cmd[0]] = kwargs["env"]["PGSSLMODE"]
        return _fake_pg()(cmd, **kwargs)

    with patch("scripts.backup_database.subprocess.run", side_effect=run):
        ok, path = backup_obj.backup_postgresql()
        assert ok and restore_postgresql(Path(path))
    assert seen == {"pg_dump": "verify-full", "pg_restore": "verify-full"}


# ---------------------------------------------------------------------------
# the command line
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,expected",
    [
        (
            "snflwr_owui_postgres_20260101_000000.sql",
            {"db_name": "openwebui", "user": "openwebui", "password": "owui-secret"},
        ),
        ("snflwr_postgres_20260101_000000.sql", {}),
    ],
)
def test_cli_restore_targets_the_database_the_dump_came_from(
    backup_obj, tmp_path, monkeypatch, name, expected
):
    """An Open WebUI dump used to be restored into the snflwr database."""
    import scripts.backup_database as bd

    monkeypatch.setattr(bd.system_config, "DATABASE_TYPE", "postgresql")
    dump = tmp_path / name
    dump.write_text("dump")
    monkeypatch.setattr("sys.argv", ["backup_database.py", "restore", "--file", str(dump)])
    with patch.object(bd, "restore_postgresql", return_value=True) as restore:
        with pytest.raises(SystemExit) as exit_info:
            bd.main()
    assert exit_info.value.code == 0
    restore.assert_called_once_with(dump, **expected)


def test_verify_checks_the_newest_dump_not_its_metadata(backup_obj, tmp_path, monkeypatch):
    import scripts.backup_database as bd

    monkeypatch.setattr(bd.system_config, "DATABASE_TYPE", "postgresql")
    for name in ("20260101_000000.sql", "20260102_000000.sql", "20260102_000000.json"):
        (tmp_path / f"snflwr_postgres_{name}").write_text("x")
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg()) as run:
        ok, detail = backup_obj.verify_backup()
    assert ok and "20260102_000000.sql" in detail
    assert run.call_args.args[0][-1] == str(tmp_path / "snflwr_postgres_20260102_000000.sql")


def test_verify_rejects_a_damaged_gzip(backup_obj, tmp_path):
    damaged = tmp_path / "snflwr_postgres_20260101_000000.sql.gz"
    damaged.write_bytes(b"not gzip")
    ok, detail = backup_obj.verify_backup(damaged)
    assert not ok and "could not decompress" in detail


# ---------------------------------------------------------------------------
# run_backup: every kind of failure is reported the same way
# ---------------------------------------------------------------------------


@pytest.fixture
def reported(backup_obj, monkeypatch):
    """A Postgres-backed run whose alert and heartbeat are recorded."""
    from config import system_config

    monkeypatch.setattr(system_config, "DATABASE_TYPE", "postgresql")
    calls = {"alerts": [], "heartbeats": []}
    monkeypatch.setattr(backup_obj, "_alert_operator_failure", calls["alerts"].append)
    monkeypatch.setattr(backup_obj, "_ping_heartbeat", calls["heartbeats"].append)
    return calls


def test_success_pings_and_does_not_alert(backup_obj, reported):
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg()):
        assert backup_obj.run_backup() is True
    assert reported == {"alerts": [], "heartbeats": [True]}


def test_alert_names_the_part_that_failed(backup_obj, reported, monkeypatch):
    """It used to carry the path of the dump that had succeeded."""
    real = backup_obj.backup_postgresql

    def only_owui_fails(**kwargs):
        return (False, "auth failed") if kwargs.get("label") else real()

    monkeypatch.setattr(backup_obj, "backup_postgresql", only_owui_fails)
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg()):
        assert backup_obj.run_backup() is False
    assert reported == {
        "alerts": ["Open WebUI database: auth failed"],
        "heartbeats": [False],
    }


def test_open_webui_is_still_backed_up_when_the_main_dump_fails(
    backup_obj, reported, monkeypatch
):
    labels = []

    def fake(**kwargs):
        labels.append(kwargs.get("label"))
        return (True, "x.sql") if kwargs else (False, "boom")

    monkeypatch.setattr(backup_obj, "backup_postgresql", fake)
    assert backup_obj.run_backup() is False
    assert labels == [None, "owui_postgres"]


def test_unexpected_exception_is_reported(backup_obj, reported, monkeypatch):
    """A full disk while writing metadata used to skip both alert and heartbeat."""

    def disk_full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup_obj, "create_backup_metadata", disk_full)
    with patch("scripts.backup_database.subprocess.run", side_effect=_fake_pg()):
        assert backup_obj.run_backup() is False
    assert "No space left on device" in reported["alerts"][0]
    assert reported["heartbeats"] == [False]


def test_unusable_backup_directory_is_reported(tmp_path, monkeypatch):
    """The constructor used to raise, so nothing was alerted or pinged."""
    import scripts.backup_database as bd

    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setenv("BACKUP_PATH", str(blocker / "backups"))
    backup = bd.DatabaseBackup()
    calls = []
    monkeypatch.setattr(backup, "_alert_operator_failure", calls.append)
    assert backup.run_backup() is False
    assert "cannot be created" in calls[0]


@pytest.mark.parametrize("dump_rc,kept", [(1, True), (0, False)])
def test_expired_backups_outlive_a_failing_database_dump(
    backup_obj, reported, tmp_path, dump_rc, kept
):
    """While dumps fail, an expired backup may be the only one left."""
    import os

    old = tmp_path / "snflwr_postgres_20200101_000000.sql"
    old.write_text("dump")
    os.utime(old, (0, 0))
    with patch(
        "scripts.backup_database.subprocess.run", side_effect=_fake_pg(dump_rc=dump_rc)
    ):
        backup_obj.run_backup()
    assert old.exists() is kept


def test_cleanup_removes_only_stale_partial_dumps(backup_obj, tmp_path):
    import os

    stale = tmp_path / ".snflwr_postgres_20200101_000000.sql.partial"
    fresh = tmp_path / ".snflwr_postgres_20990101_000000.sql.partial.gz"
    for partial in (stale, fresh):
        partial.write_text("half")
    os.utime(stale, (0, 0))
    backup_obj.cleanup_old_backups()
    assert not stale.exists() and fresh.exists()


def test_unsent_alert_is_logged(backup_obj, monkeypatch):
    import core.email_service as es

    monkeypatch.setattr(
        es.email_service, "send_operator_alert", lambda **kw: (False, "SMTP refused")
    )
    with patch("scripts.backup_database.logger") as log:
        backup_obj._alert_operator_failure("x")
    assert "SMTP refused" in log.error.call_args.args[0]
