"""R2 B0.1 — SQLite connection, transaction and migration layer.

Ported from the R1.0 reuse asset **R-01** (``backend/modules/data/db.py`` at pinned
SHA ``20e96fc8af5ed12cb0ef2cddc75813f50e07d953``, see
``r2/docs/REUSABLE_ENGINE_INVENTORY.md``). The mechanism is kept exactly as it was
independently verified there, because it is the part that carries the reliability
claims:

* one SQLite file per store (``:memory:`` through a shared-cache URI + keeper);
* WAL journaling and ``busy_timeout`` so readers do not block the single writer;
* ``BEGIN IMMEDIATE`` write transactions — the lock is taken up front instead of
  failing at COMMIT;
* nested writes become ``SAVEPOINTs``, so one operation can write rows, its undo
  record, its snapshots and its history entry atomically;
* thread-local connections;
* timezone-aware UTC ISO-8601 timestamps with microseconds, so lexical ``ORDER BY``
  is chronological.

What differs from R-01 is *only* the DDL it runs: the migration list is injected by
the caller (``r2.backend.storage.schema``), so no R1.x data model (projects ·
factors · responses · combinations · measurements) is carried into R2 (CO-0005 §0
forbids reshaping the compounding domain into price data). No R1.x module is
imported at runtime — ``r2/`` stays independent of the frozen ``backend/`` tree.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Sequence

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


@dataclass(frozen=True)
class Migration:
    """One forward-only schema step (R-02 mechanism)."""

    version: int
    description: str
    statements: tuple[str, ...]


class _TxState(threading.local):
    def __init__(self) -> None:
        self.depth = 0


class Database:
    """Thin, thread-aware wrapper around one SQLite database."""

    def __init__(
        self,
        path: str | Path,
        *,
        migrations: Sequence[Migration] = (),
        busy_timeout_ms: int | None = None,
        wal: bool = True,
        migrate: bool = True,
        overridable_paths: Iterable[str | Path] | None = None,
    ) -> None:
        raw = str(path)
        self.is_memory = raw == ":memory:" or raw.startswith("file:")
        self.path = raw
        self._uri: str | None = None
        if self.is_memory:
            self._uri = f"file:r2_mem_{uuid.uuid4().hex}?mode=memory&cache=shared"
        else:
            resolved = Path(raw).expanduser().resolve()
            resolved.parent.mkdir(parents=True, exist_ok=True)
            for guarded in overridable_paths or ():
                guard_dir = Path(guarded).expanduser().resolve()
                if resolved == guard_dir or resolved.is_relative_to(guard_dir):
                    raise ValueError(f"refusing to open a database inside the source tree: {resolved}")
            self.path = str(resolved)
        timeout = busy_timeout_ms
        if timeout is None:
            timeout = int(os.environ.get("R2_SQLITE_BUSY_TIMEOUT_MS", DEFAULT_BUSY_TIMEOUT_MS))
        self.busy_timeout_ms = max(1000, timeout)
        self.wal = wal and not self.is_memory
        self.migrations: tuple[Migration, ...] = tuple(migrations)
        self._lock = threading.Lock()
        self._local = threading.local()
        self._tx = _TxState()
        self._connections: list[sqlite3.Connection] = []
        self._keeper: sqlite3.Connection | None = None
        self._closed = False
        if self.is_memory:
            # Keeps the shared in-memory database alive after the first thread ends.
            self._keeper = self._connect()
        if migrate:
            self.migrate()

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
        # 참조 무결성 (WO-R2-B01-0001 §4): a BOM line or a price observation can
        # never point at a part that does not exist.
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
    def migrate(self) -> list[int]:
        """Apply pending migrations forward-only; re-running is a no-op."""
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
        fresh: list[int] = []
        for migration in self.migrations:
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
            fresh.append(migration.version)
        if self.migrations and self.table_exists("r2_meta"):
            self.write_meta(conn, "engine_schema_version", str(self.migrations[-1].version))
        return fresh

    def table_exists(self, name: str) -> bool:
        row = self.connection().execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        return row is not None

    @staticmethod
    def write_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO r2_meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def meta(self, key: str, default: str | None = None) -> str | None:
        if not self.table_exists("r2_meta"):
            return default
        row = self.connection().execute("SELECT value FROM r2_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    # ------------------------------------------------------------------
    # transactions
    # ------------------------------------------------------------------
    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Atomic write transaction; nested calls become SAVEPOINTs."""
        conn = self.connection()
        depth = self._tx.depth
        savepoint = None
        if depth == 0:
            conn.execute("BEGIN IMMEDIATE")
        else:
            savepoint = f"r2_sp_{depth}"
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
        """Consistent read snapshot across several SELECTs."""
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

    def applied_migrations(self) -> list[dict[str, str]]:
        rows = self.connection().execute(
            "SELECT version, description, applied_at FROM schema_migrations ORDER BY version"
        )
        return [
            {"version": str(row["version"]), "description": row["description"], "applied_at": row["applied_at"]}
            for row in rows
        ]

    def table_names(self) -> list[str]:
        rows = self.connection().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
        return [row["name"] for row in rows]

    def foreign_keys_enabled(self) -> bool:
        return bool(self.connection().execute("PRAGMA foreign_keys").fetchone()[0])

    def count(self, table: str, where: str = "", params: Sequence[object] = ()) -> int:
        clause = f" WHERE {where}" if where else ""
        row = self.connection().execute(f"SELECT count(*) AS n FROM {table}{clause}", tuple(params)).fetchone()
        return int(row["n"])


__all__ = [
    "Database",
    "Migration",
    "DEFAULT_BUSY_TIMEOUT_MS",
    "utcnow",
    "to_iso",
    "from_iso",
]
