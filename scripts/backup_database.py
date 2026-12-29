#!/usr/bin/env python3
"""
Database Backup Script for snflwr.ai
Supports both SQLite and PostgreSQL databases with automatic rotation
"""

import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, FrozenSet, Iterator, List, Optional, Tuple

# A valid rclone remote target looks like `remote:path/segment`, e.g.
# `b2:snflwr-backups-prod`. We pass it as an argv element (never through a
# shell) but still validate the shape to catch operator typos and reject
# anything with whitespace/shell metacharacters before invoking rclone.
_RCLONE_REMOTE_RE = re.compile(r"^[A-Za-z0-9_-]+:[A-Za-z0-9_./-]*$")

# What a run writes, in the order in which it has to be restored: the encryption key
# comes first because the sealed files open only with it.
_KINDS = (
    "key",
    "sqlite",
    "postgres",
    "owui_postgres",
    "webui",
    "uploads",
    "vault",
)
# Not in snflwr.ai's own database: storage/app_data_backup.py.
_APP_DATA_KINDS = ("webui", "uploads", "vault")
_STAMP_FORMAT = "%Y%m%d_%H%M%S"
_NAME_RE = re.compile(r"^snflwr_(?P<kind>[a-z_]+)_(?P<stamp>\d{8}_\d{6})\.")
_SEALED_SUFFIX = ".sealed"

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import system_config
from utils.logger import get_logger

logger = get_logger(__name__)


def _libpq_env(password: Optional[str] = None) -> dict:
    """Environment for pg_dump/pg_restore: the app's own password and TLS mode.

    Without PGSSLMODE libpq falls back to "prefer", which silently sends the whole
    database in clear text when the server offers no TLS, even where the app
    itself is configured to refuse such a connection.
    """
    env = os.environ.copy()
    env["PGPASSWORD"] = (
        password if password is not None else system_config.POSTGRES_PASSWORD
    )
    env["PGSSLMODE"] = system_config.POSTGRES_SSLMODE
    return env


