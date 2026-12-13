"""A06 — the model lifecycle manager.

WO-0003 owns the update policy and the production-model *lifecycle* (WO-0003 §5);
WO-0002 owns the model artifact and its registry. The two are joined here:

* WO-0002 returns a ``ModelVersion`` whose own status stays ``CANDIDATE`` — it is the
  training engine's view. The lifecycle manager keeps the authoritative WO-0003 status
  (CANDIDATE → VALIDATED → ACTIVE → ARCHIVED, plus REJECTED) and overlays it when a
  model version is handed back to a caller.
* Every transition is guarded by the contract state machine
  (``backend.core.contracts.entities.assert_transition``); promotion and rollback add
  the atomic pointer swap in :mod:`state`.
* The record keeps the A06 metadata: version, parent version, dataset snapshot,
  update strategy, update reason, coefficient delta, evaluation result, promotion
  decision, prediction snapshot id, timestamps.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from backend.core.contracts.entities import ModelVersion, PromotionDecision
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.core.contracts.ids import content_hash

from .records import ModelRecord
from .state import AdaptiveState


class ModelLifecycleManager:
    """Owns the WO-0003 lifecycle overlay and model records."""

    def __init__(self, state: AdaptiveState, clock: Callable[[], Any]) -> None:
        self.state = state
        self._clock = clock

    # -- reads -----------------------------------------------------------
    def record(self, model_version_id: str) -> ModelRecord | None:
        return self.state.models.get(model_version_id)

    def records_for(self, project_id: str) -> list[ModelRecord]:
        return [
            record for record in self.state.models.values() if record.project_id == project_id
        ]

    def status_of(self, model_version_id: str, fallback: ModelLifecycleStatus) -> ModelLifecycleStatus:
        record = self.state.models.get(model_version_id)
        return ModelLifecycleStatus(record.status) if record is not None else fallback

    def view(self, model: ModelVersion) -> ModelVersion:
        """Return ``model`` with the WO-0003 status/decision applied."""

        record = self.state.models.get(model.model_version_id)
        if record is None:
            return model
        changes: dict[str, Any] = {}
        status = ModelLifecycleStatus(record.status)
        if model.status is not status:
            changes["status"] = status
        if record.promotion_decision is not None:
            decision = PromotionDecision.model_validate(record.promotion_decision)
            if model.promotion_decision != decision:
                changes["promotion_decision"] = decision
        if not changes:
            return model
        return model.model_copy(update=changes)

    # -- writes ----------------------------------------------------------
    def register(
        self,
        model: ModelVersion,
        *,
        status: str | None = None,
        update_reason: str = "",
        job_id: str | None = None,
        strategy: str | None = None,
        coefficient_delta: Mapping[str, Any] | None = None,
        evaluation: Mapping[str, Any] | None = None,
    ) -> ModelRecord:
        """Create or refresh the record of a model version (idempotent)."""

        existing = self.state.models.get(model.model_version_id)
        record = existing or ModelRecord(
            model_version_id=model.model_version_id,
            project_id=model.project_id,
            version_label=model.version_label,
            status=model.status.value,
            created_at=model.created_at.isoformat(),
        )
        record.version_label = model.version_label
        record.parent_model_version_id = model.parent_model_version_id
        record.dataset_snapshot_id = model.snapshot_id
        if model.trained_at is not None:
            record.trained_at = model.trained_at.isoformat()
        if status is not None:
            record.status = status
        record.coefficients = {
            f"{term.response_id}|{term.term}": float(term.coefficient)
            for term in (model.coefficients.terms if model.coefficients else [])
        }
        if model.coefficients is not None:
            record.coefficient_digest = content_hash(
                {"intercepts": model.coefficients.intercept, "terms": record.coefficients}
            )[:16]
        if job_id is not None:
            record.job_id = job_id
        if strategy is not None:
            record.update_strategy = strategy
        if update_reason:
            record.update_reason = update_reason
        if coefficient_delta is not None:
            record.coefficient_delta = dict(coefficient_delta)
        if evaluation is not None:
            record.evaluation = dict(evaluation)
        record.updated_at = self._clock().isoformat()
        self.state.models[record.model_version_id] = record
        return record

    def transition(
        self,
        model_version_id: str,
        status: ModelLifecycleStatus,
        *,
        decision: PromotionDecision | None = None,
        prediction_snapshot_id: str | None = None,
    ) -> ModelRecord:
        """Record a lifecycle move (the caller has already checked the transition)."""

        record = self.state.models[model_version_id]
        now = self._clock()
        record.status = status.value
        record.updated_at = now.isoformat()
        if decision is not None:
            record.promotion_decision = decision.model_dump(mode="json")
        if prediction_snapshot_id is not None:
            record.prediction_snapshot_id = prediction_snapshot_id
        if status is ModelLifecycleStatus.VALIDATED:
            record.validated_at = now.isoformat()
        return record

    def attach_prediction_snapshot(self, model_version_id: str, snapshot_id: str) -> None:
        record = self.state.models.get(model_version_id)
        if record is not None:
            record.prediction_snapshot_id = snapshot_id

    def history(self, project_id: str) -> tuple[dict[str, Any], ...]:
        """Coefficient history across update points (A03 "모델 갱신 시점별 계수 이력")."""

        records = [record for record in self.records_for(project_id) if record.coefficients]
        records.sort(
            key=lambda record: (record.trained_at or record.created_at, record.model_version_id)
        )
        history: list[dict[str, Any]] = []
        previous: dict[str, float] | None = None
        for record in records:
            entry: dict[str, Any] = {
                "model_version_id": record.model_version_id,
                "version_label": record.version_label,
                "status": record.status,
                "trained_at": record.trained_at,
                "update_strategy": record.update_strategy,
                "update_reason": record.update_reason,
                "l1_norm": sum(abs(value) for value in record.coefficients.values()),
                "coefficient_count": len(record.coefficients),
                "coefficient_digest": record.coefficient_digest,
            }
            if previous is not None:
                keys = set(previous) | set(record.coefficients)
                entry["l1_delta_vs_previous"] = sum(
                    abs(record.coefficients.get(key, 0.0) - previous.get(key, 0.0))
                    for key in keys
                )
            history.append(entry)
            previous = record.coefficients
        return tuple(history)

    def records_sorted(self, project_id: str) -> Sequence[ModelRecord]:
        return sorted(
            self.records_for(project_id),
            key=lambda record: (record.trained_at or record.created_at, record.model_version_id),
        )


__all__ = ["ModelLifecycleManager"]
