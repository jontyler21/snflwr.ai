"""
Database Adapters
Provides unified interface for SQLite and PostgreSQL databases
"""

import os
import sqlite3
import threading
import weakref
from abc import ABC, abstractmethod
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, List, Optional, Tuple

try:
    import psycopg2
    import psycopg2.extras
    import psycopg2.pool

    POSTGRESQL_AVAILABLE = True
except ImportError:
    psycopg2 = None  # type: ignore[assignment]
    POSTGRESQL_AVAILABLE = False

try:
    # Preferred: pysqlcipher3 (needs system libsqlcipher + compilation).
    from pysqlcipher3 import dbapi2 as sqlcipher

    SQLCIPHER_AVAILABLE = True
except ImportError:
    try:
        # Fallback: sqlcipher3-binary — prebuilt manylinux wheels with
        # SQLCipher statically linked (no apt / no compile). This is what the
        # Docker image ships, so encryption at rest works out of the box.
        from sqlcipher3 import dbapi2 as sqlcipher

        SQLCIPHER_AVAILABLE = True
    except ImportError:
        sqlcipher = None
        SQLCIPHER_AVAILABLE = False

from utils.logger import get_logger

# The exceptions of every database that can be in use here. Import these in any module
# that catches database errors:
#   from storage.db_adapters import DB_ERRORS
# An encrypted home database raises SQLCipher's own, which are not sqlite3's. A driver
# that isn't installed raises nothing, and sqlite3 stands in for it.
_cipher = sqlcipher or sqlite3
_postgres = psycopg2 or sqlite3
DB_ERRORS = (sqlite3.Error, _cipher.Error, _postgres.Error)
DB_INTEGRITY_ERRORS = (
    sqlite3.IntegrityError,
    _cipher.IntegrityError,
    _postgres.IntegrityError,
)
DB_OPERATIONAL_ERRORS = (
    sqlite3.OperationalError,
    _cipher.OperationalError,
    _postgres.OperationalError,
)

logger = get_logger(__name__)

# Import config for encryption settings
from config import system_config

_NOOP_LOCK = nullcontext()


class DatabaseAdapter(ABC):
    """Abstract base class for database adapters"""

    @abstractmethod
    def connect(self):
        """Establish database connection"""
        pass

    @abstractmethod
    def close(self):
        """Close database connection"""
        pass

    @abstractmethod
    def execute_query(self, query: str, params: Tuple = ()) -> List[Any]:
        """Execute SELECT query and return results"""
        pass

    @abstractmethod
    def execute_write(self, query: str, params: Tuple = ()) -> int:
        """Execute INSERT/UPDATE/DELETE and return affected rows"""
        pass

    @abstractmethod
    def execute_many(self, query: str, params_list: List[Tuple]) -> int:
        """Execute batch write operations"""
        pass

    @abstractmethod
    @contextmanager
    def transaction(self):
        """Context manager for transactions"""
        pass

    @abstractmethod
    def get_placeholder(self) -> str:
        """Get parameter placeholder character (? for SQLite, %s for PostgreSQL)"""
        pass


