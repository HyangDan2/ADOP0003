"""Connection, transaction and migration management for the WO-0001 Data Engine.

Design notes
------------
* One SQLite file per engine (``:memory:`` is supported through a shared-cache URI
  and a keeper connection, which keeps unit tests fast).
* WAL journaling + ``busy_timeout`` give multi-threaded readers and a single
  writer without lost updates; write transactions use ``BEGIN IMMEDIATE`` so lock
  acquisition happens up front instead of failing at COMMIT.
* Nested writes use SAVEPOINTs, which is what lets ``import_dataset`` write rows,
  create a snapshot and record history inside one atomic transaction.
* All timestamps are stored as timezone-aware UTC ISO-8601 with microseconds, so
  lexical ORDER BY is chronological.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .runtime import (
    DeploymentInfo,
    SingleProcessGuard,
    is_locked_error,
    write_retry_settings,
)
from .schema import MIGRATIONS

DEFAULT_BUSY_TIMEOUT_MS = 15_000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(value: datetime) -> str:
    """Serialise a timezone-aware datetime as UTC ISO-8601 (microseconds)."""
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def from_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class _TxState(threading.local):
    def __init__(self) -> None:
        self.depth = 0


class Database:
    """Thin, thread-aware wrapper around one SQLite database."""

    def __init__(
        self,
        path: str | Path,
        *,
        busy_timeout_ms: int | None = None,
        wal: bool = True,
        migrate: bool = True,
    ) -> None:
        raw = str(path)
        self.is_memory = raw == ":memory:" or raw.startswith("file:")
        self.path = raw
        self._uri: str | None = None
        if self.is_memory:
            self._uri = f"file:amre_mem_{uuid.uuid4().hex}?mode=memory&cache=shared"
        else:
            resolved = Path(raw).expanduser()
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self.path = str(resolved)
        timeout = busy_timeout_ms
        if timeout is None:
            timeout = int(os.environ.get("AMRE_SQLITE_BUSY_TIMEOUT_MS", DEFAULT_BUSY_TIMEOUT_MS))
        self.busy_timeout_ms = max(1000, timeout)
        self.wal = wal and not self.is_memory
        self._lock = threading.Lock()
        self._local = threading.local()
        self._tx = _TxState()
        self._connections: list[sqlite3.Connection] = []
        self._keeper: sqlite3.Connection | None = None
        self._closed = False
        # One writer process per SQLite file (R1.1 runtime, Gate A §6.20). A second
        # process fails here with an explanation instead of corrupting or silently
        # losing an update later; re-entrant opens in this process are counted.
        self._guard: SingleProcessGuard | None = (
            SingleProcessGuard(self.path) if not self.is_memory else None
        )
        self._write_attempts, self._write_backoff = write_retry_settings()
        if self.is_memory:
            # Keeps the shared in-memory database alive after the first thread ends.
            self._keeper = self._connect()
        if migrate:
            try:
                self.migrate()
            except BaseException:
                self.close()
                raise

    # ------------------------------------------------------------------
    # connections
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        kwargs = dict(
            isolation_level=None,
            check_same_thread=False,
            timeout=self.busy_timeout_ms / 1000.0,
        )
        if self._uri is not None:
            conn = sqlite3.connect(self._uri, uri=True, **kwargs)
        else:
            conn = sqlite3.connect(self.path, **kwargs)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        conn.execute("PRAGMA synchronous = NORMAL")
        if self.wal:
            conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def connection(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("database is closed")
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    # ------------------------------------------------------------------
    # migrations
    # ------------------------------------------------------------------
    def migrate(self) -> None:
        conn = self.connection()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version     INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at  TEXT NOT NULL
            )
            """
        )
        applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        for migration in MIGRATIONS:
            if migration.version in applied:
                continue
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in migration.statements:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, description, applied_at) VALUES (?, ?, ?)",
                    (migration.version, migration.description, to_iso(utcnow())),
                )
                conn.execute(f"PRAGMA user_version = {migration.version}")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        self._write_meta(conn, "engine_schema_version", str(MIGRATIONS[-1].version))

    @staticmethod
    def _write_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO engine_meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def meta(self, key: str, default: str | None = None) -> str | None:
        row = self.connection().execute(
            "SELECT value FROM engine_meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    # ------------------------------------------------------------------
    # transactions
    # ------------------------------------------------------------------
    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Atomic write transaction; nested calls become SAVEPOINTs.

        An outer transaction acquires the write lock with ``BEGIN IMMEDIATE``; when the
        lock cannot be taken inside ``busy_timeout`` the acquisition is retried with a
        bounded, jittered backoff (R1.1 runtime) instead of failing the request.
        """
        conn = self.connection()
        depth = self._tx.depth
        savepoint = None
        if depth == 0:
            self._begin_immediate(conn)
        else:
            savepoint = f"amre_sp_{depth}"
            conn.execute(f"SAVEPOINT {savepoint}")
        self._tx.depth = depth + 1
        try:
            yield conn
        except BaseException:
            self._tx.depth = depth
            if savepoint is None:
                conn.rollback()
            else:
                conn.execute(f"ROLLBACK TO {savepoint}")
                conn.execute(f"RELEASE {savepoint}")
            raise
        else:
            self._tx.depth = depth
            if savepoint is None:
                conn.commit()
            else:
                conn.execute(f"RELEASE {savepoint}")

    @contextmanager
    def read_transaction(self) -> Iterator[sqlite3.Connection]:
        """Consistent read snapshot across several SELECTs.

        Never open a write transaction inside this context: the engine calls it
        only around pure reads, and a write inside would be rolled back with the
        read snapshot.
        """
        conn = self.connection()
        if self._tx.depth > 0:
            yield conn
            return
        conn.execute("BEGIN")
        try:
            yield conn
        finally:
            conn.rollback()

    def in_transaction(self) -> bool:
        return self._tx.depth > 0

    def _begin_immediate(self, conn: sqlite3.Connection) -> None:
        attempts = self._write_attempts
        delay = self._write_backoff
        for attempt in range(1, attempts + 1):
            try:
                conn.execute("BEGIN IMMEDIATE")
                return
            except sqlite3.OperationalError as exc:
                if not is_locked_error(exc) or attempt == attempts:
                    raise
                time.sleep(delay * attempt)

    # ------------------------------------------------------------------
    # deployment mode
    # ------------------------------------------------------------------
    def deployment_info(self) -> DeploymentInfo:
        """How this handle is allowed to run (single process, guarded or explicit)."""
        if self._guard is not None:
            return self._guard.info
        return DeploymentInfo(
            mode="in-memory",
            guarded=False,
            lock_path=None,
            detail="shared-cache in-memory database; one process by construction",
        )

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for conn in self._connections:
            try:
                conn.close()
            except sqlite3.Error:  # pragma: no cover - best effort
                pass
        self._connections.clear()
        if self._keeper is not None:
            self._keeper.close()
            self._keeper = None
        if self._guard is not None:
            self._guard.release()
            self._guard = None

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # diagnostics
    # ------------------------------------------------------------------
    def journal_mode(self) -> str:
        return str(self.connection().execute("PRAGMA journal_mode").fetchone()[0])

    def schema_version(self) -> int:
        return int(self.connection().execute("PRAGMA user_version").fetchone()[0])

    def table_names(self) -> list[str]:
        rows = self.connection().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
        return [row["name"] for row in rows]


__all__ = ["Database", "DEFAULT_BUSY_TIMEOUT_MS", "utcnow", "to_iso", "from_iso"]
