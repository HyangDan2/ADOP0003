"""``idempotency_key`` handling for update requests (R1.1, WO-R11-0003).

The R1.0 engine deduplicated only *identical content* and only while it still held the
mapping in memory, so a replay after a restart started a second job and two concurrent
posts could both pass the check. Gate A §6.9 and Gate B §6 f ask for the contract's
``idempotency_key`` to mean "one key → one job" across restarts and threads.

This coordinator sits in front of ``AdaptiveEngineProtocol.request_update``:

1. **Reserve** the key in SQLite (:class:`UpdateIdempotencyStore`). The primary key is
   the arbiter, so two threads racing on one key produce exactly one winner.
2. **Winner**: call the engine once, bind the created job id to the key, and record the
   request parameters the engine does not copy itself (``idempotency_key``,
   ``forgetting_factor``, ``window_size``, ``learning_rate``) on the job in the adaptive
   state — the R1.1 contract makes them part of the job record (Gate A §8.2 #4).
3. **Loser / replay**: if the key is bound, return the existing job without executing
   anything. A key used for a *different* project or a *different* request body is a
   conflict (409), not a silent second job.
4. A reservation whose job never appeared (process died between reserve and bind) is
   purged at startup, so the key is usable again instead of being stuck forever.

The engine's own content-hash dedupe stays in force: the two layers overlap on purpose
(one is a client contract, the other protects the engine from double work).
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from backend.core.contracts.dto import UpdateRequest
from backend.core.contracts.entities import UpdateJob
from backend.core.contracts.errors import ConflictError, detail
from backend.core.contracts.ids import content_hash
from backend.core.contracts.protocols import AdaptiveEngineProtocol
from backend.modules.data.idempotency import UpdateIdempotencyStore

__all__ = ["UpdateRequestIdempotency", "request_digest"]

_REQUEST_PARAMETERS = ("idempotency_key", "forgetting_factor", "window_size", "learning_rate")

# How long a duplicate request waits for the winner to bind its job before answering
# 409. Binding happens right after the engine queues the job (no training runs here),
# so this is a race window, not a wait for work.
WAIT_ENV = "AMRE_IDEMPOTENCY_WAIT_SECONDS"
DEFAULT_WAIT_SECONDS = 5.0
POLL_SECONDS = 0.02


def _wait_seconds() -> float:
    try:
        value = float(os.environ.get(WAIT_ENV, str(DEFAULT_WAIT_SECONDS)))
    except ValueError:
        return DEFAULT_WAIT_SECONDS
    return max(0.0, min(value, 30.0))


def request_digest(project_id: str, payload: UpdateRequest) -> str:
    """Identity of one API request, independent of the key that carries it."""

    return content_hash(
        {"project_id": project_id, "request": payload.model_dump(mode="json")}
    )


class UpdateRequestIdempotency:
    """One key → one job, durable and race-safe."""

    def __init__(self, adaptive: AdaptiveEngineProtocol, store: UpdateIdempotencyStore) -> None:
        self.adaptive = adaptive
        self.store = store
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def request_update(self, project_id: str, payload: UpdateRequest) -> tuple[UpdateJob, bool]:
        """Returns ``(job, created)``; ``created`` is False for a replay."""

        key = payload.idempotency_key
        if not key:
            return self.adaptive.request_update(project_id, payload), True

        digest = request_digest(project_id, payload)
        record, owned = self.store.reserve(key, project_id=project_id, request_digest=digest)
        if not owned:
            return self._replay(record, project_id=project_id, digest=digest)

        try:
            job = self.adaptive.request_update(project_id, payload)
        except BaseException:
            self.store.release(key)
            raise
        self.store.bind(key, job.job_id)
        return self._annotate(job, payload), True

    def purge_incomplete(self) -> int:
        """Startup: drop reservations that never produced a bound job."""

        return self.store.purge_reserved()

    # ------------------------------------------------------------------
    def _replay(self, record, *, project_id: str, digest: str) -> tuple[UpdateJob, bool]:  # type: ignore[no-untyped-def]
        if record.project_id != project_id:
            raise ConflictError(
                "this idempotency_key was already used by another project",
                details=[
                    detail("idempotency_key", f"bound to project {record.project_id}"),
                    detail("project_id", project_id),
                ],
            )
        if record.request_digest != digest:
            raise ConflictError(
                "this idempotency_key was already used for a different update request",
                details=[
                    detail("idempotency_key", "request body differs from the first use"),
                    detail("state", record.state),
                ],
            )
        if record.job_id is None:
            # Reserved by a live request that has not bound its job yet: wait for that
            # binding instead of running a second job. Binding happens immediately after
            # the engine queues the job, so this is a race window, not a slow task.
            deadline = time.monotonic() + _wait_seconds()
            while record.job_id is None and time.monotonic() < deadline:
                time.sleep(POLL_SECONDS)
                fresh = self.store.get(record.key)
                if fresh is None:
                    raise ConflictError(
                        "the reservation for this idempotency_key was released; retry the request",
                        details=[detail("idempotency_key", "reservation no longer exists")],
                    )
                record = fresh
            if record.job_id is None:
                raise ConflictError(
                    "an update job for this idempotency_key is still being created; retry the request",
                    details=[detail("idempotency_key", "reservation is not bound yet")],
                )
        job = self.adaptive.get_job_status(record.job_id)
        return self._annotate(job, None), False

    def _annotate(self, job: UpdateJob, payload: UpdateRequest | None) -> UpdateJob:
        """Record R1.1 request parameters on the job (persisted with the state)."""

        state = getattr(self.adaptive, "state", None)
        repository = getattr(self.adaptive, "repository", None)
        if state is None or not hasattr(state, "jobs"):
            return job
        changes: dict[str, Any] = {}
        if payload is not None:
            for name in _REQUEST_PARAMETERS:
                value = getattr(payload, name, None)
                if value is not None and job.model_dump().get(name) is None:
                    changes[name] = value
        if not changes:
            return job
        updated = job.model_copy(update=changes)
        state.jobs[updated.job_id] = updated
        if repository is not None:
            repository.save(state)
        return updated