class SQLiteAdapter(DatabaseAdapter):
    """SQLite database adapter with per-thread connections for thread safety."""

    def __init__(
        self, db_path: Path, timeout: float = 30.0, check_same_thread: bool = True
    ):
        self.db_path = db_path
        self.timeout = timeout
        self.check_same_thread = check_same_thread
        self._is_memory = str(db_path) == ":memory:"
        self._local = threading.local()
        self._mem_connection: Optional[sqlite3.Connection] = None
        self._mem_lock = threading.RLock()
        self._conn_lock = threading.Lock()
        self._all_connections: List[sqlite3.Connection] = []
        logger.info(f"Initializing SQLite adapter: {db_path}")

    @property
    def connection(self) -> Optional[sqlite3.Connection]:
        """Current thread's SQLite connection (or shared :memory: connection)."""
        if self._is_memory:
            return self._mem_connection
        return getattr(self._local, "connection", None)

    @connection.setter
    def connection(self, value: Optional[sqlite3.Connection]) -> None:
        if self._is_memory:
            self._mem_connection = value
        else:
            self._local.connection = value
        if value is not None:
            with self._conn_lock:
                if value not in self._all_connections:
                    self._all_connections.append(value)

    def connect(self):
        """Establish SQLite connection for the current thread."""
        conn = self.connection
        if conn is None:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=self.timeout,
                check_same_thread=False if self._is_memory else self.check_same_thread,
                isolation_level="DEFERRED",
            )
            conn.row_factory = sqlite3.Row

            # Enable foreign keys
            conn.execute("PRAGMA foreign_keys = ON")

            # Performance optimizations
            # Use WAL by default, but on Windows prefer DELETE journal to avoid -wal/-shm file locking issues
            try:
                if os.name == "nt":
                    conn.execute("PRAGMA journal_mode = DELETE")
                else:
                    conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.Error as e:
                # Best-effort, continue if unsupported
                logger.debug(f"Failed to set journal mode (non-critical): {e}")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA cache_size = -20000")  # 20MB cache
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA busy_timeout = 5000")  # 5s wait for locks

            self.connection = conn
            logger.debug("SQLite connection established")

        return conn

    def _close_one(self, conn: sqlite3.Connection) -> None:
        try:
            # Ensure WAL changes are checkpointed and files are truncated so Windows can remove them
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as e:
                logger.warning(
                    f"WAL checkpoint failed (may cause disk space issues): {e}"
                )
            conn.close()
        except sqlite3.Error:
            pass

    def close(self):
        """Close the current thread's SQLite connection."""
        conn = self.connection
        if conn:
            try:
                self._close_one(conn)
            finally:
                self.connection = None
                with self._conn_lock:
                    if conn in self._all_connections:
                        self._all_connections.remove(conn)
                logger.debug("SQLite connection closed")

    def close_all(self):
        """Close all tracked SQLite connections across threads (for shutdown)."""
        with self._conn_lock:
            conns = list(self._all_connections)
            self._all_connections.clear()
        for conn in conns:
            self._close_one(conn)
        self.connection = None

    def execute_query(self, query: str, params: Tuple = ()) -> List[sqlite3.Row]:
        """Execute SELECT query"""
        lock = self._mem_lock if self._is_memory else _NOOP_LOCK
        with lock:
            conn = self.connect()
            cursor = conn.cursor()
            try:
                cursor.execute(query, params)
                results = cursor.fetchall()
                return results
            finally:
                try:
                    cursor.close()
                except sqlite3.Error as e:
                    logger.debug(f"Failed to close cursor (non-critical): {e}")

    def execute_write(
        self, query: str, params: Tuple = (), auto_commit: bool = True
    ) -> int:
        """Execute write operation

        Args:
            query: SQL query string
            params: Query parameters
            auto_commit: Whether to auto-commit (False when in explicit transaction)

        Returns:
            Number of affected rows
        """
        lock = self._mem_lock if self._is_memory else _NOOP_LOCK
        with lock:
            conn = self.connect()
            try:
                cursor = conn.cursor()
                try:
                    cursor.execute(query, params)
                    # Only auto-commit if requested (disabled during explicit transactions)
                    if auto_commit:
                        conn.commit()
                    return cursor.rowcount
                finally:
                    try:
                        cursor.close()
                    except sqlite3.Error as e:
                        logger.debug(f"Failed to close cursor (non-critical): {e}")
            except Exception:  # SQLCipher errors are not sqlite3.Error
                if auto_commit:
                    conn.rollback()
                raise

    def execute_many(self, query: str, params_list: List[Tuple]) -> int:
        """Execute batch write operations"""
        lock = self._mem_lock if self._is_memory else _NOOP_LOCK
        with lock:
            conn = self.connect()
            try:
                cursor = conn.cursor()
                try:
                    cursor.executemany(query, params_list)
                    conn.commit()
                    return cursor.rowcount
                finally:
                    try:
                        cursor.close()
                    except sqlite3.Error as e:
                        logger.debug(f"Failed to close cursor (non-critical): {e}")
            except Exception:  # SQLCipher errors are not sqlite3.Error
                conn.rollback()
                raise

    @contextmanager
    def transaction(self):
        """Transaction context manager"""
        lock = self._mem_lock if self._is_memory else _NOOP_LOCK
        with lock:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except Exception as e:
                # Any error, not only sqlite3.Error: SQLCipher raises its own
                # classes, and a half-finished transaction left open would be
                # committed by the next write on this connection.
                conn.rollback()
                logger.error(f"Transaction failed, rolling back: {e}")
                raise

    def get_placeholder(self) -> str:
        """Get SQLite parameter placeholder"""
        return "?"


_forkable_adapters: "weakref.WeakSet[PostgreSQLAdapter]" = weakref.WeakSet()


def _after_fork_in_child() -> None:
    for adapter in list(_forkable_adapters):
        adapter._forget_inherited_connections()


# Celery forks its workers after it has imported, and so connected, the app.
if hasattr(os, "register_at_fork"):  # not on Windows, which cannot fork
    os.register_at_fork(after_in_child=_after_fork_in_child)


