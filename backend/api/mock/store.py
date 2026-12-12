"""In-memory reference store shared by the mock engines.

The store is deliberately dumb: it only holds records and a lock. All rules live
in the engines, exactly where a real WO-0001/0002/0003 implementation will put
them. The store exists so the API is fully usable (and testable) before the real
engines land.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.core.contracts.entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    Measurement,
    ModelVersion,
    PredictionRecord,
    Project,
    Response,
    UpdateJob,
)


def now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


class Store:
    """Thread-safe, process-local record store."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.projects: dict[str, Project] = {}
        self.factors: dict[str, Factor] = {}
        self.responses: dict[str, Response] = {}
        self.combinations: dict[str, Combination] = {}
        self.measurements: dict[str, Measurement] = {}
        self.snapshots: dict[str, DatasetSnapshot] = {}
        self.snapshot_payloads: dict[str, dict[str, Any]] = {}
        self.models: dict[str, ModelVersion] = {}
        self.artifacts: dict[str, dict[str, Any]] = {}
        self.predictions: dict[str, PredictionRecord] = {}
        self.jobs: dict[str, UpdateJob] = {}
        self.active_models: dict[str, str] = {}
        self.started_at = time.monotonic()
        self.seeded = False

    # -- convenience (not part of any protocol) ---------------------------
    def factors_of(self, project_id: str) -> list[Factor]:
        return sorted(
            (f for f in self.factors.values() if f.project_id == project_id),
            key=lambda f: (f.order, f.name),
        )

    def responses_of(self, project_id: str) -> list[Response]:
        return sorted(
            (r for r in self.responses.values() if r.project_id == project_id),
            key=lambda r: (r.order, r.name),
        )

    def combinations_of(self, project_id: str) -> list[Combination]:
        return [c for c in self.combinations.values() if c.project_id == project_id]

    def measurements_of(self, project_id: str) -> list[Measurement]:
        return [m for m in self.measurements.values() if m.project_id == project_id]

    def snapshot_payload(self, snapshot_id: str) -> dict[str, Any]:
        return self.snapshot_payloads[snapshot_id]

    def uptime_seconds(self) -> float:
        return time.monotonic() - self.started_at
