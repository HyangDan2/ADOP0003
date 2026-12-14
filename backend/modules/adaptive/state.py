"""Durable state of the adaptive engine (jobs, lifecycle, snapshots, history).

WO-0003 A07 requires that a forced stop and restart never leaves a half-updated
production model or prediction set. Every commit therefore writes *one* document
containing the job record, the model lifecycle overlay, the active-model pointer and
the active prediction-snapshot pointer, using ``write temp → fsync → os.replace``:

* the replacement is atomic on POSIX, so a reader never sees a partial document,
* the previous document is kept as ``.bak`` and used when the main file is corrupt,
* promotion/rollback become a single commit — there is no window in which the ACTIVE
  model and its predictions disagree.

The state is process-local by design (single-user, closed network); the file only
makes it survive a restart. Multi-process deployment would swap this repository for a
transactional store without touching the protocol (Architecture §10).
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from backend.core.contracts.entities import UpdateJob

from .config import EngineSettings
from .records import (
    ChangeEvent,
    DatasetFingerprint,
    JobMetrics,
    ModelRecord,
    PredictionSnapshot,
    PromotionGateReport,
    UpdateImpactReport,
    WorkflowTrace,
)

STATE_SCHEMA = "amre-adaptive-state/1"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AdaptiveState:
    """In-memory view of the persisted adaptive state."""

    jobs: dict[str, UpdateJob] = field(default_factory=dict)
    models: dict[str, ModelRecord] = field(default_factory=dict)
    active: dict[str, str] = field(default_factory=dict)
    active_initialized: set[str] = field(default_factory=set)
    prediction_snapshots: dict[str, PredictionSnapshot] = field(default_factory=dict)
    active_prediction_snapshot: dict[str, str] = field(default_factory=dict)
    gate_reports: dict[str, PromotionGateReport] = field(default_factory=dict)
    impacts: dict[str, UpdateImpactReport] = field(default_factory=dict)
    auto_policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: WO-R11-0001: outcome of the controlled comparison per strategy value. A strategy
    #: recorded as ``rejected`` is refused by ``request_update`` until it is re-evaluated.
    strategy_verdicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Header of the comparison that produced the verdicts (rows, seed, criteria).
    strategy_report: dict[str, Any] = field(default_factory=dict)
    change_events: list[ChangeEvent] = field(default_factory=list)
    sequence: int = 0
    idempotency: dict[str, str] = field(default_factory=dict)
    fingerprints: dict[str, list[tuple[str, DatasetFingerprint]]] = field(default_factory=dict)
    traces: dict[str, WorkflowTrace] = field(default_factory=dict)
    metrics: dict[str, JobMetrics] = field(default_factory=dict)
    running: dict[str, str] = field(default_factory=dict)
    recovered_jobs: list[str] = field(default_factory=list)

    # -- helpers ---------------------------------------------------------
    def next_sequence(self) -> int:
        self.sequence += 1
        return self.sequence

    def append_event(
        self,
        *,
        project_id: str,
        event_type: str,
        message: str,
        job_id: str | None = None,
        model_version_id: str | None = None,
        base_model_version_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        at: str | None = None,
    ) -> ChangeEvent:
        event = ChangeEvent(
            sequence=self.next_sequence(),
            at=at or utcnow().isoformat(),
            project_id=project_id,
            event_type=event_type,
            message=message,
            job_id=job_id,
            model_version_id=model_version_id,
            base_model_version_id=base_model_version_id,
            detail=dict(detail or {}),
        )
        self.change_events.append(event)
        return event

    def jobs_of(self, project_id: str) -> list[UpdateJob]:
        return [job for job in self.jobs.values() if job.project_id == project_id]

    def record_fingerprint(
        self, project_id: str, job_id: str, fingerprint: DatasetFingerprint, limit: int
    ) -> None:
        entries = [item for item in self.fingerprints.get(project_id, []) if item[0] != job_id]
        entries.append((job_id, fingerprint))
        self.fingerprints[project_id] = entries[-limit:]

    def previous_fingerprint(self, project_id: str, job_id: str) -> DatasetFingerprint | None:
        for stored_job_id, fingerprint in reversed(self.fingerprints.get(project_id, [])):
            if stored_job_id != job_id:
                return fingerprint
        return None

    def prune(self, settings: EngineSettings) -> None:
        if len(self.change_events) > settings.max_change_events:
            self.change_events = self.change_events[-settings.max_change_events :]
        terminal = {"SUCCEEDED", "FAILED", "CANCELLED"}
        by_project: dict[str, list[UpdateJob]] = {}
        for job in self.jobs.values():
            by_project.setdefault(job.project_id, []).append(job)
        for project_id, jobs in by_project.items():
            if len(jobs) <= settings.max_jobs_per_project:
                continue
            jobs.sort(key=lambda item: (item.requested_at, item.job_id))
            keep = {job.job_id for job in jobs[-settings.max_jobs_per_project :]}
            for job in jobs:
                if job.job_id in keep or job.status.value not in terminal:
                    continue
                self.jobs.pop(job.job_id, None)
                self.traces.pop(job.job_id, None)
                self.metrics.pop(job.job_id, None)
        live = set(self.jobs)
        self.idempotency = {key: value for key, value in self.idempotency.items() if value in live}

    # -- serialisation ---------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": STATE_SCHEMA,
            "saved_at": utcnow().isoformat(),
            "sequence": self.sequence,
            "jobs": {key: value.model_dump(mode="json") for key, value in self.jobs.items()},
            "models": {key: value.to_dict() for key, value in self.models.items()},
            "active": dict(self.active),
            "active_initialized": sorted(self.active_initialized),
            "prediction_snapshots": {
                key: value.to_dict() for key, value in self.prediction_snapshots.items()
            },
            "active_prediction_snapshot": dict(self.active_prediction_snapshot),
            "gate_reports": {key: value.to_dict() for key, value in self.gate_reports.items()},
            "impacts": {key: value.to_dict() for key, value in self.impacts.items()},
            "auto_policies": {key: dict(value) for key, value in self.auto_policies.items()},
            "strategy_verdicts": {
                key: dict(value) for key, value in self.strategy_verdicts.items()
            },
            "strategy_report": dict(self.strategy_report),
            "change_events": [event.to_dict() for event in self.change_events],
            "idempotency": dict(self.idempotency),
            "fingerprints": {
                project_id: [
                    {"job_id": job_id, "fingerprint": fingerprint.to_dict()}
                    for job_id, fingerprint in entries
                ]
                for project_id, entries in self.fingerprints.items()
            },
            "traces": {key: value.to_dict() for key, value in self.traces.items()},
            "metrics": {key: value.to_dict() for key, value in self.metrics.items()},
            "running": dict(self.running),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "AdaptiveState":
        schema = document.get("schema")
        if schema != STATE_SCHEMA:
            raise ValueError(f"unsupported adaptive state schema: {schema!r}")
        state = cls(sequence=int(document.get("sequence", 0)))
        for key, value in dict(document.get("jobs") or {}).items():
            state.jobs[str(key)] = UpdateJob.model_validate(value)
        for key, value in dict(document.get("models") or {}).items():
            state.models[str(key)] = ModelRecord.from_dict(value)
        state.active = {str(k): str(v) for k, v in dict(document.get("active") or {}).items()}
        state.active_initialized = {
            str(item) for item in document.get("active_initialized", [])
        }
        for key, value in dict(document.get("prediction_snapshots") or {}).items():
            state.prediction_snapshots[str(key)] = PredictionSnapshot.from_dict(value)
        state.active_prediction_snapshot = {
            str(k): str(v) for k, v in dict(document.get("active_prediction_snapshot") or {}).items()
        }
        for key, value in dict(document.get("gate_reports") or {}).items():
            state.gate_reports[str(key)] = PromotionGateReport.from_dict(value)
        for key, value in dict(document.get("impacts") or {}).items():
            state.impacts[str(key)] = UpdateImpactReport.from_dict(value)
        state.auto_policies = {
            str(k): dict(v) for k, v in dict(document.get("auto_policies") or {}).items()
        }
        state.strategy_verdicts = {
            str(k): dict(v) for k, v in dict(document.get("strategy_verdicts") or {}).items()
        }
        state.strategy_report = dict(document.get("strategy_report") or {})
        state.change_events = [
            ChangeEvent.from_dict(item) for item in document.get("change_events", [])
        ]
        state.idempotency = {
            str(k): str(v) for k, v in dict(document.get("idempotency") or {}).items()
        }
        for project_id, entries in dict(document.get("fingerprints") or {}).items():
            state.fingerprints[str(project_id)] = [
                (str(item["job_id"]), DatasetFingerprint.from_dict(item["fingerprint"]))
                for item in entries
            ]
        for key, value in dict(document.get("traces") or {}).items():
            state.traces[str(key)] = WorkflowTrace.from_dict(value)
        for key, value in dict(document.get("metrics") or {}).items():
            state.metrics[str(key)] = JobMetrics.from_dict(value)
        state.running = {str(k): str(v) for k, v in dict(document.get("running") or {}).items()}
        return state


class StateRepository:
    """Atomic, crash-tolerant persistence of :class:`AdaptiveState`."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.lock = threading.RLock()

    @property
    def durable(self) -> bool:
        return self.path is not None

    def load(self) -> AdaptiveState:
        with self.lock:
            if self.path is None:
                return AdaptiveState()
            for candidate in (self.path, self._backup_path(self.path)):
                if not candidate.exists():
                    continue
                try:
                    document = json.loads(candidate.read_text(encoding="utf-8"))
                    return AdaptiveState.from_dict(document)
                except Exception:  # noqa: BLE001 - a corrupt file must not brick the engine
                    self._quarantine(candidate)
            return AdaptiveState()

    def save(self, state: AdaptiveState) -> None:
        with self.lock:
            if self.path is None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(state.to_dict(), ensure_ascii=False, sort_keys=False)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            with open(temporary, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if self.path.exists():
                try:
                    shutil.copyfile(self.path, self._backup_path(self.path))
                except OSError:  # pragma: no cover - best effort backup
                    pass
            os.replace(temporary, self.path)

    @staticmethod
    def _backup_path(path: Path) -> Path:
        return path.with_suffix(path.suffix + ".bak")

    def _quarantine(self, path: Path) -> None:
        stamp = utcnow().strftime("%Y%m%dT%H%M%S%f")
        target = path.with_suffix(path.suffix + f".corrupt-{stamp}")
        try:
            os.replace(path, target)
        except OSError:  # pragma: no cover - nothing else we can do
            pass


__all__ = ["STATE_SCHEMA", "AdaptiveState", "StateRepository", "utcnow"]