class PostgreSQLAdapter(DatabaseAdapter):
    """PostgreSQL database adapter with real per-operation connection pooling."""

    def __init__(
        self,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
        min_connections: int = 2,
        max_connections: int = 10,
    ):
        if not POSTGRESQL_AVAILABLE:
            raise ImportError(
                "psycopg2 is required for PostgreSQL support. Install: pip install psycopg2-binary"
            )

        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
        self.min_connections = min_connections
        self.max_connections = max_connections
        self._pool_timeout = float(os.getenv("POSTGRES_POOL_TIMEOUT", "30"))
        self._reset_pool_state()
        _forkable_adapters.add(self)

        logger.info(
            "Initializing PostgreSQL adapter: ***@%s:%s/%s", host, port, database
        )

    def _reset_pool_state(self) -> None:
        """Start with no pool; the first operation opens one."""
        self.pool = None
        self._pool_lock = threading.Lock()
        self._pool_sem = threading.BoundedSemaphore(max(1, int(self.max_connections)))
        self._local = threading.local()

    def _forget_inherited_connections(self) -> None:
        """Give a forked child process a pool of its own.

        The child inherits the parent's open sockets. Two processes on one
        connection read each other's results and share one transaction.
        """
        # Kept referenced and never closed: closing them here would send the
        # parent's server sessions a goodbye.
        self._inherited = (self.pool, self._local)
        self._reset_pool_state()

    @property
    def connection(self):
        """Current thread's checked-out PostgreSQL connection (if held)."""
        return getattr(self._local, "connection", None)

    @connection.setter
    def connection(self, value) -> None:
        self._local.connection = value

    def _ensure_pool(self):
        if self.pool is None:
            with self._pool_lock:
                if self.pool is None:
                    try:
                        # statement_timeout prevents runaway queries from holding locks
                        # indefinitely. Default 30s; override via POSTGRES_STATEMENT_TIMEOUT env var.
                        stmt_timeout_ms = int(
                            os.getenv("POSTGRES_STATEMENT_TIMEOUT", "30000")
                        )
                        self.pool = psycopg2.pool.ThreadedConnectionPool(
                            self.min_connections,
                            self.max_connections,
                            host=self.host,
                            port=self.port,
                            database=self.database,
                            user=self.user,
                            password=self.password,
                            sslmode=system_config.POSTGRES_SSLMODE,
                            cursor_factory=psycopg2.extras.RealDictCursor,
                            options=f"-c statement_timeout={stmt_timeout_ms}",
                        )
                        logger.info(
                            f"PostgreSQL connection pool created: {self.min_connections}-{self.max_connections} connections"
                        )
                    except psycopg2.Error as e:
                        logger.error(
                            f"Failed to create PostgreSQL connection pool: {e}"
                        )
                        raise

    def _acquire_from_pool(self):
        """Wait for a pool slot (up to ``_pool_timeout``s) and check out a connection."""
        if not self._pool_sem.acquire(timeout=self._pool_timeout):
            raise psycopg2.pool.PoolError(
                f"Timed out after {self._pool_timeout}s waiting for PostgreSQL connection"
            )
        try:
            return self._live_connection()
        except Exception:
            self._pool_sem.release()
            raise

    def _live_connection(self):
        """Take a connection from the pool, dropping any that the server has ended.

        A restart or a failover ends every connection, and the client only finds
        out by using one. Without this check each of them fails a request.
        """
        for _ in range(self.max_connections):
            conn = self.pool.getconn()
            try:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT 1")
                return conn
            except psycopg2.Error:
                self._discard_or_return(conn, close=True)
        return self.pool.getconn()

    def _discard_or_return(self, conn, close: bool = False) -> None:
        """Hand a connection back. The pool drops it if it is closed, but has to be
        told: otherwise the connection keeps its place until none are left."""
        try:
            if self.pool is not None:
                self.pool.putconn(conn, close=close)
        except psycopg2.Error:
            pass

    def _return_to_pool(self, conn) -> None:
        """Return a checked-out connection to the pool and release its semaphore slot."""
        try:
            self._discard_or_return(conn)
        finally:
            self._pool_sem.release()

    def connect(self):
        """Establish PostgreSQL connection with pooling for the current thread."""
        self._ensure_pool()

        if self.connection is None or self.connection.closed:
            if self.connection is not None:
                self._discard_or_return(self.connection)
                self.connection = None
            if getattr(self._local, "holds_permit", False):
                self._local.holds_permit = False
                self._pool_sem.release()
            self.connection = self._acquire_from_pool()
            self._local.holds_permit = True
            logger.debug("PostgreSQL connection acquired from pool")

        return self.connection

    @contextmanager
    def _borrow_connection(self):
        """Borrow a pooled connection for one operation unless thread holds one."""
        held = self.connection
        if held is not None and not getattr(held, "closed", False):
            yield held
            return

        self._ensure_pool()
        conn = self._acquire_from_pool()
        try:
            yield conn
        finally:
            self._return_to_pool(conn)

    def close(self):
        """Return current thread's held connection to pool."""
        conn = self.connection
        holds_permit = getattr(self._local, "holds_permit", False)
        if conn is not None:
            try:
                self._discard_or_return(conn)
            finally:
                self.connection = None
                if holds_permit:
                    self._local.holds_permit = False
                    self._pool_sem.release()
                logger.debug("PostgreSQL connection returned to pool")

    def shutdown_pool(self):
        """Shutdown connection pool (call on application exit)"""
        self.close()
        if self.pool:
            self.pool.closeall()
            self.pool = None
            logger.info("PostgreSQL connection pool closed")

    @staticmethod
    def _translate_placeholders(query: str) -> str:
        """Translate SQLite-style ? placeholders to PostgreSQL-style %s.

        Only replaces ? outside single-quoted string literals so that
        queries like ``WHERE col LIKE '%?%'`` are not corrupted.
        """
        result = []
        in_quote = False
        i = 0
        while i < len(query):
            char = query[i]
            if char == "'" and not in_quote:
                in_quote = True
                result.append(char)
            elif char == "'" and in_quote:
                # Handle SQL escaped quotes (''): stay in quote mode
                if i + 1 < len(query) and query[i + 1] == "'":
                    result.append("''")
                    i += 1  # skip the next quote
                else:
                    in_quote = False
                    result.append(char)
            elif char == "?" and not in_quote:
                result.append("%s")
            else:
                result.append(char)
            i += 1
        return "".join(result)

    def execute_query(self, query: str, params: Tuple = ()) -> List[dict]:
        """Execute SELECT query"""
        query = self._translate_placeholders(query)
        with self._borrow_connection() as conn:
            cursor = None
            try:
                cursor = conn.cursor()
                cursor.execute(query, params)
                results = cursor.fetchall()
                return results
            except psycopg2.Error:
                # Rollback to clear InFailedSqlTransaction state
                try:
                    conn.rollback()
                except psycopg2.Error:
                    pass
                raise
            finally:
                if cursor:
                    try:
                        cursor.close()
                    except psycopg2.Error:
                        pass

    def execute_write(
        self, query: str, params: Tuple = (), auto_commit: bool = True
    ) -> int:
        """Execute write operation

        Args:
            query: SQL query string
            params: Query parameters
            auto_commit: Whether to auto-commit (False when in explicit transaction)

        Returns:
            Number of affected rows
        """
        query = self._translate_placeholders(query)
        # Explicit transaction (auto_commit=False) keeps connection bound to thread
        if not auto_commit:
            conn = self.connect()
            cursor = None
            try:
                cursor = conn.cursor()
                cursor.execute(query, params)
                return cursor.rowcount
            finally:
                if cursor:
                    try:
                        cursor.close()
                    except psycopg2.Error:
                        pass

        with self._borrow_connection() as conn:
            cursor = None
            try:
                cursor = conn.cursor()
                cursor.execute(query, params)
                rowcount = cursor.rowcount
                conn.commit()
                return rowcount
            except psycopg2.Error:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    pass
                raise
            finally:
                if cursor:
                    try:
                        cursor.close()
                    except psycopg2.Error:
                        pass

    def execute_many(self, query: str, params_list: List[Tuple]) -> int:
        """Execute batch write operations"""
        query = self._translate_placeholders(query)
        with self._borrow_connection() as conn:
            cursor = None
            try:
                cursor = conn.cursor()
                cursor.executemany(query, params_list)
                rowcount = cursor.rowcount
                conn.commit()
                return rowcount
            except psycopg2.Error:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    pass
                raise
            finally:
                if cursor:
                    try:
                        cursor.close()
                    except psycopg2.Error:
                        pass

    @contextmanager
    def transaction(self):
        """Transaction context manager with automatic pool return."""
        was_held = self.connection is not None and not getattr(
            self.connection, "closed", False
        )
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"Transaction failed, rolling back: {e}")
            raise
        finally:
            if not was_held:
                self.close()

    def get_placeholder(self) -> str:
        """Get PostgreSQL parameter placeholder"""
        return "%s"