def _check_postgres_archive(archive: Path) -> Tuple[bool, str]:
    """Read a pg_dump custom-format archive end to end without a server.

    `pg_restore --file=/dev/null` decompresses every data block, so it catches a
    truncated or corrupt dump that a table-of-contents listing would accept.
    """
    try:
        result = subprocess.run(
            ["pg_restore", "--file=/dev/null", str(archive)],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except FileNotFoundError:
        return False, "pg_restore not found"
    except subprocess.TimeoutExpired:
        return False, "reading the dump back timed out after 5 minutes"
    if result.returncode != 0:
        return False, f"dump cannot be read back: {result.stderr.strip()}"
    return True, "OK — every block of the dump is readable"


class DatabaseBackup:
    """Handle database backups with rotation"""

    def __init__(self):
        # Backup configuration from environment or defaults
        self.backup_enabled = os.getenv("BACKUP_ENABLED", "true").lower() == "true"
        self.backup_path = Path(
            os.getenv("BACKUP_PATH", "").strip()
            or system_config.APP_DATA_DIR / "backups"
        )
        self.backup_retention_days = int(os.getenv("BACKUP_RETENTION_DAYS", "30"))
        self.compress_backups = os.getenv("COMPRESS_BACKUPS", "true").lower() == "true"

        # Off-host (remote) backup configuration. Local backups protect
        # against rm -rf / corruption but not host failure; when enabled, the
        # backup is pushed to an rclone remote and the run fails closed if the
        # copy cannot be made (see DR_RUNBOOK.md "Off-host destination").
        self.offhost_enabled = (
            os.getenv("OFFHOST_BACKUP_ENABLED", "false").lower() == "true"
        )
        self.rclone_remote = os.getenv("RCLONE_REMOTE", "").strip()
        self.rclone_config = os.getenv("RCLONE_CONFIG", "").strip()
        offhost_retention = os.getenv("OFFHOST_RETENTION_DAYS", "").strip()
        self.offhost_retention_days = (
            int(offhost_retention) if offhost_retention else self.backup_retention_days
        )

        # Open WebUI keeps chat logins and saved chats in its own database, webui.db
        # in its data folder, unless it uses Postgres (below). The folder is mounted
        # read-only at OWUI_DATA_PATH. Fail-closed when enabled: a run that cannot
        # save it is reported as failed.
        self.owui_backup_enabled = (
            os.getenv("OWUI_BACKUP_ENABLED", "false").lower() == "true"
        )
        self.owui_data_path = Path(
            os.getenv("OWUI_DATA_PATH", "").strip() or "/open-webui-data"
        )
        # Installs started with start_snflwr have that folder in a Docker volume that
        # is mounted nowhere else. The start scripts name the container instead.
        self.owui_container = ""
        self.use_chat_container(os.getenv("OWUI_CONTAINER", "").strip())

        # Open WebUI relational data on Postgres (enterprise tier). When OWUI is
        # moved off SQLite onto the dedicated `openwebui` database, that data is
        # NOT in snflwr_db. This dumps the openwebui DB so it stays in DR. Opt-in,
        # fail-closed (same contract as OWUI_BACKUP_ENABLED).
        self.owui_pg_backup_enabled = (
            os.getenv("OWUI_PG_BACKUP_ENABLED", "false").lower() == "true"
        )
        self.owui_db_name = os.getenv("OWUI_DB_NAME", "openwebui").strip()
        self.owui_db_user = os.getenv("OWUI_DB_USER", "openwebui").strip()
        self.owui_db_password = os.getenv("OWUI_DB_PASSWORD", "")

        # The key that decrypts names, emails and chats is not in the database, so a
        # backup without it cannot be read on a new server. A copy locked with
        # MASTER_KEY_PASSPHRASE goes with every backup, and a run that cannot make
        # one fails after everything else is saved. Turn this off only when the key
        # is kept somewhere else.
        self.key_backup_enabled = (
            os.getenv("KEY_BACKUP_ENABLED", "true").lower() == "true"
        )

        # Heartbeat / dead-man's-switch. A scheduled backup that silently stops
        # running is a backup that didn't happen. When set, a successful run
        # pings this URL and a failed run pings <URL>/fail, so an external
        # monitor (e.g. healthchecks.io) alarms if no success arrives in time.
        self.heartbeat_url = os.getenv("BACKUP_HEARTBEAT_URL", "").strip()

        # All files of one run carry the same time, so that they can be found and
        # restored together.
        self._run_stamp: Optional[str] = None
        self._sealing_key: Optional[str] = None

        # Create backup directory. A failure here (read-only root, a volume owned
        # by another user) must not raise: an exception from the constructor would
        # skip the alert and heartbeat in run_backup(), which reports it instead.
        self._backup_path_error: Optional[str] = None
        try:
            self.backup_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._backup_path_error = (
                f"backup directory {self.backup_path} cannot be created: {exc}"
            )
            logger.error(self._backup_path_error)

        logger.info("Backup configuration:")
        logger.info(f"  Enabled: {self.backup_enabled}")
        logger.info(f"  Path: {self.backup_path}")
        logger.info(f"  Retention: {self.backup_retention_days} days")
        logger.info(f"  Compression: {self.compress_backups}")
        logger.info(f"  Off-host enabled: {self.offhost_enabled}")
        if self.offhost_enabled:
            logger.info(f"  Off-host remote: {self.rclone_remote or '(unset!)'}")
            logger.info(f"  Off-host retention: {self.offhost_retention_days} days")
        logger.info(f"  Open WebUI backup: {self.owui_backup_enabled}")
        if self.owui_backup_enabled:
            logger.info(f"  Open WebUI data: {self.owui_data_path}")
        logger.info(f"  Open WebUI Postgres backup: {self.owui_pg_backup_enabled}")

    def use_chat_container(self, name: str) -> None:
        """Save Open WebUI's data from its container, unless its folder is named."""
        if name and not os.getenv("OWUI_DATA_PATH", "").strip():
            self.owui_container = name
            if not os.getenv("OWUI_BACKUP_ENABLED", "").strip():
                self.owui_backup_enabled = True

    @contextmanager
    def chat_page_data(self) -> Iterator[Path]:
        """Open WebUI's data folder, or a copy of it that is deleted afterwards."""
        if not self.owui_container:
            yield self.owui_data_path
            return
        from storage.chat_page_container import fetch

        # Next to the backups, because the uploads may not fit in a small /tmp. One that
        # a killed run left behind goes with the other unfinished files.
        with tempfile.TemporaryDirectory(
            dir=self.backup_path, prefix=".snflwr_chat_page_", suffix=".partial"
        ) as folder:
            fetch(self.owui_container, Path(folder))
            yield Path(folder)

    def _stamp(self) -> str:
        return self._run_stamp or datetime.now(timezone.utc).strftime(_STAMP_FORMAT)

    def _key_for_sealing(self) -> str:
        """The key that sealed backup files are encrypted with, checked once a run."""
        if self._sealing_key is None:
            from storage.app_data_backup import sealing_key

            self._sealing_key = sealing_key()
        return self._sealing_key

    def backup_sqlite(self) -> tuple[bool, str]:
        """Backup SQLite database"""
        timestamp = self._stamp()
        backup_file = self.backup_path / f"snflwr_sqlite_{timestamp}.db"
        partial = self.backup_path / f".{backup_file.name}.partial"
        try:
            logger.info(f"Creating SQLite backup: {backup_file}")

            db_path = system_config.DB_PATH

            if not db_path.exists():
                logger.error(f"Database file not found: {db_path}")
                return False, "Database file not found"

            self._copy_live_sqlite(db_path, partial)
            partial.replace(backup_file)

            # Compress if enabled
            if self.compress_backups:
                compressed_file = Path(str(backup_file) + ".gz")
                with open(backup_file, "rb") as f_in:
                    with gzip.open(compressed_file, "wb") as f_out:
                        shutil.copyfileobj(f_in, f_out)

                # Remove uncompressed backup
                backup_file.unlink()
                backup_file = compressed_file
                logger.info(f"Compressed backup created: {compressed_file}")

            # Get backup size
            size_mb = backup_file.stat().st_size / (1024 * 1024)
            logger.info(
                f"[OK] SQLite backup completed: {backup_file} ({size_mb:.2f} MB)"
            )

            return True, str(backup_file)

        except Exception as e:
            logger.exception(f"SQLite backup failed: {e}")
            return False, str(e)
        finally:
            for leftover in ("", "-wal", "-shm"):
                Path(f"{partial}{leftover}").unlink(missing_ok=True)

    @staticmethod
    def _copy_live_sqlite(source: Path, destination: Path) -> None:
        """Copy a database that is in use, with SQLite's own backup call.

        Copying the file misses what is still in the -wal file whenever that cannot
        be emptied first, and it can catch the file halfway through a write.
        """
        from storage.db_adapters import SQLiteAdapter
        from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

        adapter = (
            EncryptedSQLiteAdapter
            if system_config.DB_ENCRYPTION_ENABLED
            else SQLiteAdapter
        )
        os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        reader, writer = adapter(db_path=source), adapter(db_path=destination)
        try:
            writer.connect()
            reader.connect().backup(writer.connection)
            result = tuple(writer.connection.execute("PRAGMA quick_check").fetchone())[
                0
            ]
            if result != "ok":
                raise RuntimeError(f"{source.name} is damaged: {result}")
        finally:
            writer.close()
            reader.close()

    @staticmethod
    def _validate_postgres_param(param: str, param_name: str) -> str:
        """
        Validate PostgreSQL connection parameters to prevent command injection

        Args:
            param: Parameter value to validate
            param_name: Name of parameter (for error messages)

        Returns:
            The validated parameter

        Raises:
            ValueError: If parameter contains invalid characters
        """
        import re

        # Only allow alphanumeric, dots, hyphens, underscores
        if not re.match(r"^[a-zA-Z0-9._-]+$", param):
            raise ValueError(
                f"Invalid {param_name}: contains disallowed characters. "
                f"Only alphanumeric, dots, hyphens, and underscores are allowed."
            )
        return param

    def backup_postgresql(
        self,
        db_name: str = None,
        user: str = None,
        password: str = None,
        label: str = "postgres",
        seal: bool = False,
    ) -> tuple[bool, str]:
        """Backup a PostgreSQL database using pg_dump.

        Defaults to the primary snflwr database; pass db_name/user/password/label
        to back up another database in the same cluster (e.g. Open WebUI's
        'openwebui'). `label` sets the artifact prefix: snflwr_<label>_<ts>.sql.
        `seal` encrypts the file, for databases that hold readable personal data.

        The dump is written under a ".partial" name, read back in full, and only
        then renamed, so a file named snflwr_* is always a complete dump. pg_dump
        leaves its half-written output behind when it fails, and that file would
        otherwise be listed, retained and restored as if it were a backup.
        """
        timestamp = self._stamp()
        backup_file = self.backup_path / f"snflwr_{label}_{timestamp}.sql"
        dump_file = self.backup_path / f".snflwr_{label}_{timestamp}.sql.partial"
        gzip_file = Path(f"{dump_file}.gz")
        sealed_file = Path(f"{dump_file}{_SEALED_SUFFIX}")
        try:
            sealing_key = self._key_for_sealing() if seal else None

            # Validate all PostgreSQL parameters to prevent command injection
            host = self._validate_postgres_param(
                system_config.POSTGRES_HOST, "POSTGRES_HOST"
            )
            user = self._validate_postgres_param(
                user or system_config.POSTGRES_USER, "POSTGRES_USER"
            )
            database = self._validate_postgres_param(
                db_name or system_config.POSTGRES_DB, "POSTGRES_DB"
            )

            logger.info(f"Creating PostgreSQL backup of '{database}': {backup_file}")

            # Build pg_dump command with validated parameters
            cmd = [
                "pg_dump",
                "-h",
                host,
                "-p",
                str(system_config.POSTGRES_PORT),  # Port is int, already safe
                "-U",
                user,
                "-d",
                database,
                "-F",
                "c",  # Custom format (compressed)
                "-f",
                str(dump_file),
            ]

            # Run pg_dump
            result = subprocess.run(
                cmd,
                env=_libpq_env(password),
                capture_output=True,
                text=True,
                timeout=300,  # 5 minute timeout
            )

            if result.returncode != 0:
                logger.error(f"pg_dump failed: {result.stderr}")
                return False, result.stderr.strip() or (
                    f"pg_dump exited with status {result.returncode}"
                )

            readable, detail = _check_postgres_archive(dump_file)
            if not readable:
                logger.error(f"PostgreSQL backup is not restorable: {detail}")
                return False, detail

            if sealing_key:
                from storage.sealed_file import SealedWriter, check_sealed_file

                sealed_file.unlink(missing_ok=True)
                with SealedWriter(sealed_file, sealing_key) as out:
                    with open(dump_file, "rb") as dump:
                        shutil.copyfileobj(dump, out)
                check_sealed_file(sealed_file, sealing_key)
                backup_file = Path(f"{backup_file}{_SEALED_SUFFIX}")
                sealed_file.replace(backup_file)
            # Additional gzip compression if enabled
            elif self.compress_backups:
                backup_file = Path(f"{backup_file}.gz")
                with open(dump_file, "rb") as f_in:
                    with gzip.open(gzip_file, "wb") as f_out:
                        shutil.copyfileobj(f_in, f_out)
                gzip_file.replace(backup_file)
                logger.info(f"Additional compression applied: {backup_file}")
            else:
                dump_file.replace(backup_file)

            # Get backup size
            size_mb = backup_file.stat().st_size / (1024 * 1024)
            logger.info(
                f"[OK] PostgreSQL backup completed: {backup_file} ({size_mb:.2f} MB)"
            )

            return True, str(backup_file)

        except subprocess.TimeoutExpired:
            logger.error("PostgreSQL backup timed out after 5 minutes")
            return False, "Backup timeout"
        except FileNotFoundError:
            logger.error("pg_dump command not found. Install PostgreSQL client tools.")
            return False, "pg_dump not found"
        except Exception as e:
            logger.exception(f"PostgreSQL backup failed: {e}")
            return False, str(e)
        finally:
            dump_file.unlink(missing_ok=True)
            gzip_file.unlink(missing_ok=True)
            sealed_file.unlink(missing_ok=True)

    def _save_app_data(self, kind: str, source: Path) -> Optional[tuple]:
        """Save webui.db or a folder: (ok, path/reason), or None for an empty folder."""
        from storage.app_data_backup import (
            AppDataBackupError,
            backup_chat_database,
            backup_folder,
            has_files,
        )

        stem = self.backup_path / f"snflwr_{kind}_{self._stamp()}"
        try:
            if kind == "webui":
                saved = backup_chat_database(source, stem, self._key_for_sealing)
            elif has_files(source):
                saved = backup_folder(source, stem, self._key_for_sealing)
            else:
                return None
        except (AppDataBackupError, OSError) as exc:
            return False, str(exc)
        except Exception as exc:  # the rest of the run must still be saved
            logger.exception(f"Saving {source} failed: {exc}")
            return False, str(exc)
        logger.info(f"[OK] Saved {source}: {saved}")
        return True, str(saved)

    def backup_open_webui(self) -> Dict[str, tuple]:
        """Save Open WebUI's data folder: {kind: (ok, path/reason)}.

        That is webui.db, with the chat logins and saved chats, and the uploaded
        files. The search index beside them is left out: Open WebUI rebuilds it from
        the files (Admin Settings > Documents > Reindex).
        """
        from storage.app_data_backup import AppDataBackupError

        try:
            with self.chat_page_data() as folder:
                return self._save_chat_page(folder)
        except (AppDataBackupError, OSError) as exc:
            return {"webui": (False, str(exc)), "uploads": (False, str(exc))}

    def _save_chat_page(self, folder: Path) -> Dict[str, tuple]:
        if not folder.is_dir():
            return {
                "webui": (
                    False,
                    f"{folder} does not exist. Mount Open WebUI's data "
                    "folder there or set OWUI_DATA_PATH to it",
                )
            }
        results = {}
        # On Postgres a webui.db is only what the move to it left behind.
        if not self.owui_pg_backup_enabled:
            results["webui"] = self._save_app_data("webui", folder / "webui.db")
        uploads = folder / "uploads"
        if uploads.is_dir():
            results["uploads"] = self._save_app_data("uploads", uploads)
        return {kind: result for kind, result in results.items() if result}

    def backup_study_vault(self) -> Optional[tuple]:
        """Save the Study Vault's notes: (ok, path/reason), or None without any."""
        from core.study_vault import StudyVault

        vault = StudyVault()
        if vault.root_dir.is_dir():
            return self._save_app_data("vault", vault.root_dir)
        if vault.enabled and os.getenv("VAULT_PATH", "").strip():
            return False, f"VAULT_PATH is {vault.root_dir}, which does not exist here"
        return None

    def backup_encryption_key(self) -> tuple[bool, str]:
        """Save a passphrase-locked copy of the master key. Returns (ok, path/reason)."""
        key_file = self.backup_path / f"snflwr_key_{self._stamp()}.locked"
        try:
            # The import itself loads the key, and fails when it cannot be opened.
            from storage.key_backup import write_locked_key

            write_locked_key(key_file)
        except Exception as exc:
            return False, str(exc)
        logger.info(f"[OK] Locked encryption key saved: {key_file}")
        return True, str(key_file)

    def _rclone_cmd(self, *args: str) -> list:
        """Build an rclone argv list, injecting --config when configured.

        Returned as a list and run without a shell, so remote/path values are
        never interpreted by a shell."""
        cmd = ["rclone", *args]
        if self.rclone_config:
            cmd += ["--config", self.rclone_config]
        return cmd

    def _offhost_preflight(self) -> tuple[bool, str]:
        """Validate that an off-host copy can be attempted. Returns
        (ok, message); ok=False means fail closed without invoking rclone."""
        if not self.rclone_remote:
            return False, "OFFHOST_BACKUP_ENABLED is set but RCLONE_REMOTE is empty"
        if not _RCLONE_REMOTE_RE.match(self.rclone_remote):
            return False, (
                f"RCLONE_REMOTE is malformed: {self.rclone_remote!r} "
                "(expected form 'remote:path', e.g. 'b2:snflwr-backups-prod')"
            )
        if shutil.which("rclone") is None:
            return False, (
                "rclone binary not found on PATH; install rclone or disable "
                "OFFHOST_BACKUP_ENABLED"
            )
        return True, ""

    def upload_offhost(self, *files: str) -> tuple[bool, str]:
        """Copy one or more backup artifacts to the configured rclone remote.

        Fail-closed: any preflight failure or non-zero rclone exit returns
        (False, reason). A backup nobody has copied off-box is a backup that
        didn't happen."""
        ok, reason = self._offhost_preflight()
        if not ok:
            logger.error(f"Off-host upload aborted: {reason}")
            return False, reason

        for f in files:
            if not f or not Path(f).exists():
                continue
            cmd = self._rclone_cmd("copy", f, self.rclone_remote)
            logger.info(f"Off-host copy: {f} -> {self.rclone_remote}")
            try:
                result = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=600
                )
            except subprocess.TimeoutExpired:
                msg = f"rclone copy timed out for {f}"
                logger.error(msg)
                return False, msg
            except FileNotFoundError:
                msg = "rclone binary not found when invoking copy"
                logger.error(msg)
                return False, msg
            if result.returncode != 0:
                msg = (
                    result.stderr.strip()
                    or f"rclone copy failed (exit {result.returncode})"
                )
                logger.error(f"Off-host copy failed for {f}: {msg}")
                return False, msg

        logger.info(f"[OK] Off-host copy completed to {self.rclone_remote}")
        return True, "uploaded"

    def prune_offhost(self, keep: FrozenSet[str] = frozenset()) -> tuple[bool, str]:
        """Delete remote backups older than the off-host retention window, except
        those named in `keep`.

        Best-effort: a prune failure is logged but does not fail the backup,
        mirroring local cleanup_old_backups()."""
        ok, reason = self._offhost_preflight()
        if not ok:
            logger.warning(f"Off-host prune skipped: {reason}")
            return False, reason

        min_age = f"{self.offhost_retention_days}d"
        excludes = [arg for name in sorted(keep) for arg in ("--exclude", name)]
        cmd = self._rclone_cmd(
            "delete", self.rclone_remote, "--min-age", min_age, *excludes
        )
        logger.info(
            f"Off-host prune: deleting on {self.rclone_remote} older than {min_age}"
        )
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.warning(f"Off-host prune error (ignored): {e}")
            return False, str(e)
        if result.returncode != 0:
            msg = (
                result.stderr.strip()
                or f"rclone delete failed (exit {result.returncode})"
            )
            logger.warning(f"Off-host prune failed (ignored): {msg}")
            return False, msg
        return True, "pruned"

    def pull_offhost(self, filename: str) -> tuple[bool, str]:
        """Pull a single named backup artifact FROM the remote into BACKUP_PATH.

        This is the disaster path: when the host is lost, local backups are
        gone, so a restore must fetch from off-host first. Returns
        (ok, local_path_or_reason)."""
        ok, reason = self._offhost_preflight()
        if not ok:
            logger.error(f"Off-host pull aborted: {reason}")
            return False, reason

        # rclone copy treats the source as a file when it has no trailing
        # slash; it lands in the destination directory under the same name.
        remote_src = f"{self.rclone_remote}/{filename}"
        cmd = self._rclone_cmd("copy", remote_src, str(self.backup_path))
        logger.info(f"Off-host pull: {remote_src} -> {self.backup_path}")
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.error(f"Off-host pull error: {e}")
            return False, str(e)
        if result.returncode != 0:
            msg = (
                result.stderr.strip()
                or f"rclone copy failed (exit {result.returncode})"
            )
            logger.error(f"Off-host pull failed: {msg}")
            return False, msg

        local_path = str(self.backup_path / filename)
        logger.info(f"[OK] Off-host pull completed: {local_path}")
        return True, local_path

    def pull_offhost_run(self, stamp: str) -> tuple[bool, str]:
        """Pull every file that one backup run saved. Returns (ok, folder_or_reason)."""
        ok, reason = self._offhost_preflight()
        if ok and not re.fullmatch(r"\d{8}_\d{6}", stamp):
            ok, reason = False, f"not the time of a backup run: {stamp}"
        if not ok:
            logger.error(f"Off-host pull aborted: {reason}")
            return False, reason

        cmd = self._rclone_cmd(
            "copy",
            self.rclone_remote,
            str(self.backup_path),
            "--include",
            f"snflwr_*_{stamp}.*",
        )
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.error(f"Off-host pull error: {e}")
            return False, str(e)
        if result.returncode != 0:
            msg = (
                result.stderr.strip()
                or f"rclone copy failed (exit {result.returncode})"
            )
            logger.error(f"Off-host pull failed: {msg}")
            return False, msg
        # rclone reports success when nothing matched.
        pulled = sorted(p.name for p in self.backup_path.glob(f"snflwr_*_{stamp}.*"))
        if not pulled:
            return False, f"nothing from {stamp} on {self.rclone_remote}"
        logger.info(f"[OK] Off-host pull completed: {', '.join(pulled)}")
        return True, str(self.backup_path)

    def _ping_heartbeat(self, success: bool) -> None:
        """Best-effort heartbeat ping. Never raises — a monitoring outage must
        not affect the backup result."""
        if not self.heartbeat_url:
            return
        if not self.heartbeat_url.lower().startswith(("http://", "https://")):
            logger.warning(
                f"BACKUP_HEARTBEAT_URL is not http(s); ignoring: {self.heartbeat_url!r}"
            )
            return

        url = self.heartbeat_url if success else f"{self.heartbeat_url}/fail"
        try:
            with urllib.request.urlopen(
                url, timeout=10
            ) as resp:  # noqa: S310 (scheme validated above)
                resp.read()
            logger.info(f"Heartbeat pinged ({'success' if success else 'fail'})")
        except Exception as e:  # noqa: BLE001 — heartbeat is best-effort
            logger.warning(f"Heartbeat ping failed (ignored): {e}")

    def _last_of_kinds(self, kinds) -> FrozenSet[str]:
        """The newest backup of each of these kinds, with its metadata.

        While one kind cannot be saved, its newest backup may be the only one left,
        so it must not expire. All other kinds do: they hold data of children who
        have since been deleted.
        """
        names = set()
        for kind in kinds:
            saved = self._newest_first(f"snflwr_{kind}_[0-9]*")
            if saved:
                names.add(saved[0].name)
                names.add(saved[0].with_suffix(".json").name)
        return frozenset(names)

    def cleanup_old_backups(self, keep: FrozenSet[str] = frozenset()):
        """Remove backups older than retention period, except those named in `keep`"""
        logger.info(f"Cleaning up backups older than {self.backup_retention_days} days")

        cutoff_date = datetime.now(timezone.utc) - timedelta(
            days=self.backup_retention_days
        )
        removed_count = 0
        removed_size = 0

        # Unfinished dumps left by a run that was killed outright. Same-day ones
        # are kept because another run may still be writing them.
        stale_before = datetime.now(timezone.utc).timestamp() - 86400
        for partial in self.backup_path.glob(".snflwr_*.partial*"):
            if partial.stat().st_mtime < stale_before:
                logger.warning(f"Removing unfinished backup: {partial.name}")
                if partial.is_dir():
                    shutil.rmtree(partial, ignore_errors=True)
                else:
                    partial.unlink(missing_ok=True)

        # A restore sets the replaced database aside next to the live one.
        set_aside = system_config.DB_PATH.with_suffix(".db.pre-restore")
        for backup_file in (
            *self.backup_path.glob("snflwr_*"),
            *set_aside.parent.glob(f"{set_aside.name}*"),
        ):
            if backup_file.is_file() and backup_file.name not in keep:
                file_time = datetime.fromtimestamp(
                    backup_file.stat().st_mtime, tz=timezone.utc
                )

                if file_time < cutoff_date:
                    size = backup_file.stat().st_size
                    logger.info(f"Removing old backup: {backup_file.name}")
                    backup_file.unlink()
                    removed_count += 1
                    removed_size += size

        if removed_count > 0:
            size_mb = removed_size / (1024 * 1024)
            logger.info(
                f"[OK] Removed {removed_count} old backups ({size_mb:.2f} MB freed)"
            )
        else:
            logger.info("No old backups to remove")

    def list_backups(self):
        """List all available backups"""
        logger.info("Available backups:")

        backups = sorted(self.backup_path.glob("snflwr_*"), reverse=True)

        if not backups:
            logger.info("  No backups found")
            return

        for backup_file in backups:
            size_mb = backup_file.stat().st_size / (1024 * 1024)
            mtime = datetime.fromtimestamp(backup_file.stat().st_mtime)
            logger.info(
                f"  {backup_file.name} ({size_mb:.2f} MB) - {mtime.strftime('%Y-%m-%d %H:%M:%S')}"
            )

    def create_backup_metadata(self, backup_file: str, success: bool):
        """Create metadata file for backup"""
        metadata = {
            "backup_file": backup_file,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "database_type": system_config.DATABASE_TYPE,
            "success": success,
            "retention_days": self.backup_retention_days,
            "compressed": self.compress_backups,
        }

        metadata_file = Path(backup_file).with_suffix(".json")
        with open(metadata_file, "w") as f:
            json.dump(metadata, f, indent=2)

        logger.info(f"Metadata saved: {metadata_file}")

    def _alert_operator_failure(self, detail: str) -> None:
        """Best-effort operator alert when a backup fails or fails verification —
        so a broken backup is NEVER silent, even without BACKUP_HEARTBEAT_URL set
        (the heartbeat is opt-in; this is the always-on fallback)."""
        try:
            from core.email_service import email_service

            outcome = email_service.send_operator_alert(
                subject="snflwr.ai database backup FAILED",
                description=(
                    f"A scheduled database backup failed: {detail}. The last "
                    "successful off-host backup may now be stale — investigate "
                    "immediately, child data may be unprotected against loss."
                ),
            )
            if outcome and not outcome[0]:
                logger.error(f"Backup failure alert was not sent: {outcome[1]}")
        except Exception as exc:  # never let alerting raise from a backup run
            logger.error(
                "Operator alert for backup failure failed (non-fatal): %s", exc
            )

    def verify_backup(self, backup_file=None) -> tuple[bool, str]:
        """Check that a backup can be read back. Returns (ok, detail).

        A PostgreSQL dump is read end to end with pg_restore; an SQLite backup
        is opened as described below; anything else is decrypted and read in full.
        With no file given, the newest backup of the configured database type is
        checked.
        """
        if backup_file is not None and _kind(Path(backup_file)) in _APP_DATA_KINDS:
            from storage.app_data_backup import verify

            return verify(Path(backup_file))
        if backup_file is None:
            is_postgres = system_config.DATABASE_TYPE.lower() == "postgresql"
            if is_postgres:
                dumps = self._newest_first("snflwr_postgres_*.sql*")
                if not dumps:
                    return False, "no PostgreSQL backups found to verify"
                backup_file = dumps[0]
        else:
            is_postgres = ".sql" in Path(backup_file).suffixes
        if is_postgres:
            return self._verify_postgres_backup(Path(backup_file))
        return self._verify_sqlite_backup(backup_file)

    def _newest_first(self, pattern: str) -> List[Path]:
        """Backups matching `pattern`, newest first, without their .json metadata.

        The metadata shares the backup's name and sorts after ".gz", so leaving it
        in made `verify` open the newest metadata file instead of the backup.
        """
        return sorted(
            (p for p in self.backup_path.glob(pattern) if p.suffix != ".json"),
            reverse=True,
        )

    @staticmethod
    def _verify_postgres_backup(backup_file: Path) -> tuple[bool, str]:
        import tempfile

        if not backup_file.exists():
            return False, f"backup not found: {backup_file}"
        with tempfile.TemporaryDirectory(prefix="snflwr_verify_") as tmp_dir:
            source = backup_file
            if backup_file.suffix in (".gz", _SEALED_SUFFIX):
                source = Path(tmp_dir) / "verify.sql"
                try:
                    _unpack(backup_file, source)
                except (OSError, EOFError, zlib.error) as exc:
                    return False, f"could not decompress backup: {exc}"
                except Exception as exc:  # a sealed file that does not open
                    return False, str(exc)
            ok, detail = _check_postgres_archive(source)
        return ok, f"{detail} ({backup_file.name})"

    def _verify_sqlite_backup(self, backup_file=None) -> tuple[bool, str]:
        """Integrity-check a backup by opening it and running PRAGMA
        integrity_check + confirming it has tables. Closes the "nobody ever
        test-restores the backups" gap: catches a corrupt/empty/half-written
        backup (and, via the encryption-aware adapter, a key/format mismatch)
        before a real disaster needs it. Non-destructive — restores to a temp
        file. Returns (ok, detail)."""
        import tempfile

        if backup_file is None:
            cands = self._newest_first("snflwr_sqlite_*.db*")
            if not cands:
                return False, "no SQLite backups found to verify"
            backup_file = cands[0]
        backup_file = Path(backup_file)
        if not backup_file.exists():
            return False, f"backup not found: {backup_file}"

        tmp_dir = Path(tempfile.mkdtemp(prefix="snflwr_verify_"))
        tmp_db = tmp_dir / "verify.db"
        try:
            if backup_file.suffix == ".gz":
                with gzip.open(backup_file, "rb") as f_in, open(tmp_db, "wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)
            else:
                shutil.copy2(backup_file, tmp_db)

            # Open through the encryption-aware adapter so an encrypted (SQLCipher)
            # backup is decrypted with the configured key; a key/format mismatch
            # surfaces here as a clear failure rather than at restore time.
            from storage.db_adapters import create_adapter

            adapter = create_adapter("sqlite", db_path=tmp_db)
            conn = adapter.connect()
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check")
            row = cur.fetchone()
            integ = (
                row["integrity_check"]
                if isinstance(row, dict)
                else (row[0] if row else None)
            )
            cur.execute("SELECT count(*) AS n FROM sqlite_master WHERE type='table'")
            row = cur.fetchone()
            ntables = row["n"] if isinstance(row, dict) else (row[0] if row else 0)
            adapter.close()

            if integ != "ok":
                return False, f"integrity_check failed: {integ!r}"
            if not ntables or ntables < 1:
                return False, "backup opened but has no tables"
            return (
                True,
                f"OK — integrity_check passed, {ntables} tables readable ({backup_file.name})",
            )
        except Exception as exc:
            return False, f"could not open/verify backup: {exc}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def run_backup(self) -> bool:
        """Run a full backup and report the outcome.

        Every way a run can fail, an unexpected exception included, ends in the
        same place: logged, operator alerted, heartbeat pinged as failed, and
        False returned. Only a run in which every enabled part succeeded, the
        off-host copy included, counts as a success.
        """
        if not self.backup_enabled:
            logger.warning("Backups are disabled")
            return False

        logger.info("=" * 60)
        logger.info("Starting Database Backup")
        logger.info("=" * 60)

        self._run_stamp = datetime.now(timezone.utc).strftime(_STAMP_FORMAT)
        try:
            failures = self._run_backup_steps()
        except Exception as exc:
            logger.exception(f"Backup aborted: {exc}")
            failures = [f"backup aborted: {exc}"]
        finally:
            self._run_stamp = self._sealing_key = None

        success = not failures
        logger.info("=" * 60)
        if success:
            logger.info("[OK] Backup completed successfully")
        else:
            logger.error(f"[FAIL] Backup failed: {'; '.join(failures)}")
        logger.info("=" * 60)

        # On failure, alert the operator directly — not only via the optional
        # heartbeat — so a broken backup is never silent.
        if not success:
            self._alert_operator_failure("; ".join(failures))

        # Heartbeat reflects the FINAL result (after off-host), so a monitor
        # only sees success when the backup is truly off-box.
        self._ping_heartbeat(success)

        return success

    def _run_backup_steps(self) -> List[str]:
        """Run every enabled backup step. Returns the reasons for any failures."""
        if self._backup_path_error:
            return [self._backup_path_error]

        db_type = system_config.DATABASE_TYPE.lower()
        if db_type == "sqlite":
            db_ok, result = self.backup_sqlite()
        elif db_type == "postgresql":
            db_ok, result = self.backup_postgresql()
        else:
            return [f"unsupported database type: {db_type}"]

        main_kind = "postgres" if db_type == "postgresql" else "sqlite"
        failures: List[str] = []
        failed_kinds: List[str] = []
        artifacts: List[str] = []

        def record(kind: str, name: str, ok: bool, detail: str) -> None:
            if ok:
                artifacts.append(detail)
            else:
                logger.error(f"[FAIL] {name} backup failed: {detail}")
                failures.append(f"{name}: {detail}")
                failed_kinds.append(kind)

        record(main_kind, f"{db_type} database", db_ok, result)
        if db_ok:
            self.create_backup_metadata(result, db_ok)
            artifacts.append(str(Path(result).with_suffix(".json")))

        # Everything below is separate from the database above. A failure fails the
        # run but must not keep the rest from being saved and copied off-host.
        if self.owui_backup_enabled:
            names = {"webui": "Open WebUI chats", "uploads": "Open WebUI uploads"}
            for kind, (ok, detail) in self.backup_open_webui().items():
                record(kind, names[kind], ok, detail)

        # Open WebUI relational data on Postgres (accounts, chat history).
        if self.owui_pg_backup_enabled:
            pg_ok, pg_result = self.backup_postgresql(
                db_name=self.owui_db_name,
                user=self.owui_db_user,
                password=self.owui_db_password,
                label="owui_postgres",
                seal=True,
            )
            record("owui_postgres", "Open WebUI database", pg_ok, pg_result)

        vault = self.backup_study_vault()
        if vault is not None:
            record("vault", "Study Vault notes", *vault)

        # The encryption key, locked. Only next to a database backup it belongs to.
        if db_ok and self.key_backup_enabled:
            record("key", "encryption key", *self.backup_encryption_key())
        elif db_ok:
            logger.warning(
                "KEY_BACKUP_ENABLED=false: this backup can only be read with an "
                "encryption key kept somewhere else"
            )
        else:
            failed_kinds.append("key")

        keep = self._last_of_kinds(failed_kinds)

        # Push off-host. Fail-closed: a local-only backup is not a success
        # when off-host is enabled.
        if artifacts and self.offhost_enabled:
            up_ok, up_msg = self.upload_offhost(*artifacts)
            if up_ok:
                self.prune_offhost(keep)
            else:
                logger.error(f"[FAIL] Off-host copy failed: {up_msg}")
                failures.append(f"off-host copy: {up_msg}")

        self.cleanup_old_backups(keep)

        self.list_backups()
        return failures


def _kind(backup_file: Path) -> Optional[str]:
    """What a backup file holds. A restore's safety copy counts as what it replaced."""
    match = _NAME_RE.match(backup_file.name)
    return match["kind"].removeprefix("replaced_") if match else None


def _unpack(backup_file: Path, destination: Path) -> None:
    """Write the decrypted or decompressed content of a backup to `destination`."""
    with open(os.open(destination, os.O_WRONLY | os.O_CREAT, 0o600), "wb") as f_out:
        if backup_file.suffix == _SEALED_SUFFIX:
            from storage.encryption import EncryptionManager
            from storage.sealed_file import SealedReader

            key = EncryptionManager()._get_master_key()
            with SealedReader(backup_file, key) as sealed:
                shutil.copyfileobj(sealed, f_out)
        else:
            with gzip.open(backup_file, "rb") as f_in:
                shutil.copyfileobj(f_in, f_out)


def _move_sidecars(db_path: Path, dest: Path) -> None:
    """Move a SQLite file's -wal/-shm so they sit beside ``dest`` instead.

    A -wal describes the image it was written against. Left beside a different
    main file it is replayed onto it, which is how webui.db was corrupted in
    July (tests/test_owui_db_snapshot.py). Moving it beside the pre-restore copy
    also keeps its committed rows in that copy, where they belong.
    """
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            shutil.move(str(sidecar), f"{dest}{suffix}")


def _close_own_connections() -> None:
    """End this process's connections to the database that is about to be replaced.

    Loading the app's modules can open one. Its changes belong into the old file.
    """
    database = sys.modules.get("storage.database")
    if database is not None:
        database.db_manager.close()


def _put_in_place(source: Path, target: Path) -> None:
    """Replace ``target`` with a copy of ``source``, as a new file.

    Copied over the old one, it would be the same file to whoever still has that
    open, and SQLite writes its open changes into it when it closes. On a new
    computer that left an almost empty database after a restore that said OK.
    """
    new = target.with_name(f"{target.name}.restoring")
    try:
        shutil.copy2(source, new)
        with open(new, "rb+") as copied:
            os.fsync(copied.fileno())
        os.replace(new, target)
    finally:
        new.unlink(missing_ok=True)


def _unpack_if_needed(backup_file: Path) -> Tuple[Path, Optional[Path]]:
    """Return (restore_source, temp_to_delete). temp is None for a plain file."""
    if backup_file.suffix not in (".gz", _SEALED_SUFFIX):
        return backup_file, None
    # Named so that a later run removes it if this one is killed.
    temp_file = backup_file.with_name(f".{backup_file.stem}.partial")
    temp_file.unlink(missing_ok=True)
    try:
        _unpack(backup_file, temp_file)
    except BaseException:
        temp_file.unlink(missing_ok=True)
        raise
    return temp_file, temp_file


def restore_sqlite(backup_file: Path) -> bool:
    """Restore SQLite database from backup. Run with the app stopped."""
    logger.info(f"Restoring SQLite database from: {backup_file}")

    temp_file: Optional[Path] = None
    try:
        db_path = system_config.DB_PATH

        # First, because a backup that can't be read must leave the live database
        # alone. Its newest rows may only be in the WAL that is moved away below.
        restore_source, temp_file = _unpack_if_needed(backup_file)
        _close_own_connections()

        # Backup current database, with its WAL, and clear the sidecars so they
        # are not replayed onto the restored file.
        if db_path.exists():
            backup_current = db_path.with_suffix(".db.pre-restore")
            shutil.copy2(db_path, backup_current)
            os.utime(backup_current)  # it is kept for the retention time from now on
            _move_sidecars(db_path, backup_current)
            logger.info(f"Current database backed up to: {backup_current}")
        else:
            _move_sidecars(db_path, db_path.with_suffix(".db.pre-restore"))

        # Restore database
        _put_in_place(restore_source, db_path)

        logger.info("[OK] SQLite database restored successfully")
        return True

    except Exception as e:
        logger.exception(f"Restore failed: {e}")
        return False
    finally:
        # The decompressed copy is a plaintext database: never leave it behind.
        if temp_file is not None:
            temp_file.unlink(missing_ok=True)


def restore_postgresql(
    backup_file: Path, db_name: str = None, user: str = None, password: str = None
) -> bool:
    """Restore a PostgreSQL database from backup.

    Defaults to the primary snflwr database; pass db_name/user/password to
    restore another database in the same cluster (e.g. Open WebUI's 'openwebui').

    Use pg_restore of the same major version as the server. A newer client emits
    settings an older server rejects: 17 and later set transaction_timeout, which
    PostgreSQL 16 does not have.
    """
    logger.info(f"Restoring PostgreSQL database from: {backup_file}")

    temp_file: Optional[Path] = None
    try:
        restore_source, temp_file = _unpack_if_needed(backup_file)

        # Validate all PostgreSQL parameters to prevent command injection
        # Reuse validation method from DatabaseBackup class
        import re

        def validate_param(param: str, param_name: str) -> str:
            if not re.match(r"^[a-zA-Z0-9._-]+$", param):
                raise ValueError(
                    f"Invalid {param_name}: contains disallowed characters. "
                    f"Only alphanumeric, dots, hyphens, and underscores are allowed."
                )
            return param

        host = validate_param(system_config.POSTGRES_HOST, "POSTGRES_HOST")
        user = validate_param(user or system_config.POSTGRES_USER, "POSTGRES_USER")
        database = validate_param(db_name or system_config.POSTGRES_DB, "POSTGRES_DB")

        # Build pg_restore command with validated parameters
        cmd = [
            "pg_restore",
            "-h",
            host,
            "-p",
            str(system_config.POSTGRES_PORT),  # Port is int, already safe
            "-U",
            user,
            "-d",
            database,
            "--clean",  # Drop existing objects
            "--if-exists",  # Don't error on non-existent objects
            str(restore_source),
        ]

        # Run pg_restore
        result = subprocess.run(
            cmd,
            env=_libpq_env(password),
            capture_output=True,
            text=True,
            timeout=600,  # 10 minute timeout
        )

        if result.returncode != 0:
            logger.error(f"pg_restore failed: {result.stderr}")
            return False

        logger.info("[OK] PostgreSQL database restored successfully")
        return True

    except Exception as e:
        logger.exception(f"Restore failed: {e}")
        return False
    finally:
        # A failed or rejected restore used to leave the dump here in plaintext.
        if temp_file is not None:
            temp_file.unlink(missing_ok=True)


def restore_encryption_key(backup_file: Path) -> bool:
    """Put a locked key back. Run with the app stopped."""
    import tempfile

    # Importing the storage package loads the key in the data directory, or creates
    # one. On a new server that key may be locked with another passphrase, and the
    # import would fail before the right key could replace it. So import against an
    # empty directory.
    data_dir = system_config.APP_DATA_DIR
    with tempfile.TemporaryDirectory(prefix="snflwr_key_") as empty_dir:
        system_config.APP_DATA_DIR = Path(empty_dir)
        try:
            from storage.key_backup import KeyBackupError, restore_locked_key
        finally:
            system_config.APP_DATA_DIR = data_dir

    try:
        logger.info(f"[OK] Encryption {restore_locked_key(backup_file)}")
        return True
    except (KeyBackupError, OSError) as exc:
        logger.error(f"Encryption key restore failed: {exc}")
        return False


def restore_app_data(manager: DatabaseBackup, kind: str, backup_file: Path) -> bool:
    """Put chats, uploads or notes back. Run with the app stopped."""
    from core.study_vault import StudyVault
    from storage.app_data_backup import (
        AppDataBackupError,
        restore_chat_database,
        restore_folder,
    )
    from storage.chat_page_container import put_back, refuse_while_running

    replaced = manager.backup_path / f"snflwr_replaced_{kind}_{manager._stamp()}"
    archive = replaced.with_name(f"{replaced.name}.tar.gz{_SEALED_SUFFIX}")
    try:
        if kind == "vault":
            target = StudyVault().root_dir
            restore_folder(backup_file, target, archive)
        else:
            if manager.owui_container:
                refuse_while_running(manager.owui_container)
            with manager.chat_page_data() as folder:
                if not folder.is_dir():
                    raise AppDataBackupError(
                        f"{folder} does not exist. Mount Open WebUI's data "
                        "folder there or set OWUI_DATA_PATH to it"
                    )
                target = folder / ("uploads" if kind == "uploads" else "webui.db")
                if kind == "uploads":
                    restore_folder(backup_file, target, archive)
                else:
                    restore_chat_database(backup_file, target, archive)
                if manager.owui_container:
                    put_back(manager.owui_container, folder, target.name)
    except (AppDataBackupError, OSError) as exc:
        logger.error(f"Restore of {backup_file.name} failed: {exc}")
        return False
    where = (
        f" in the container {manager.owui_container}" if manager.owui_container else ""
    )
    logger.info(f"[OK] Restored {target.name if where else target}{where}")
    if archive.exists():
        logger.info(f"What was there before is in {archive.name}")
    return True


def restore_file(manager: DatabaseBackup, backup_file: Path) -> bool:
    """Restore one backup file. Its name says what it is and where it belongs."""
    kind = _kind(backup_file)
    if kind == "key":
        return restore_encryption_key(backup_file)
    if kind in _APP_DATA_KINDS:
        return restore_app_data(manager, kind, backup_file)
    if kind == "owui":
        logger.error(
            f"{backup_file.name} is a copy of Open WebUI's folder from an older "
            "version. Unpack it with tar into the open-webui-data volume"
        )
        return False

    db_type = system_config.DATABASE_TYPE.lower()
    if db_type == "sqlite":
        return restore_sqlite(backup_file)
    if db_type == "postgresql":
        # Restoring an Open WebUI dump into the snflwr database would mix student
        # chat tables into it, which is what happened before this check.
        if kind == "owui_postgres":
            return restore_postgresql(
                backup_file,
                db_name=manager.owui_db_name,
                user=manager.owui_db_user,
                password=manager.owui_db_password,
            )
        return restore_postgresql(backup_file)
    logger.error(f"Unsupported database type: {db_type}")
    return False


def restore_run(manager: DatabaseBackup, stamp: str) -> bool:
    """Restore everything that one backup run saved. Stops at the first failure."""
    if not re.fullmatch(r"\d{8}_\d{6}", stamp):
        logger.error(f"Not the time of a backup run: {stamp} (like 20260131_030000)")
        return False
    files = {
        _kind(path): path
        for path in manager.backup_path.glob(f"snflwr_*_{stamp}.*")
        if path.suffix != ".json"
        and _kind(path) in _KINDS
        and not path.name.startswith("snflwr_replaced_")
    }
    if not {"sqlite", "postgres"} & files.keys():
        logger.error(f"No database backup from {stamp} in {manager.backup_path}")
        return False
    if "key" not in files:
        logger.warning("This run has no encryption key; the current one is kept")
    for kind in _KINDS:
        if kind in files and not restore_file(manager, files[kind]):
            logger.error(f"Restore stopped at {files[kind].name}")
            return False
    logger.info(f"[OK] Restored everything saved at {stamp}: {', '.join(files)}")
    return True


def main():
    """Main execution"""
    import argparse

    parser = argparse.ArgumentParser(description="snflwr.ai Database Backup/Restore")
    parser.add_argument(
        "action",
        choices=["backup", "restore", "list", "pull", "verify"],
        help="Action to perform (verify = integrity-check the latest or --file backup)",
    )
    parser.add_argument(
        "--file",
        type=str,
        help="Backup file path for restore or verify (what it is, is told by its "
        "name); backup file NAME for pull",
    )
    parser.add_argument(
        "--run",
        type=str,
        metavar="TIME",
        help="Restore or pull everything one run saved, by the time in its file "
        "names, e.g. 20260131_030000",
    )
    parser.add_argument(
        "--chat-container",
        metavar="NAME",
        default="",
        help="Save or restore the chat page's data in this Docker container. For "
        "installs started with start_snflwr it is open-webui",
    )

    args = parser.parse_args()
    if args.file and args.run:
        parser.error("use either --file or --run")

    backup_manager = DatabaseBackup()
    if args.chat_container:
        backup_manager.use_chat_container(args.chat_container)

    if args.action == "backup":
        success = backup_manager.run_backup()
        sys.exit(0 if success else 1)

    elif args.action == "list":
        backup_manager.list_backups()
        sys.exit(0)

    elif args.action == "pull":
        if not (args.file or args.run):
            logger.error("--file (backup name) or --run (time) required for pull")
            sys.exit(1)
        if args.run:
            ok, result = backup_manager.pull_offhost_run(args.run)
        else:
            ok, result = backup_manager.pull_offhost(args.file)
        if ok:
            logger.info(f"Pulled to: {result}")
        sys.exit(0 if ok else 1)

    elif args.action == "verify":
        ok, detail = backup_manager.verify_backup(args.file)
        if ok:
            logger.info(f"Backup verify: {detail}")
        else:
            logger.error(f"Backup verify FAILED: {detail}")
            backup_manager._alert_operator_failure(
                f"backup verification failed: {detail}"
            )
        sys.exit(0 if ok else 1)

    elif args.action == "restore":
        if args.run:
            sys.exit(0 if restore_run(backup_manager, args.run) else 1)
        if not args.file:
            logger.error("--file or --run required for restore")
            sys.exit(1)

        backup_file = Path(args.file)
        if not backup_file.exists():
            logger.error(f"Backup file not found: {backup_file}")
            sys.exit(1)
        sys.exit(0 if restore_file(backup_manager, backup_file) else 1)


if __name__ == "__main__":
    from utils.sentry_config import init_sentry

    init_sentry("backup")
    main()
