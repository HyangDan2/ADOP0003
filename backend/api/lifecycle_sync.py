"""One authoritative lifecycle, mirrored into the model registry (R1.1, WO-R11-0003).

Gate B §6 a left "who owns a model's status" ambiguous: WO-0002 stores a model version
with ``status=CANDIDATE`` (the training engine's view), WO-0003 keeps the operational
lifecycle in its own state document, and the API overlays the two. Two stores that both
look authoritative are exactly the kind of split that survives a restart as a lie — the
registry says CANDIDATE while the project runs an ACTIVE model, or two models claim
ACTIVE after a crash.

R1.1 fixes the ownership and keeps the two stores honest:

* **Authority** is the WO-0003 lifecycle record (``AdaptiveLearningEngine.lifecycle``,
  persisted in the adaptive state document that also holds the active pointer and the
  active prediction snapshot). Nothing here decides a lifecycle move; the engine does.
* **Mirror**: after every lifecycle move the API reflects the authoritative
  status/promotion decision into the registry document
  (:meth:`LifecycleRegistrySync.mirror`), so a reader that only has the registry (a
  restart before the overlay is read, an artifact export, a future process) sees the
  truth, and ``RegressionEngine.list_models(status=...)`` stops answering CANDIDATE
  for a promoted model.
* **Reconciliation at startup** (:meth:`LifecycleRegistrySync.reconcile`):
  - a lifecycle record wins over a stale registry status;
  - a registry record with no lifecycle record is the only surviving evidence of a
    move (for example the state file was lost or quarantined), so it is adopted back
    into the lifecycle — including the ACTIVE pointer and its prediction snapshot;
  - **at most one ACTIVE model per project** is enforced. The winner is the model the
    active pointer names, else the newest ACTIVE record; the losers move to ARCHIVED
    through the frozen transition table (ACTIVE → ARCHIVED is allowed);
  - an active pointer whose model no longer exists is dropped and reported.

Every repair is recorded in the returned report (and mirrored), the whole step is
idempotent, and the state document is saved atomically, so a crash in the middle is
repaired by the next startup rather than left half-applied.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backend.core.contracts.entities import ModelVersion, PromotionDecision
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.modules.adaptive import AdaptiveLearningEngine
from backend.modules.regression import ModelRepository

__all__ = ["LifecycleRegistrySync", "SyncReport"]

POINTER_JOURNAL_SCHEMA = "amre-runtime-pointers/1"


@dataclass
class SyncReport:
    """What a reconciliation did (JSON-friendly; goes into the runtime report)."""

    models: int = 0
    mirrored: list[str] = field(default_factory=list)
    adopted: list[str] = field(default_factory=list)
    archived: list[str] = field(default_factory=list)
    dropped_pointers: list[dict[str, str]] = field(default_factory=list)
    restored_prediction_snapshots: list[dict[str, str]] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)
    active: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "models": self.models,
            "mirrored": list(self.mirrored),
            "adopted": list(self.adopted),
            "archived": list(self.archived),
            "dropped_pointers": list(self.dropped_pointers),
            "restored_prediction_snapshots": list(self.restored_prediction_snapshots),
            "conflicts": list(self.conflicts),
            "active": dict(self.active),
            "changed": bool(
                self.mirrored
                or self.adopted
                or self.archived
                or self.dropped_pointers
                or self.restored_prediction_snapshots
            ),
        }


class LifecycleRegistrySync:
    """Keeps the WO-0003 lifecycle and the WO-0002 registry in one truth.

    ``journal_path`` is a small, atomically-written pointer journal (active model +
    active prediction snapshot per project). It is the last line of defence: if the
    adaptive state document is lost or corrupt, the journal restores the *operating*
    pointers the registry alone cannot carry (a ``ModelVersion`` has no prediction
    snapshot field). It never overrides a state that loaded successfully.
    """

    def __init__(
        self,
        adaptive: AdaptiveLearningEngine,
        registry: ModelRepository,
        *,
        journal_path: str | Path | None = None,
    ) -> None:
        self.adaptive = adaptive
        self.registry = registry
        self.journal_path = Path(journal_path) if journal_path is not None else None

    # ------------------------------------------------------------------
    # small helpers
    # ------------------------------------------------------------------
    def _record(self, model_version_id: str):  # type: ignore[no-untyped-def]
        manager = getattr(self.adaptive, "lifecycle", None)
        if manager is None:  # pragma: no cover - product path always has a manager
            return None
        return manager.record(model_version_id)

    def _state(self):  # type: ignore[no-untyped-def]
        return getattr(self.adaptive, "state", None)

    def _snapshot_map(self) -> dict[str, str]:
        """The live ``active_prediction_snapshot`` map (never a throw-away copy)."""

        state = self._state()
        if state is None:  # pragma: no cover - mock path
            return {}
        snapshots = getattr(state, "active_prediction_snapshot", None)
        if not isinstance(snapshots, dict):
            snapshots = {}
            state.active_prediction_snapshot = snapshots
        return snapshots

    def _persist_state(self) -> None:
        repository = getattr(self.adaptive, "repository", None)
        state = self._state()
        if repository is None or state is None:  # pragma: no cover - mock path
            return
        repository.save(state)

    def _models(self) -> list[ModelVersion]:
        collector = getattr(self.registry, "models", None)
        if collector is not None:
            return list(collector())
        # A repository without a listing helper: nothing to reconcile.
        return []

    @staticmethod
    def _decision(record) -> PromotionDecision | None:  # type: ignore[no-untyped-def]
        if record is None or record.promotion_decision is None:
            return None
        return PromotionDecision.model_validate(record.promotion_decision)

    # ------------------------------------------------------------------
    # mirror (after a lifecycle move)
    # ------------------------------------------------------------------
    def mirror(self, model_version_id: str) -> ModelVersion | None:
        """Write the authoritative status/decision onto the registry record."""

        model = self.registry.get(model_version_id)
        if model is None:
            return None
        record = self._record(model_version_id)
        if record is None:
            return model
        status = ModelLifecycleStatus(record.status)
        decision = self._decision(record)
        changes: dict[str, Any] = {}
        if model.status is not status:
            changes["status"] = status
        if decision is not None and model.promotion_decision != decision:
            changes["promotion_decision"] = decision
        if not changes:
            return model
        updated = model.model_copy(update=changes)
        self.registry.save(updated)
        return updated

    def after_transition(self, model_version_id: str, *, project_id: str | None = None) -> SyncReport:
        """Mirror a moved model and, for a project, every model the lifecycle knows.

        A single promotion can move two records (the new ACTIVE and the previous one
        it archives), so the whole project is mirrored instead of one id.
        """

        report = SyncReport()
        model = self.registry.get(model_version_id)
        if model is None:  # pragma: no cover - callers pass ids that exist
            return report
        target_project = project_id or model.project_id
        raise_mirror = {model_version_id}
        if target_project is not None:
            state = self._state()
            for stored_id, record in (getattr(state, "models", {}) or {}).items():
                if record.project_id == target_project:
                    raise_mirror.add(stored_id)
        for candidate in sorted(raise_mirror):
            if self.mirror(candidate) is not None:
                report.mirrored.append(candidate)
        report.archived.extend(self._enforce_single_active(target_project, report))
        self._persist_state()
        self._write_journal()
        report.active = self._active_map()
        return report

    # ------------------------------------------------------------------
    # reconciliation (startup)
    # ------------------------------------------------------------------
    def reconcile(self) -> SyncReport:
        report = SyncReport()
        models = self._models()
        report.models = len(models)
        state = self._state()
        active_pointer = dict(getattr(state, "active", {}) or {}) if state is not None else {}

        # 1. Adopt registry evidence the lifecycle does not know about (state loss).
        for model in models:
            record = self._record(model.model_version_id)
            if record is not None:
                continue
            if model.status is ModelLifecycleStatus.CANDIDATE:
                continue
            self._adopt(model, report)

        # 2. Records that point at a model that no longer exists cannot be honoured.
        for model_version_id in list(getattr(state, "models", {}) or {}):
            if self.registry.get(model_version_id) is None:
                record = self._record(model_version_id)
                if record is not None and record.status == ModelLifecycleStatus.ACTIVE.value:
                    report.conflicts.append(
                        {
                            "model_version_id": model_version_id,
                            "issue": "ACTIVE record without a registry model",
                        }
                    )

        # 3. Single ACTIVE per project, pointer repaired to a model that exists.
        projects = sorted({model.project_id for model in models} | set(active_pointer))
        for project_id in projects:
            report.archived.extend(self._enforce_single_active(project_id, report))

        # 4. An ACTIVE model must have a prediction snapshot pointer (Gate A §6.21).
        #    The pointer is WO-0003 state; when that state was lost the journal is the
        #    only durable witness of which snapshot the operating model published.
        journal = self._read_journal()
        for project_id, model_version_id in (getattr(state, "active", {}) or {}).items():
            if state is None or model_version_id not in (getattr(state, "models", {}) or {}):
                continue
            snapshots = self._snapshot_map()
            if snapshots.get(project_id):
                continue
            record = self._record(model_version_id)
            fallback = getattr(record, "prediction_snapshot_id", None) if record else None
            if not fallback:
                fallback = (journal.get(project_id) or {}).get("prediction_snapshot_id")
            if fallback:
                snapshots[project_id] = fallback
                report.restored_prediction_snapshots.append(
                    {"project_id": project_id, "prediction_snapshot_id": fallback}
                )
            else:
                report.conflicts.append(
                    {
                        "model_version_id": model_version_id,
                        "issue": (
                            "ACTIVE model has no prediction snapshot pointer "
                            "(a reprediction is required)"
                        ),
                    }
                )

        # 5. Mirror every model the lifecycle knows (registry may be stale after a crash).
        for model in models:
            record = self._record(model.model_version_id)
            if record is None:
                continue
            before = model.status
            after = self.mirror(model.model_version_id)
            if after is not None and after.status is not before:
                report.mirrored.append(model.model_version_id)
            elif after is not None and model.promotion_decision != after.promotion_decision:
                report.mirrored.append(model.model_version_id)

        self._persist_state()
        self._write_journal()
        report.active = self._active_map()
        return report

    # ------------------------------------------------------------------
    # pointer journal
    # ------------------------------------------------------------------
    def _write_journal(self) -> None:
        if self.journal_path is None:
            return
        state = self._state()
        if state is None:  # pragma: no cover - mock path
            return
        document: dict[str, Any] = {
            "schema": POINTER_JOURNAL_SCHEMA,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "projects": {},
        }
        active = dict(getattr(state, "active", {}) or {})
        snapshots = dict(getattr(state, "active_prediction_snapshot", {}) or {})
        for project_id, model_version_id in active.items():
            if not model_version_id:
                continue
            record = self._record(model_version_id)
            document["projects"][project_id] = {
                "active_model_version_id": model_version_id,
                "prediction_snapshot_id": snapshots.get(project_id)
                or getattr(record, "prediction_snapshot_id", None),
                "status": getattr(record, "status", None),
            }
        try:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.journal_path.with_name(f".{self.journal_path.name}.tmp")
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(document, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.journal_path)
        except OSError:  # pragma: no cover - best effort, the state remains authoritative
            pass

    def _read_journal(self) -> dict[str, dict[str, Any]]:
        if self.journal_path is None or not self.journal_path.is_file():
            return {}
        try:
            document = json.loads(self.journal_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - a bad journal is ignored
            return {}
        if document.get("schema") != POINTER_JOURNAL_SCHEMA:
            return {}
        return {
            str(project_id): dict(entry)
            for project_id, entry in (document.get("projects") or {}).items()
        }

    def journal_snapshot(self) -> dict[str, dict[str, Any]]:
        """The journal as it is on disk (runtime report / tests)."""

        return self._read_journal()
    def _adopt(self, model: ModelVersion, report: SyncReport) -> None:
        """Re-register lifecycle evidence that only the registry still holds."""

        manager = getattr(self.adaptive, "lifecycle", None)
        state = self._state()
        if manager is None or state is None:  # pragma: no cover - mock path
            return
        manager.register(
            model,
            status=model.status.value,
            update_reason="recovered from the model registry (no lifecycle record)",
        )
        record = manager.record(model.model_version_id)
        if record is not None and model.promotion_decision is not None:
            record.promotion_decision = model.promotion_decision.model_dump(mode="json")
        if model.status is ModelLifecycleStatus.ACTIVE:
            state.active_initialized.add(model.project_id)
            current = state.active.get(model.project_id)
            incoming = model.trained_at or model.created_at
            winner = self.registry.get(current) if current else None
            if current is None or (
                winner is not None
                and (winner.trained_at or winner.created_at) < incoming
            ):
                state.active[model.project_id] = model.model_version_id
        report.adopted.append(model.model_version_id)

    def _enforce_single_active(self, project_id: str, report: SyncReport) -> list[str]:
        """Leave exactly one ACTIVE model for ``project_id`` (pointer first)."""

        models = [model for model in self._models() if model.project_id == project_id]
        if not models:
            return []
        state = self._state()
        pointer = (getattr(state, "active", {}) or {}).get(project_id) if state is not None else None
        if pointer is not None and self.registry.get(pointer) is None:
            report.dropped_pointers.append({"project_id": project_id, "model_version_id": pointer})
            if state is not None:
                state.active.pop(project_id, None)
                self._snapshot_map().pop(project_id, None)
            pointer = None

        statuses: dict[str, ModelLifecycleStatus] = {}
        for model in models:
            record = self._record(model.model_version_id)
            statuses[model.model_version_id] = (
                ModelLifecycleStatus(record.status) if record is not None else model.status
            )
        active_ids = sorted(
            model_id
            for model_id, status in statuses.items()
            if status is ModelLifecycleStatus.ACTIVE
        )
        if not active_ids:
            return []
        if pointer in active_ids:
            winner = pointer
        else:
            candidates = [self.registry.get(model_id) for model_id in active_ids]
            winner = max(
                (model for model in candidates if model is not None),
                key=lambda model: (model.trained_at or model.created_at, model.model_version_id),
            ).model_version_id
            if pointer is not None:
                report.dropped_pointers.append(
                    {"project_id": project_id, "model_version_id": pointer}
                )
            if state is not None:
                state.active[project_id] = winner
                state.active_initialized.add(project_id)

        archived: list[str] = []
        manager = getattr(self.adaptive, "lifecycle", None)
        for model_id in active_ids:
            if model_id == winner:
                continue
            record = self._record(model_id)
            if record is not None and manager is not None:
                # ACTIVE → ARCHIVED is in the frozen transition table.
                manager.transition(model_id, ModelLifecycleStatus.ARCHIVED)
                self.mirror(model_id)
                archived.append(model_id)
                report.conflicts.append(
                    {"model_version_id": model_id, "issue": "second ACTIVE model archived"}
                )
        if winner:
            record = self._record(winner)
            if record is None:
                self._adopt(self.registry.get(winner), report)  # type: ignore[arg-type]
            snapshot = self._snapshot_map().get(project_id) if state else None
            if not snapshot and record is not None:
                fallback = getattr(record, "prediction_snapshot_id", None)
                if fallback and state is not None:
                    self._snapshot_map()[project_id] = fallback
                    report.restored_prediction_snapshots.append(
                        {"project_id": project_id, "prediction_snapshot_id": fallback}
                    )
        return archived

    def _active_map(self) -> dict[str, str]:
        state = self._state()
        if state is None:  # pragma: no cover - mock path
            return {}
        return {
            project_id: model_version_id
            for project_id, model_version_id in (getattr(state, "active", {}) or {}).items()
            if model_version_id
        }


def active_model_ids(sync: LifecycleRegistrySync | None, project_id: str) -> Iterable[str]:
    """The ACTIVE ids of a project, for tests and the runtime report."""

    if sync is None:
        return ()
    state = getattr(sync.adaptive, "state", None)
    if state is None:  # pragma: no cover - mock path
        return ()
    return tuple(
        model_id
        for model_id, record in (getattr(state, "models", {}) or {}).items()
        if record.project_id == project_id and record.status == ModelLifecycleStatus.ACTIVE.value
    )