def _sqlite_file_is_plaintext(db_path):
    """Inspect an on-disk SQLite file's encryption shape.

    Returns True if it is an unencrypted SQLite database (begins with the
    standard 16-byte magic header), False if it exists but does not look like
    one (e.g. a SQLCipher-encrypted file, whose header is ciphertext), or None
    if there is nothing to inspect (missing or empty file — a fresh DB that
    will be created to match the configured mode).
    """
    try:
        p = Path(db_path)
        if not p.exists() or p.stat().st_size == 0:
            return None
        with open(p, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return None


def create_adapter(db_type: str, **config) -> DatabaseAdapter:
    """
    Factory function to create appropriate database adapter

    Args:
        db_type: 'sqlite' or 'postgresql'
        **config: Database-specific configuration

            For SQLite:
                - db_path: Path to database file
                - timeout: Connection timeout (default: 30.0)
                - check_same_thread: SQLite thread safety (default: True)

            For PostgreSQL:
                - host: Database host
                - port: Database port (default: 5432)
                - database: Database name
                - user: Database user
                - password: Database password
                - min_connections: Min pool size (default: 2)
                - max_connections: Max pool size (default: 10)

    Returns:
        DatabaseAdapter instance
    """
    if db_type.lower() == "sqlite":
        # Check if encryption is enabled
        if system_config.DB_ENCRYPTION_ENABLED and system_config.DB_ENCRYPTION_KEY:
            # Pre-flight: an existing UNENCRYPTED file would otherwise fail at
            # connect() with a cryptic SQLCipher "file is not a database" error.
            if _sqlite_file_is_plaintext(config["db_path"]) is True:
                raise RuntimeError(
                    f"Database mismatch: '{config['db_path']}' is an UNENCRYPTED "
                    "SQLite database, but DB_ENCRYPTION_ENABLED=true — the server "
                    "would fail to open it ('file is not a database').\n"
                    "Resolve one of:\n"
                    "  - Dev without encryption: set DB_ENCRYPTION_ENABLED=false in .env\n"
                    "  - Use encryption: move/delete this file and re-create it "
                    "encrypted (python -m database.init_db)."
                )
            # Lazy import to avoid circular dependency
            from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

            logger.info("Creating encrypted SQLite adapter")
            return EncryptedSQLiteAdapter(
                db_path=config["db_path"],
                encryption_key=system_config.DB_ENCRYPTION_KEY,
                timeout=config.get("timeout", 30.0),
                check_same_thread=config.get("check_same_thread", True),
                kdf_iter=system_config.DB_KDF_ITERATIONS,
            )
        else:
            # Fail closed: refuse to create an unencrypted database when
            # encryption is explicitly enabled. Silently falling back would
            # store student PII in plaintext — a FERPA violation.
            if system_config.DB_ENCRYPTION_ENABLED:
                raise RuntimeError(
                    "FERPA VIOLATION PREVENTED: DB_ENCRYPTION_ENABLED=true but "
                    "DB_ENCRYPTION_KEY is not set. Refusing to create an unencrypted "
                    "database that would store student data in plaintext. "
                    "Set DB_ENCRYPTION_KEY or disable DB_ENCRYPTION_ENABLED."
                )
            # Pre-flight: an existing ENCRYPTED file can't be read in plain mode.
            if _sqlite_file_is_plaintext(config["db_path"]) is False:
                raise RuntimeError(
                    f"Database mismatch: '{config['db_path']}' looks ENCRYPTED "
                    "(SQLCipher), but DB_ENCRYPTION_ENABLED is not enabled — the "
                    "server cannot read it.\n"
                    "Resolve one of:\n"
                    "  - Set DB_ENCRYPTION_ENABLED=true and DB_ENCRYPTION_KEY in .env\n"
                    "  - Move/delete this file and re-create it unencrypted "
                    "(python -m database.init_db)."
                )
            return SQLiteAdapter(
                db_path=config["db_path"],
                timeout=config.get("timeout", 30.0),
                check_same_thread=config.get("check_same_thread", True),
            )
    elif db_type.lower() == "postgresql":
        return PostgreSQLAdapter(
            host=config["host"],
            port=config.get("port", 5432),
            database=config["database"],
            user=config["user"],
            password=config["password"],
            min_connections=config.get("min_connections", 2),
            max_connections=config.get("max_connections", 10),
        )
    else:
        raise ValueError(
            f"Unsupported database type: {db_type}. Must be 'sqlite' or 'postgresql'"
        )
