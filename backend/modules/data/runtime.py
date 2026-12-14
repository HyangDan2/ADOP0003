"""Deployment-mode guard and SQLite contention helpers (R1.1 runtime, WO-R11-0003).

Gate A §6.20 asks for two things the R1.0 runtime left implicit:

* concurrency is **verified in the supported deployment mode** — one process, many
  threads, one SQLite file in WAL mode with ``BEGIN IMMEDIATE`` writes and a bounded
  busy timeout (see :mod:`backend.modules.data.db`), and
* **unsupported modes fail clearly** — a second *process* on the same SQLite file is
  not a supported mode (SQLite has no cross-process schema coordination for this
  engine, and every tool here assumes one writer process), so it is refused with an
  explanatory error instead of surfacing as a random ``database is locked`` or a lost
  update later.

The guard is an advisory ``flock`` on ``<db>.lock``:

* one process may open the same file many times (threads and tests rely on it) —
  re-entry is counted per resolved path inside this process,
* a different process gets :class:`DeploymentModeError` with the owning pid,
* ``AMRE_MULTI_PROCESS_SQLITE=1`` turns the guard into an explicit opt-in for
  operators who bring their own external locking; the mode is then recorded so the
  runtime report can state which mode a benchmark ran in, and
* ``:memory:`` databases and platforms without ``fcntl`` never take the lock.

A wait ending in ``sqlite3.OperationalError('database is locked')`` is retried a
bounded number of times (:func:`with_write_retry`) so a reader holding a snapshot or a
momentary writer does not turn into a 500 at the API boundary.
"""

from __future__ import annotations

import os
import random
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypeVar

__all__ = [
    "DeploymentModeError",
    "DeploymentInfo",
    "SingleProcessGuard",
    "LOCKED_MESSAGES",
    "is_locked_error",
    "with_write_retry",
    "write_retry_settings",
]

try:  # pragma: no cover - exercised only by the platform check
    import fcntl
except ImportError:  # pragma: no cover - Windows has no fcntl; the guard degrades
    fcntl = None  # type: ignore[assignment]

LOCKED_MESSAGES = (
    "database is locked",
    "database table is locked",
    "database schema is locked",
)

MULTI_PROCESS_ENV = "AMRE_MULTI_PROCESS_SQLITE"
RETRIES_ENV = "AMRE_SQLITE_WRITE_RETRIES"
BACKOFF_ENV = "AMRE_SQLITE_WRITE_BACKOFF_MS"

T = TypeVar("T")


class DeploymentModeError(RuntimeError):
    """Raised when the process layout is not a supported deployment mode.

    This is a *startup* error, not an API error: the app must refuse to start rather
    than serve half-locked data.
    """


@dataclass(frozen=True)
class DeploymentInfo:
    """What mode this database handle runs in (surfaced in the runtime report)."""

    mode: str
    guarded: bool
    lock_path: str | None
    detail: str


def _resolve(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


class SingleProcessGuard:
    """Counted, process-wide ``flock`` on the database lock file."""

    _held: dict[str, list[int]] = {}
    _mutex = threading.Lock()

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.key = _resolve(self.path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.info = self._acquire()

    # ------------------------------------------------------------------
    def _acquire(self) -> DeploymentInfo:
        if fcntl is None:  # pragma: no cover - no fcntl platform
            return DeploymentInfo(
                mode="single-process",
                guarded=False,
                lock_path=None,
                detail="fcntl is unavailable on this platform; the multi-process guard is not enforced",
            )
        if _truthy(os.environ.get(MULTI_PROCESS_ENV)):
            return DeploymentInfo(
                mode="multi-process-explicit",
                guarded=False,
                lock_path=str(self.lock_path),
                detail=(
                    f"{MULTI_PROCESS_ENV}=1: the process guard is disabled and the operator "
                    "guarantees an external lock; WAL + busy_timeout still apply"
                ),
            )
        with self._mutex:
            holders = self._held.get(self.key)
            if holders is not None:
                holders[0] += 1
                return DeploymentInfo(
                    mode="single-process",
                    guarded=True,
                    lock_path=str(self.lock_path),
                    detail="re-entrant open inside the owning process",
                )
            handle = self._lock_file()
            self._held[self.key] = [1]
            self._handle = handle
        return DeploymentInfo(
            mode="single-process",
            guarded=True,
            lock_path=str(self.lock_path),
            detail=f"flock held by pid {os.getpid()}",
        )

    def _lock_file(self):  # type: ignore[no-untyped-def]
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            owner = _read_owner(handle)
            handle.close()
            raise DeploymentModeError(
                "unsupported deployment mode: another process already owns this SQLite "
                f"database ({self.key}; lock file {self.lock_path}"
                + (f"; pid {owner}" if owner else "")
                + "). The data engine supports one writer process with many threads "
                "(WAL + BEGIN IMMEDIATE). Start a single uvicorn worker, or set "
                f"{MULTI_PROCESS_ENV}=1 only when an external lock guarantees one writer."
            ) from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n{time.time():.3f}\n")
            handle.flush()
        except OSError:  # pragma: no cover - informational only
            pass
        return handle

    # ------------------------------------------------------------------
    def release(self) -> None:
        if fcntl is None:  # pragma: no cover - no fcntl platform
            return
        with self._mutex:
            holders = self._held.get(self.key)
            if holders is None:
                return
            holders[0] -= 1
            if holders[0] > 0:
                return
            self._held.pop(self.key, None)
            handle = getattr(self, "_handle", None)
            if handle is None:  # pragma: no cover - defensive
                return
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:  # pragma: no cover - best effort
                pass
            try:
                handle.close()
            except OSError:  # pragma: no cover - best effort
                pass


def _read_owner(handle) -> str | None:  # type: ignore[no-untyped-def]
    try:
        handle.seek(0)
        text = handle.read().strip().splitlines()
        return text[0].strip() if text and text[0].strip() else None
    except OSError:  # pragma: no cover - informational only
        return None


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def is_locked_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    message = str(exc).lower()
    return any(token in message for token in LOCKED_MESSAGES)


def write_retry_settings() -> tuple[int, float]:
    """(attempts, backoff seconds) for a locked write, from the environment."""

    try:
        attempts = int(os.environ.get(RETRIES_ENV, "6"))
    except ValueError:
        attempts = 6
    try:
        backoff = float(os.environ.get(BACKOFF_ENV, "40")) / 1000.0
    except ValueError:
        backoff = 0.04
    return max(1, attempts), max(0.0, backoff)


def with_write_retry(
    operation: Callable[[], T],
    *,
    attempts: int | None = None,
    backoff: float | None = None,
) -> T:
    """Run ``operation`` again on a locked database, with a bounded, jittered wait."""

    tries, delay = write_retry_settings()
    if attempts is not None:
        tries = max(1, attempts)
    if backoff is not None:
        delay = max(0.0, backoff)
    last: BaseException | None = None
    for attempt in range(1, tries + 1):
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            if not is_locked_error(exc):
                raise
            last = exc
            if attempt == tries:
                break
            time.sleep(delay * attempt + random.uniform(0.0, delay / 2.0))
    assert last is not None
    raise last
