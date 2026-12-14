"""Persistent update-request idempotency keys (R1.1 runtime, WO-R11-0003).

Gate B §6 a/e and Gate A §6.9 require that re-sending an update request with the same
``idempotency_key`` never starts a second job, that the answer survives a restart, and
that a crash between "key accepted" and "job created" cannot strand the key.

The key lives in SQLite, next to the project data, for three reasons:

* durability across restarts (the R1.0 engine kept request identity only in memory and
  only as a content hash, so a replay after a restart started a new job),
* the primary key is the arbiter for two threads racing on the same key — the loser
  reads the winner's row instead of creating a second job, and
* the reservation is a separate state (``RESERVED`` → ``BOUND``), so the crash window
  is explicit: a ``RESERVED`` row is purged at startup because no job can exist for it.

Nothing here knows about jobs beyond their id; the API layer owns the decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .db import Database, to_iso, utcnow

__all__ = ["IdempotencyRecord", "UpdateIdempotencyStore", "RESERVED", "BOUND"]

RESERVED = "RESERVED"
BOUND = "BOUND"


@dataclass(frozen=True)
class IdempotencyRecord:
    key: str
    project_id: str
    request_digest: str
    job_id: str | None
    state: str
    created_at: datetime
    updated_at: datetime


def _record(row) -> IdempotencyRecord:  # type: ignore[no-untyped-def]
    return IdempotencyRecord(
        key=row["idempotency_key"],
        project_id=row["project_id"],
        request_digest=row["request_digest"],
        job_id=row["job_id"],
        state=row["state"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class UpdateIdempotencyStore:
    """``idempotency_key`` → update job, durable and race-safe."""

    def __init__(self, database: Database) -> None:
        self.db = database

    # ------------------------------------------------------------------
    def get(self, key: str) -> IdempotencyRecord | None:
        with self.db.read_transaction() as conn:
            row = conn.execute(
                "SELECT * FROM request_idempotency WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return _record(row) if row else None

    def reserve(self, key: str, *, project_id: str, request_digest: str) -> tuple[IdempotencyRecord, bool]:
        """Claim ``key`` for ``request_digest``; returns the row and whether we own it."""

        now = to_iso(utcnow())
        with self.db.write() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO request_idempotency("
                " idempotency_key, project_id, request_digest, job_id, state, created_at, updated_at"
                ") VALUES (?, ?, ?, NULL, ?, ?, ?)",
                (key, project_id, request_digest, RESERVED, now, now),
            )
            owned = cursor.rowcount == 1
            row = conn.execute(
                "SELECT * FROM request_idempotency WHERE idempotency_key = ?", (key,)
            ).fetchone()
        if row is None:  # pragma: no cover - the row we just inserted must exist
            raise RuntimeError(f"idempotency reservation for {key!r} vanished")
        return _record(row), owned

    def bind(self, key: str, job_id: str) -> IdempotencyRecord:
        """Attach the created job to a reservation (``RESERVED`` → ``BOUND``)."""

        now = to_iso(utcnow())
        with self.db.write() as conn:
            conn.execute(
                "UPDATE request_idempotency SET job_id = ?, state = ?, updated_at = ? "
                "WHERE idempotency_key = ?",
                (job_id, BOUND, now, key),
            )
            row = conn.execute(
                "SELECT * FROM request_idempotency WHERE idempotency_key = ?", (key,)
            ).fetchone()
        if row is None:  # pragma: no cover - bind is called on a reserved key
            raise RuntimeError(f"idempotency key {key!r} disappeared before binding")
        return _record(row)

    def release(self, key: str) -> bool:
        """Drop an unbound reservation (the request failed before a job existed)."""

        with self.db.write() as conn:
            cursor = conn.execute(
                "DELETE FROM request_idempotency WHERE idempotency_key = ? AND job_id IS NULL",
                (key,),
            )
        return cursor.rowcount > 0

    def purge_reserved(self, *, older_than_seconds: float = 0.0) -> int:
        """Delete reservations no job was ever bound to (restart recovery)."""

        cutoff = to_iso(utcnow() - timedelta(seconds=max(0.0, older_than_seconds)))
        with self.db.write() as conn:
            cursor = conn.execute(
                "DELETE FROM request_idempotency WHERE job_id IS NULL AND created_at <= ?",
                (cutoff,),
            )
        return cursor.rowcount

    def keys_for_project(self, project_id: str) -> list[IdempotencyRecord]:
        with self.db.read_transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM request_idempotency WHERE project_id = ? "
                "ORDER BY created_at ASC, idempotency_key ASC",
                (project_id,),
            ).fetchall()
        return [_record(row) for row in rows]

    def count(self) -> int:
        with self.db.read_transaction() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM request_idempotency").fetchone()
        return int(row["n"])
