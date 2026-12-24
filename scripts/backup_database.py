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
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

# A valid rclone remote target looks like `remote:path/segment`, e.g.
# `b2:snflwr-backups-prod`. We pass it as an argv element (never through a
# shell) but still validate the shape to catch operator typos and reject
# anything with whitespace/shell metacharacters before invoking rclone.
_RCLONE_REMOTE_RE = re.compile(r"^[A-Za-z0-9_-]+:[A-Za-z0-9_./-]*$")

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
            os.getenv("BACKUP_PATH", system_config.APP_DATA_DIR / "backups")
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

        # Open WebUI data backup. snflwr's own DB backup does NOT cover Open
        # WebUI's data volume (open-webui-data:/app/backend/data), which holds
        # webui.db (all parent/child accounts, chat history, the seeded proxy
        # auth key), vector_db/ and uploads/. Losing that volume loses all chat
        # history even when the snflwr DB backup "succeeded". We pull it out of
        # the running container with `docker cp` (same approach as
        # scripts/guarded_upgrade.sh) and fold it into the same off-host +
        # retention flow.
        # Opt-in (like OFFHOST_BACKUP_ENABLED): enable in OWUI deployments via
        # the env/compose. When on, it is fail-closed — an OWUI backup failure
        # marks the run unsuccessful so monitoring alarms rather than silently
        # leaving chat history/accounts unprotected.
        self.owui_backup_enabled = (
            os.getenv("OWUI_BACKUP_ENABLED", "false").lower() == "true"
        )
        self.owui_container = os.getenv("OWUI_CONTAINER", "snflwr-frontend").strip()
        self.owui_data_path = os.getenv("OWUI_DATA_PATH", "/app/backend/data").strip()

        # Open WebUI relational data on Postgres (enterprise tier). When OWUI is
        # moved off SQLite onto the dedicated `openwebui` database, that data is
        # NOT in snflwr_db and the volume backup only covers vector_db/ + uploads/.
        # This dumps the openwebui DB so relational data stays in DR. Opt-in,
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
            logger.info(
                f"  Open WebUI container: {self.owui_container}:{self.owui_data_path}"
            )
        logger.info(f"  Open WebUI Postgres backup: {self.owui_pg_backup_enabled}")

    def backup_sqlite(self) -> tuple[bool, str]:
        """Backup SQLite database"""
        try:
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_file = self.backup_path / f"snflwr_sqlite_{timestamp}.db"

            logger.info(f"Creating SQLite backup: {backup_file}")

            # Use sqlite3 command-line tool for online backup if available
            db_path = system_config.DB_PATH

            if not db_path.exists():
                logger.error(f"Database file not found: {db_path}")
                return False, "Database file not found"

            # WAL-safe: flush the -wal into the main DB before copying so
            # committed-but-uncheckpointed writes are not silently lost.
            # Encrypted path: open a keyed SQLCipher connection (plain
            # sqlite3 cannot read an encrypted file). Unencrypted path:
            # plain sqlite3. Best-effort — a checkpoint failure must never
            # fail the backup.
            try:
                if system_config.DB_ENCRYPTION_ENABLED:
                    from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

                    _adapter = EncryptedSQLiteAdapter(db_path=db_path)
                    _ck_conn = _adapter.connect()
                    try:
                        _ck_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    finally:
                        _adapter.close()
                else:
                    import sqlite3 as _sqlite3

                    _ck = _sqlite3.connect(str(db_path))
                    try:
                        _ck.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    finally:
                        _ck.close()
            except Exception as _exc:
                logger.warning(
                    "WAL checkpoint before backup failed (non-fatal): %s", _exc
                )

            # Copy the database file
            shutil.copy2(db_path, backup_file)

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
    ) -> tuple[bool, str]:
        """Backup a PostgreSQL database using pg_dump.

        Defaults to the primary snflwr database; pass db_name/user/password/label
        to back up another database in the same cluster (e.g. Open WebUI's
        'openwebui'). `label` sets the artifact prefix: snflwr_<label>_<ts>.sql.

        The dump is written under a ".partial" name, read back in full, and only
        then renamed, so a file named snflwr_* is always a complete dump. pg_dump
        leaves its half-written output behind when it fails, and that file would
        otherwise be listed, retained and restored as if it were a backup.
        """
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_file = self.backup_path / f"snflwr_{label}_{timestamp}.sql"
        dump_file = self.backup_path / f".snflwr_{label}_{timestamp}.sql.partial"
        gzip_file = Path(f"{dump_file}.gz")
        try:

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

            # Additional gzip compression if enabled
            if self.compress_backups:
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

    def backup_open_webui(self) -> tuple[bool, str]:
        """Back up the Open WebUI data volume from the running container.

        Open WebUI holds all parent/child accounts, chat history, the embeddings
        vector DB and the seeded proxy auth key in its data dir — none of which
        the snflwr DB backup covers. We copy the whole data dir out of the
        container with `docker cp` (the proven approach in guarded_upgrade.sh)
        and archive it as snflwr_owui_<ts>.tar.gz so it joins the same off-host
        and retention flow. Returns (ok, archive_path_or_reason).
        """
        if shutil.which("docker") is None:
            return False, (
                "docker not found on PATH; cannot reach the Open WebUI container "
                "(set OWUI_BACKUP_ENABLED=false if backups run without docker access)"
            )

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archive = self.backup_path / f"snflwr_owui_{timestamp}.tar.gz"
        tmp_dir = self.backup_path / f".owui_tmp_{timestamp}"
        try:
            tmp_dir.mkdir(parents=True, exist_ok=True)

            # `docker cp <container>:<dir> <dest>` lands the directory under
            # <dest>/<basename>. Run without a shell; the container name and
            # path come from our own config, never untrusted input.
            src = f"{self.owui_container}:{self.owui_data_path}"
            logger.info(f"Backing up Open WebUI data: {src}")
            result = subprocess.run(
                ["docker", "cp", src, str(tmp_dir)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0:
                msg = (
                    result.stderr.strip()
                    or f"docker cp failed (exit {result.returncode})"
                )
                logger.error(f"Open WebUI backup failed: {msg}")
                return False, msg

            copied = tmp_dir / Path(self.owui_data_path).name
            if not copied.exists():
                return False, f"copied data dir not found at {copied}"

            import tarfile

            with tarfile.open(archive, "w:gz") as tar:
                tar.add(copied, arcname="open-webui-data")

            size_mb = archive.stat().st_size / (1024 * 1024)
            logger.info(
                f"[OK] Open WebUI backup completed: {archive} ({size_mb:.2f} MB)"
            )
            return True, str(archive)

        except subprocess.TimeoutExpired:
            logger.error("Open WebUI backup timed out (docker cp)")
            return False, "docker cp timed out"
        except Exception as e:
            logger.exception(f"Open WebUI backup failed: {e}")
            return False, str(e)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def backup_encryption_key(self) -> tuple[bool, str]:
        """Save a passphrase-locked copy of the master key. Returns (ok, path/reason)."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        key_file = self.backup_path / f"snflwr_key_{timestamp}.locked"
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

    def prune_offhost(self) -> tuple[bool, str]:
        """Delete remote backups older than the off-host retention window.

        Best-effort: a prune failure is logged but does not fail the backup,
        mirroring local cleanup_old_backups()."""
        ok, reason = self._offhost_preflight()
        if not ok:
            logger.warning(f"Off-host prune skipped: {reason}")
            return False, reason

        min_age = f"{self.offhost_retention_days}d"
        cmd = self._rclone_cmd("delete", self.rclone_remote, "--min-age", min_age)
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

    def cleanup_old_backups(self):
        """Remove backups older than retention period"""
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
                partial.unlink(missing_ok=True)

        for backup_file in self.backup_path.glob("snflwr_*"):
            if backup_file.is_file():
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
        is opened as described below. With no file given, the newest backup of
        the configured database type is checked.
        """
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
            if backup_file.suffix == ".gz":
                source = Path(tmp_dir) / "verify.sql"
                try:
                    with gzip.open(backup_file, "rb") as f_in:
                        with open(source, "wb") as f_out:
                            shutil.copyfileobj(f_in, f_out)
                except (OSError, EOFError, zlib.error) as exc:
                    return False, f"could not decompress backup: {exc}"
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

        try:
            failures = self._run_backup_steps()
        except Exception as exc:
            logger.exception(f"Backup aborted: {exc}")
            failures = [f"backup aborted: {exc}"]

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

        failures: List[str] = []
        artifacts: List[str] = []
        if db_ok:
            self.create_backup_metadata(result, db_ok)
            artifacts += [result, str(Path(result).with_suffix(".json"))]
        else:
            failures.append(f"{db_type} database: {result}")

        # Open WebUI data (additive — snflwr's DB backup covers neither the OWUI
        # volume nor its database). A failure here fails the run but must not
        # keep the DB backup itself from going off-host.
        if self.owui_backup_enabled:
            owui_ok, owui_result = self.backup_open_webui()
            if owui_ok:
                artifacts.append(owui_result)
            else:
                logger.error(f"[FAIL] Open WebUI backup failed: {owui_result}")
                failures.append(f"Open WebUI files: {owui_result}")

        # Open WebUI relational data on Postgres (accounts, chat history).
        if self.owui_pg_backup_enabled:
            pg_ok, pg_result = self.backup_postgresql(
                db_name=self.owui_db_name,
                user=self.owui_db_user,
                password=self.owui_db_password,
                label="owui_postgres",
            )
            if pg_ok:
                artifacts.append(pg_result)
            else:
                logger.error(f"[FAIL] Open WebUI Postgres backup failed: {pg_result}")
                failures.append(f"Open WebUI database: {pg_result}")

        # The encryption key, locked. Only next to a database backup it belongs to.
        if db_ok and self.key_backup_enabled:
            key_ok, key_result = self.backup_encryption_key()
            if key_ok:
                artifacts.append(key_result)
            else:
                logger.error(f"[FAIL] Encryption key backup failed: {key_result}")
                failures.append(f"encryption key: {key_result}")
        elif db_ok:
            logger.warning(
                "KEY_BACKUP_ENABLED=false: this backup can only be read with an "
                "encryption key kept somewhere else"
            )

        # Push off-host. Fail-closed: a local-only backup is not a success
        # when off-host is enabled.
        if artifacts and self.offhost_enabled:
            up_ok, up_msg = self.upload_offhost(*artifacts)
            if up_ok:
                self.prune_offhost()
            else:
                logger.error(f"[FAIL] Off-host copy failed: {up_msg}")
                failures.append(f"off-host copy: {up_msg}")

        # Expire old backups only once a new database backup exists: while they
        # keep failing, the old ones are all there is to restore from.
        if db_ok:
            self.cleanup_old_backups()
        else:
            logger.warning("Keeping expired backups: no new database backup was made")

        self.list_backups()
        return failures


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


def _decompress_if_needed(backup_file: Path) -> Tuple[Path, Optional[Path]]:
    """Return (restore_source, temp_to_delete). temp is None for an uncompressed file."""
    if backup_file.suffix != ".gz":
        return backup_file, None
    temp_file = backup_file.with_suffix("")
    with gzip.open(backup_file, "rb") as f_in:
        with open(temp_file, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
    return temp_file, temp_file


def restore_sqlite(backup_file: Path) -> bool:
    """Restore SQLite database from backup. Run with the app stopped."""
    logger.info(f"Restoring SQLite database from: {backup_file}")

    temp_file: Optional[Path] = None
    try:
        db_path = system_config.DB_PATH

        # Backup current database, with its WAL, and clear the sidecars so they
        # are not replayed onto the restored file.
        if db_path.exists():
            backup_current = db_path.with_suffix(".db.pre-restore")
            shutil.copy2(db_path, backup_current)
            _move_sidecars(db_path, backup_current)
            logger.info(f"Current database backed up to: {backup_current}")
        else:
            _move_sidecars(db_path, db_path.with_suffix(".db.pre-restore"))

        restore_source, temp_file = _decompress_if_needed(backup_file)

        # Restore database
        shutil.copy2(restore_source, db_path)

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
        restore_source, temp_file = _decompress_if_needed(backup_file)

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
        help="Backup file path for restore (a database dump or a locked "
        "encryption key, told apart by name); backup file NAME for pull",
    )

    args = parser.parse_args()

    backup_manager = DatabaseBackup()

    if args.action == "backup":
        success = backup_manager.run_backup()
        sys.exit(0 if success else 1)

    elif args.action == "list":
        backup_manager.list_backups()
        sys.exit(0)

    elif args.action == "pull":
        if not args.file:
            logger.error("--file (backup name) required for pull")
            sys.exit(1)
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
        if not args.file:
            logger.error("--file required for restore")
            sys.exit(1)

        backup_file = Path(args.file)
        if not backup_file.exists():
            logger.error(f"Backup file not found: {backup_file}")
            sys.exit(1)

        db_type = system_config.DATABASE_TYPE.lower()

        if backup_file.name.startswith("snflwr_key_"):
            success = restore_encryption_key(backup_file)
        elif db_type == "sqlite":
            success = restore_sqlite(backup_file)
        elif db_type == "postgresql":
            # The artifact name says which database it came from. Restoring an
            # Open WebUI dump into the snflwr database would mix student chat
            # tables into it, which is what happened before this check.
            if backup_file.name.startswith("snflwr_owui_postgres_"):
                success = restore_postgresql(
                    backup_file,
                    db_name=backup_manager.owui_db_name,
                    user=backup_manager.owui_db_user,
                    password=backup_manager.owui_db_password,
                )
            else:
                success = restore_postgresql(backup_file)
        else:
            logger.error(f"Unsupported database type: {db_type}")
            sys.exit(1)

        sys.exit(0 if success else 1)


if __name__ == "__main__":
    from utils.sentry_config import init_sentry

    init_sentry("backup")
    main()
