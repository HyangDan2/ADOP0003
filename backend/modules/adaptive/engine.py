"""WO-0003 — Adaptive Learning & Update Engine (``AdaptiveEngineProtocol``).

The engine owns the update *policy* and the production-model *lifecycle*; training
itself is delegated to WO-0002 (``RegressionEngineProtocol``) and persistence of the
dataset to WO-0001 (``DataEngineProtocol``). It never re-implements regression and
never opens a second database (WO-0003 §5).

What lives here:

* job intake with trigger/strategy handling and duplicate-event prevention (A01),
* the candidate lifecycle record and its status overlay (A06),
* promotion, rejection and rollback with a single atomic commit (A05/A07),
* the evidence getters for which the frozen contract has no wire field (gate report,
  prediction snapshot, update impact, weight evolution, change history, metrics).

The eleven-step workflow is orchestrated by :class:`UpdateOrchestrator`
(``workflow.py``); the primitives it needs are the ``_``-prefixed methods below.
"""

from __future__ import annotations

import hashlib
import math
import threading
from dataclasses import replace as dataclass_replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from backend.core.contracts.dto import (
    BatchPredictRequest,
    CombinationImpactReport,
    CombinationImpactRequest,
    CombinationQuery,
    FitModelRequest,
    MeasurementQuery,
    ModelComparisonRequest,
    ModelComparisonResult,
    PredictRequest,
    PreprocessingRequestInput,
    PromoteModelRequest,
    RejectModelRequest,
    RollbackModelRequest,
    RollbackResult,
    SnapshotCreateRequest,
    UpdateJobList,
    UpdateRequest,
    WeightDeltaReport,
    WeightDeltaRequest,
)
from backend.core.contracts.entities import (
    Combination,
    EvaluationMetrics,
    JobError,
    JobStepLog,
    Measurement,
    ModelVersion,
    PromotionDecision,
    UpdateJob,
    assert_transition,
    can_transition,
)
from backend.core.contracts.enums import (
    AlgorithmName,
    DataValueType,
    ExclusionStatus,
    JobStatus,
    JobStep,
    ModelLifecycleStatus,
    PromotionDecisionType,
    StepStatus,
    UpdateStrategy,
    UpdateTriggerType,
)
from backend.core.contracts.errors import (
    AMREError,
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
    detail,
    not_found,
)
from backend.core.contracts.ids import content_hash, new_id
from backend.core.contracts.protocols import DataEngineProtocol, RegressionEngineProtocol

from .analysis import (
    ActualValueIndex,
    CombinationImpactAnalyzer,
    analyze_update_impact,
    analyze_weight_evolution,
    build_model_comparison,
    evaluate_on_snapshot,
    weight_delta_report,
)
from .config import (
    SUPPORTED_STRATEGIES,
    AutoUpdatePolicy,
    EngineSettings,
    PromotionPolicy,
)
from .gate import PromotionGate, gate_error
from .lifecycle import ModelLifecycleManager
from .records import (
    DatasetDelta,
    DatasetFingerprint,
    ModelRecord,
    PredictionSnapshot,
    PromotionGateReport,
    UpdateImpactReport,
    WeightEvolutionReport,
    WorkflowTrace,
)
from .state import AdaptiveState, StateRepository
from .strategies import (
    DesignBasis,
    StrategyError,
    build_design_basis,
    degradation_ratio,
    detect_drift,
    finite_number,
    fit_strategy,
    materialise_strategy_model,
    resolve_strategy_parameters,
    run_controlled_comparison,
)

PREDICTION_SNAPSHOT_PREFIX = "psnp"
DEFAULT_TRIGGER_REASON = {
    "manual": "manual update requested",
    "scheduled": "scheduled update",
    "data_threshold": "new actual data crossed the configured threshold",
    "drift_detected": "input drift detected",
    "performance_degradation": "performance degradation detected",
    "api": "update requested through the API",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _series(values: Sequence[float]) -> dict[str, Any]:
    items = [float(value) for value in values]
    if not items:
        return {"count": 0, "min": None, "max": None, "mean": None, "last": None}
    return {
        "count": len(items),
        "min": min(items),
        "max": max(items),
        "mean": sum(items) / len(items),
        "last": items[-1],
    }


class AdaptiveLearningEngine:
    """WO-0003 implementation of ``AdaptiveEngineProtocol``."""

    def __init__(
        self,
        data: DataEngineProtocol,
        regression: RegressionEngineProtocol,
        *,
        state_path: Path | str | None = None,
        settings: EngineSettings | None = None,
        policy: PromotionPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.data = data
        self.regression = regression
        if settings is None:
            settings = EngineSettings(state_path=state_path)
        elif state_path is not None:
            settings = dataclass_replace(settings, state_path=Path(state_path))
        self.settings = settings
        self.policy = (policy or PromotionPolicy()).validate()
        self._clock = clock or utcnow
        self.repository = StateRepository(self.settings.state_path)
        self.state: AdaptiveState = self.repository.load()
        self._lock = threading.RLock()
        self.gate = PromotionGate(self.policy)
        self.impact_analyzer = CombinationImpactAnalyzer(regression)
        self.lifecycle = ModelLifecycleManager(self.state, self._now)
        self._actual_cache: dict[str, ActualValueIndex] = {}
        self._recover()
        from .workflow import UpdateOrchestrator  # local import avoids an import cycle

        self.orchestrator = UpdateOrchestrator(self)

    # ------------------------------------------------------------------
    # infrastructure
    # ------------------------------------------------------------------
    def _now(self) -> datetime:
        return self._clock()

    def _save(self) -> None:
        self.state.prune(self.settings)
        self.repository.save(self.state)

    @staticmethod
    def _rewrite_job(job: UpdateJob, **changes: Any) -> UpdateJob:
        document = job.model_dump(mode="json")
        document.update(changes)
        return UpdateJob.model_validate(document)

    def _recover(self) -> None:
        """A07: a restart never leaves a job RUNNING or a half-applied update."""

        now = self._now()
        changed = False
        interrupted = set(self.state.running.values())
        interrupted.update(
            job.job_id for job in self.state.jobs.values() if job.status is JobStatus.RUNNING
        )
        for job_id in sorted(interrupted):
            job = self.state.jobs.get(job_id)
            if job is None or job.status is not JobStatus.RUNNING:
                continue
            steps = list(job.steps)
            steps.append(
                JobStepLog(
                    step=JobStep.FINALIZE,
                    status=StepStatus.FAILED,
                    started_at=now,
                    finished_at=now,
                    message=(
                        "interrupted by a process restart; the active model and its prediction "
                        "snapshot were left unchanged"
                    ),
                )
            )
            self.state.jobs[job_id] = self._rewrite_job(
                job,
                status=JobStatus.FAILED,
                finished_at=now,
                error=JobError(
                    code="INTERRUPTED",
                    message="update job was interrupted by a process restart",
                    detail={"recovered_at": _iso(now)},
                ),
                steps=steps,
            )
            trace = self.state.traces.get(job_id)
            if trace is not None:
                interrupted_stage = None
                for stage in trace.stages:
                    if stage.status == "RUNNING":
                        stage.status = "FAILED"
                        stage.finished_at = _iso(now)
                        stage.message = "interrupted by a process restart"
                        interrupted_stage = stage.stage
                if interrupted_stage is None:
                    # The job was accepted but had not finished its first stage when the
                    # process stopped: that stage is the one that never completed.
                    for stage in trace.stages:
                        if stage.status == "PENDING":
                            stage.status = "FAILED"
                            stage.started_at = stage.started_at or _iso(now)
                            stage.finished_at = _iso(now)
                            stage.message = "interrupted by a process restart before completion"
                            break
                trace.skip_remaining(_iso(now), "skipped: job interrupted")
            self.state.append_event(
                project_id=job.project_id,
                event_type="JOB_INTERRUPTED",
                message="running update job recovered as FAILED after restart",
                job_id=job_id,
                detail={"previous_status": JobStatus.RUNNING.value},
                at=_iso(now),
            )
            self.state.recovered_jobs.append(job_id)
            changed = True
        if self.state.running:
            self.state.running.clear()
            changed = True
        if changed:
            self.state.prune(self.settings)
            self.repository.save(self.state)

    # ------------------------------------------------------------------
    # registry primitives (A06)
    # ------------------------------------------------------------------
    def _view(self, model: ModelVersion) -> ModelVersion:
        """Apply the WO-0003 lifecycle overlay onto a model version from WO-0002."""

        return self.lifecycle.view(model)

    def _register_record(
        self,
        model: ModelVersion,
        *,
        job: UpdateJob | None = None,
        status: str | None = None,
        update_reason: str = "",
        coefficient_delta: dict[str, Any] | None = None,
        evaluation: dict[str, Any] | None = None,
    ) -> ModelRecord:
        return self.lifecycle.register(
            model,
            status=status,
            update_reason=update_reason
            or (
                job.notes
                or DEFAULT_TRIGGER_REASON.get(job.trigger_type.value, job.trigger_type.value)
                if job is not None
                else ""
            ),
            job_id=job.job_id if job is not None else None,
            strategy=job.strategy.value if job is not None else None,
            coefficient_delta=coefficient_delta,
            evaluation=evaluation,
        )

    def _set_lifecycle(
        self,
        model_version_id: str,
        status: ModelLifecycleStatus,
        *,
        decision: PromotionDecision | None = None,
        prediction_snapshot_id: str | None = None,
    ) -> ModelRecord:
        return self.lifecycle.transition(
            model_version_id,
            status,
            decision=decision,
            prediction_snapshot_id=prediction_snapshot_id,
        )

    def _resolve_active(self, project_id: str) -> ModelVersion | None:
        active_id = self.state.active.get(project_id)
        if active_id:
            try:
                return self._view(self.regression.get_model(active_id))
            except NotFoundError:
                self.state.active.pop(project_id, None)
                self._save()
        if project_id in self.state.active_initialized:
            return None
        page = self.regression.list_models(
            project_id, status=ModelLifecycleStatus.ACTIVE, limit=50
        )
        models = list(page.items)
        self.state.active_initialized.add(project_id)
        if not models:
            self._save()
            return None
        chosen = max(models, key=lambda item: (item.created_at, item.model_version_id))
        if chosen.model_version_id not in self.state.models:
            self._register_record(chosen, status=ModelLifecycleStatus.ACTIVE.value)
        self.state.active[project_id] = chosen.model_version_id
        self._save()
        return self._view(chosen)

    def _base_model(self, project_id: str, requested_id: str | None) -> ModelVersion | None:
        if requested_id is not None:
            base = self._view(self.regression.get_model(requested_id))
            if base.project_id != project_id:
                raise ValidationError("base model belongs to another project")
            return base
        return self._resolve_active(project_id)

    # ------------------------------------------------------------------
    # data primitives
    # ------------------------------------------------------------------
    def _list_combinations(
        self, project_id: str, *, included_only: bool = False
    ) -> list[Combination]:
        items: list[Combination] = []
        offset = 0
        while True:
            page = self.data.query_combinations(
                project_id,
                CombinationQuery(
                    exclusion_status=ExclusionStatus.INCLUDED if included_only else None,
                    limit=self.settings.combination_page_size,
                    offset=offset,
                ),
            )
            items.extend(page.items)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
        return items

    def _list_actual_measurements(self, project_id: str) -> list[Measurement]:
        items: list[Measurement] = []
        offset = 0
        while True:
            page = self.data.query_measurements(
                project_id,
                MeasurementQuery(
                    value_type=DataValueType.ACTUAL,
                    limit=self.settings.measurement_page_size,
                    offset=offset,
                ),
            )
            items.extend(page.items)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
        return items

    def _dataset_fingerprint(self, project_id: str) -> DatasetFingerprint:
        """Digest the ACTUAL dataset so duplicate events and edits are detectable."""

        combinations = self._list_combinations(project_id)
        measurements = self._list_actual_measurements(project_id)
        entries: dict[str, str] = {}
        for measurement in measurements:
            digest = hashlib.sha256(
                (
                    f"{measurement.value_type.value}:{measurement.effective_value!r}:"
                    f"{sorted(measurement.repeats)!r}"
                ).encode("utf-8")
            ).hexdigest()[:16]
            entries[f"{measurement.combination_id}|{measurement.response_id}"] = digest
        digest = content_hash(
            {
                "combinations": sorted(combination.combination_id for combination in combinations),
                "entries": dict(sorted(entries.items())),
            }
        )
        truncated = len(entries) > self.settings.max_fingerprint_entries
        kept = (
            dict(sorted(entries.items())[: self.settings.max_fingerprint_entries])
            if truncated
            else entries
        )
        return DatasetFingerprint(
            content_hash=digest,
            combination_count=len(combinations),
            included_combination_count=sum(
                1
                for combination in combinations
                if combination.exclusion_status is ExclusionStatus.INCLUDED
            ),
            actual_measurement_count=len(measurements),
            measured_combination_count=len(
                {measurement.combination_id for measurement in measurements}
            ),
            entries=kept,
            truncated=truncated,
        )

    def _actual_index(self, project_id: str, fingerprint: str | None = None) -> ActualValueIndex:
        key = f"{project_id}:{fingerprint or ''}"
        cached = self._actual_cache.get(key)
        if cached is None:
            cached = ActualValueIndex.build(self.data, project_id, self.settings)
            if len(self._actual_cache) > 32:
                self._actual_cache.clear()
            self._actual_cache[key] = cached
        return cached

    def _data_summary(
        self,
        project_id: str,
        response_ids: Sequence[str],
        *,
        fingerprint: str | None = None,
    ) -> tuple[int, int, dict[str, int]]:
        """``(complete_rows, included_combinations, actual_per_response)``."""

        index = self._actual_index(project_id, fingerprint)
        combinations = self._list_combinations(project_id, included_only=True)
        complete = sum(
            1
            for combination in combinations
            if all(index.get(combination.combination_id, rid) is not None for rid in response_ids)
        )
        per_response = {
            response_id: sum(
                1
                for combination in combinations
                if index.get(combination.combination_id, response_id) is not None
            )
            for response_id in response_ids
        }
        return complete, len(combinations), per_response

    # ------------------------------------------------------------------
    # fitting / prediction primitives (delegated to WO-0002)
    # ------------------------------------------------------------------
    def _preprocessing_from(self, base: ModelVersion | None) -> PreprocessingRequestInput:
        if base is None:
            return PreprocessingRequestInput()
        config = base.preprocessing_config
        return PreprocessingRequestInput(
            encoder=config.encoder,
            missing_policy=config.missing_policy,
            standardize=config.standardize,
            polynomial_degree=config.polynomial_degree,
            include_interactions=config.include_interactions,
            random_seed=config.random_seed,
        )

    def _fit_candidate(
        self, project_id: str, snapshot_id: str, base: ModelVersion | None
    ) -> ModelVersion:
        if base is not None:
            response_ids = [entry.response_id for entry in base.response_schema]
            algorithm = base.algorithm
        else:
            response_ids = [
                response.response_id for response in self.data.list_responses(project_id)
            ]
            algorithm = AlgorithmName.OLS
        if not response_ids:
            raise ValidationError("project has no responses to train")
        request = FitModelRequest(
            algorithm=algorithm,
            response_ids=response_ids,
            snapshot_id=snapshot_id,
            parent_model_version_id=base.model_version_id if base else None,
            preprocessing=self._preprocessing_from(base),
        )
        return self.regression.fit_model(project_id, request)

    def _repredict(self, model: ModelVersion, *, reason: str) -> PredictionSnapshot:
        """Re-predict every included combination with one model version (WO §2 step 7)."""

        combinations = self._list_combinations(model.project_id, included_only=True)
        predictions: dict[str, dict[str, float]] = {}
        violations: dict[str, list[dict[str, Any]]] = {}
        out_of_domain: set[str] = set()
        failures: list[dict[str, str]] = []
        batch_id = f"adaptive_{new_id('prd')[-12:]}"

        def store(record: Any) -> None:
            combination_id = record.combination_id
            if combination_id is None:  # pragma: no cover - contract requires one of the two
                return
            predictions[combination_id] = {
                response_id: float(value)
                for response_id, value in record.predicted_values.items()
            }
            if record.constraint_violation:
                violations[combination_id] = [
                    violation.model_dump(mode="json")
                    for violation in record.constraint_violation
                ]
            warning = record.out_of_domain_warning
            if warning is not None and warning.is_out_of_domain:
                out_of_domain.add(combination_id)

        for start in range(0, len(combinations), self.settings.prediction_batch_size):
            chunk = combinations[start : start + self.settings.prediction_batch_size]
            try:
                result = self.regression.batch_predict(
                    model.model_version_id,
                    BatchPredictRequest(
                        items=[
                            PredictRequest(combination_id=combination.combination_id)
                            for combination in chunk
                        ],
                        batch_id=batch_id,
                    ),
                )
            except AMREError:
                # One unusable combination must not lose the whole chunk.
                for combination in chunk:
                    try:
                        store(
                            self.regression.predict(
                                model.model_version_id,
                                PredictRequest(combination_id=combination.combination_id),
                            )
                        )
                    except AMREError as exc:
                        failures.append(
                            {
                                "combination_id": combination.combination_id,
                                "code": str(getattr(exc, "code", "INTERNAL_ERROR")),
                                "message": str(exc),
                            }
                        )
            else:
                for record in result.records:
                    store(record)

        snapshot = PredictionSnapshot(
            prediction_snapshot_id=f"{PREDICTION_SNAPSHOT_PREFIX}_{new_id('prd')[-20:]}",
            project_id=model.project_id,
            model_version_id=model.model_version_id,
            dataset_snapshot_id=model.snapshot_id,
            created_at=_iso(self._now()),
            reason=reason,
            combinations=tuple(combination.combination_id for combination in combinations),
            predictions=predictions,
            constraint_violations=violations,
            out_of_domain=tuple(sorted(out_of_domain)),
            failures=tuple(failures),
            batch_id=batch_id,
        )
        self.state.prediction_snapshots[snapshot.prediction_snapshot_id] = snapshot
        return snapshot

    def _prediction_snapshot_for(
        self, model: ModelVersion, *, reason: str, refresh: bool = False
    ) -> PredictionSnapshot:
        record = self.state.models.get(model.model_version_id)
        if record is None:
            record = self._register_record(model)
        if not refresh and record.prediction_snapshot_id:
            stored = self.state.prediction_snapshots.get(record.prediction_snapshot_id)
            if stored is not None:
                current = {
                    combination.combination_id
                    for combination in self._list_combinations(
                        model.project_id, included_only=True
                    )
                }
                if current == set(stored.combinations):
                    return stored
        snapshot = self._repredict(model, reason=reason)
        record.prediction_snapshot_id = snapshot.prediction_snapshot_id
        return snapshot

    # ------------------------------------------------------------------
    # comparison / gate primitives
    # ------------------------------------------------------------------
    def _comparison_metrics(
        self, models: Sequence[ModelVersion], snapshot_id: str | None
    ) -> tuple[dict[str, EvaluationMetrics], str]:
        metrics: dict[str, EvaluationMetrics] = {}
        for model in models:
            try:
                metrics[model.model_version_id] = evaluate_on_snapshot(
                    self.regression, model.model_version_id, snapshot_id
                )
            except AMREError as exc:
                stored = model.evaluation_metrics
                if stored is None:
                    raise ValidationError(
                        f"model {model.model_version_id} has no evaluation metrics: {exc}"
                    ) from exc
                metrics[model.model_version_id] = stored
        note = (
            f"both models re-evaluated on snapshot {snapshot_id} "
            "(same validation basis, same split parameters)"
            if snapshot_id
            else (
                "stored evaluation metrics; the models do not share one dataset snapshot, so "
                "the comparison basis is not identical"
            )
        )
        return metrics, note

    @staticmethod
    def _shared_basis(models: Sequence[ModelVersion], requested: str | None) -> str | None:
        if requested:
            return requested
        snapshots = {model.snapshot_id for model in models}
        if len(snapshots) == 1 and None not in snapshots:
            return next(iter(snapshots))
        trained = [model for model in models if model.trained_at is not None]
        if trained:
            newest = max(trained, key=lambda model: (model.trained_at, model.model_version_id))
            return newest.snapshot_id
        return None

    def _gate_base_for(self, candidate: ModelVersion) -> ModelVersion | None:
        base = self._resolve_active(candidate.project_id)
        if base is not None and base.model_version_id == candidate.model_version_id:
            base = None
        if base is None and candidate.parent_model_version_id:
            parent = self._view(self.regression.get_model(candidate.parent_model_version_id))
            if parent.model_version_id != candidate.model_version_id:
                base = parent
        return base

    def _gate_report(
        self,
        candidate: ModelVersion,
        *,
        base: ModelVersion | None = None,
        forced: bool = False,
        refresh: bool = False,
    ) -> PromotionGateReport:
        """Evaluate (or reuse) the A05 gate for a candidate model."""

        base = base if base is not None else self._gate_base_for(candidate)
        base_id = base.model_version_id if base else None
        fingerprint = self._dataset_fingerprint(candidate.project_id)
        cached = self.state.gate_reports.get(candidate.model_version_id)
        if (
            not refresh
            and cached is not None
            and cached.dataset_fingerprint == fingerprint.content_hash
            and cached.base_model_version_id == base_id
            and cached.policy_digest == self.policy.digest()
            and cached.forced == forced
        ):
            return cached

        snapshot_id = candidate.snapshot_id
        candidate_metrics = evaluate_on_snapshot(
            self.regression, candidate.model_version_id, snapshot_id
        )
        base_metrics = (
            evaluate_on_snapshot(self.regression, base.model_version_id, snapshot_id)
            if base is not None
            else None
        )
        candidate_snapshot = self._prediction_snapshot_for(
            candidate, reason=f"gate:{candidate.model_version_id}"
        )
        base_snapshot = (
            self._prediction_snapshot_for(base, reason=f"gate-base:{base.model_version_id}")
            if base is not None
            else None
        )
        response_ids = [entry.response_id for entry in candidate.response_schema]
        complete_rows, included, per_response = self._data_summary(
            candidate.project_id, response_ids, fingerprint=fingerprint.content_hash
        )
        report = self.gate.evaluate(
            candidate=candidate,
            base=base,
            candidate_metrics=candidate_metrics,
            base_metrics=base_metrics,
            candidate_snapshot=candidate_snapshot,
            base_snapshot=base_snapshot,
            complete_rows=complete_rows,
            included_combinations=included,
            actual_per_response=per_response,
            dataset_fingerprint=fingerprint.content_hash,
            forced=forced,
        )
        self.state.gate_reports[candidate.model_version_id] = report
        return report

    def _update_impact(
        self, candidate: ModelVersion, base: ModelVersion | None
    ) -> UpdateImpactReport | None:
        if base is None:
            return None
        candidate_snapshot = self._prediction_snapshot_for(
            candidate, reason=f"impact:{candidate.model_version_id}"
        )
        base_snapshot = self._prediction_snapshot_for(
            base, reason=f"impact-base:{base.model_version_id}"
        )
        report = analyze_update_impact(
            project_id=candidate.project_id,
            base_model_version_id=base.model_version_id,
            candidate=candidate,
            candidate_snapshot=candidate_snapshot,
            base_snapshot=base_snapshot,
            actuals=self._actual_index(candidate.project_id),
            policy=self.policy,
        )
        self.state.impacts[candidate.model_version_id] = report
        return report

    # ------------------------------------------------------------------
    # WO-R11-0001 — streaming strategies
    # ------------------------------------------------------------------
    def _strategy_basis(
        self, model: ModelVersion, response_ids: Sequence[str]
    ) -> DesignBasis:
        """Rebuild the model's design basis in observation order for a replay."""

        return build_design_basis(
            model=model,
            factors=self.data.list_factors(model.project_id),
            combinations=self._list_combinations(model.project_id, included_only=True),
            measurements=self._list_actual_measurements(model.project_id),
            response_ids=response_ids,
        )

    def _strategy_candidate(
        self,
        job: UpdateJob,
        *,
        reference: ModelVersion,
        base: ModelVersion | None,
        snapshot_id: str | None,
    ) -> tuple[ModelVersion, dict[str, Any]]:
        """Estimate a streaming strategy and turn it into a CANDIDATE model version.

        The full-retrain reference is fitted first (it is the basis' source and the
        fallback), then the strategy replays the same ordered rows. Anything that makes
        the strategy unusable — a diverged run, an ill-conditioned design, an accuracy
        drift beyond the Gate A bound, a materialisation the regression engine refuses
        — falls back to the reference **with an explicit change event and evidence**;
        the update never silently becomes something other than what was requested
        (Gate A §6.10).
        """

        parameters = resolve_strategy_parameters(
            job.strategy,
            forgetting_factor=job.forgetting_factor,
            window_size=job.window_size,
            learning_rate=job.learning_rate,
            epochs=self.settings.strategy_sgd_epochs,
            prior_covariance=self.settings.strategy_prior_covariance,
        )
        response_ids = [entry.response_id for entry in reference.response_schema]
        evidence: dict[str, Any] = {
            "strategy": job.strategy.value,
            "parameters": parameters.to_dict(),
            "fallback": False,
            "reference_model_version_id": reference.model_version_id,
        }

        def fall_back(reason: str, **extra: Any) -> tuple[ModelVersion, dict[str, Any]]:
            evidence.update({**extra, "fallback": True, "fallback_reason": reason})
            self.state.append_event(
                project_id=job.project_id,
                event_type="UPDATE_STRATEGY_FALLBACK",
                message=(
                    f"strategy {job.strategy.value} fell back to the full-retrain "
                    f"reference: {reason}"
                ),
                job_id=job.job_id,
                model_version_id=reference.model_version_id,
                base_model_version_id=base.model_version_id if base else None,
                detail=dict(evidence),
            )
            return reference, evidence

        if base is None:
            return fall_back(
                "a streaming strategy needs an active champion to update; the first "
                "model is always a full retrain"
            )
        try:
            basis = self._strategy_basis(reference, response_ids)
        except ValidationError as exc:
            return fall_back(f"the replay basis could not be rebuilt: {exc.message}")
        reference_fit = fit_strategy(
            UpdateStrategy.FULL_RETRAIN,
            basis,
            resolve_strategy_parameters(UpdateStrategy.FULL_RETRAIN),
        )
        drift: dict[str, Any] = {"detected": False, "kind": "unavailable"}
        try:
            drift = detect_drift(
                basis,
                reference_fit.coefficients,
                threshold=self.policy.drift_threshold,
            ).to_dict()
        except StrategyError as exc:
            drift = {"detected": False, "kind": "unavailable", "reason": str(exc)}

        try:
            fit = fit_strategy(job.strategy, basis, parameters)
        except StrategyError as exc:
            return fall_back(f"the strategy could not be estimated: {exc}", drift=drift)
        ratio = degradation_ratio(fit, reference_fit)
        numerical = {
            "condition_number": finite_number(fit.condition_number),
            "condition_number_finite": math.isfinite(fit.condition_number),
            "rank_deficient": fit.info.rank_deficient,
            "numerical_rank": fit.info.numerical_rank,
            "design_parameters": basis.n_parameters,
            "diverged": fit.diverged,
            "message": fit.info.message,
            "recursion_delta": finite_number(fit.info.recursion_delta),
            "degradation_vs_reference": finite_number(ratio),
            "degradation_finite": ratio is not None and math.isfinite(ratio),
            "drift": drift,
        }
        diagnostics = {
            "strategy": job.strategy.value,
            "parameters": parameters.to_dict(),
            "numerical": numerical,
            "rows_used": fit.rows_used,
            "features": basis.n_features,
            "columns": list(basis.columns),
            "strategy_rmse": fit.macro.get("rmse"),
            "reference_rmse": reference_fit.macro.get("rmse"),
            "reference_model_version_id": reference.model_version_id,
            "coefficient_digest": fit.digest(),
            "computed_by": "backend/modules/adaptive/strategies.py",
        }
        evidence.update(
            {
                "rows_used": fit.rows_used,
                "features": basis.n_features,
                "strategy_rmse": finite_number(fit.macro.get("rmse")),
                "reference_rmse": finite_number(reference_fit.macro.get("rmse")),
                "degradation_vs_reference": finite_number(ratio),
                "rank_deficient": fit.info.rank_deficient,
                "condition_number": finite_number(fit.condition_number),
                "coefficient_digest": fit.digest(),
                "drift": drift,
                "fit_seconds": round(fit.seconds, 6),
                "numerical": numerical,
            }
        )
        problems: list[str] = []
        if fit.diverged:
            problems.append(f"the run diverged ({fit.info.message})")
        condition = fit.condition_number
        if not math.isfinite(condition) or condition > self.policy.max_condition_proxy:
            problems.append(
                f"the design's condition number {condition:.6g} exceeds the policy bound"
            )
        drifting = bool(drift.get("detected"))
        limit = (
            self.policy.max_drift_degradation_ratio
            if drifting
            else self.policy.max_stationary_degradation_ratio
        )
        if ratio is None or not math.isfinite(ratio) or ratio > limit:
            problems.append(
                f"accuracy is {ratio:.4%} worse than the full-retrain reference "
                f"(bound {limit:.2%} for {'drifting' if drifting else 'stationary'} data)"
                if ratio is not None
                else "the strategy produced no comparable accuracy"
            )
        if problems:
            return fall_back("; ".join(problems), **evidence)
        try:
            candidate = materialise_strategy_model(
                self.regression,
                reference=reference,
                basis=basis,
                fit=fit,
                strategy=job.strategy,
                parent_model_version_id=base.model_version_id,
                snapshot_id=snapshot_id,
                diagnostics=diagnostics,
            )
        except AMREError as exc:
            return fall_back(
                f"the strategy coefficients could not be registered ({(exc.code.value if hasattr(exc, 'code') else 'error')}: {exc})",
                **evidence,
            )
        evidence["candidate_model_version_id"] = candidate.model_version_id
        self.state.append_event(
            project_id=job.project_id,
            event_type="STRATEGY_CANDIDATE_CREATED",
            message=(
                f"strategy {job.strategy.value} produced candidate "
                f"{candidate.version_label} from {fit.rows_used} replayed row(s)"
            ),
            job_id=job.job_id,
            model_version_id=candidate.model_version_id,
            base_model_version_id=base.model_version_id,
            detail={
                "strategy": job.strategy.value,
                "parameters": parameters.to_dict(),
                "degradation_vs_reference": ratio,
                "condition_number": fit.condition_number,
                "drift": drift,
            },
        )
        return candidate, evidence

    def evaluate_strategies(
        self,
        *,
        rows: int = 96,
        seed: int = 42,
        noise: float = 0.30,
        project_id: str | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Run the controlled comparison and record which strategies are proven.

        Only synthetic streams are used (no project data), and the verdicts are stored in
        the engine state: a strategy recorded as ``rejected`` is refused by
        ``request_update`` until the comparison is run again, so a strategy that failed
        its own evidence can never be requested back into production by accident.
        """

        if project_id is not None:
            self.data.get_project(project_id)
        report = run_controlled_comparison(rows=rows, seed=seed, noise=noise)
        if persist:
            with self._lock:
                self.state.strategy_verdicts = {
                    name: dict(verdict) for name, verdict in report["verdicts"].items()
                }
                self.state.strategy_report = {
                    key: report[key]
                    for key in (
                        "generated_at",
                        "synthetic",
                        "reference_strategy",
                        "rows",
                        "seed",
                        "noise",
                        "criteria",
                        "note",
                    )
                    if key in report
                }
                if project_id is not None:
                    self.state.append_event(
                        project_id=project_id,
                        event_type="STRATEGY_COMPARISON_EVALUATED",
                        message=
                        (
                            "controlled stationary/drift comparison: "
                            + ", ".join(
                                f"{name}={verdict['status']}"
                                for name, verdict in report["verdicts"].items()
                            )
                        ),
                        detail={"verdicts": report["verdicts"]},
                    )
                self._save()
        return report

    def get_strategy_verdicts(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: dict(verdict) for name, verdict in self.state.strategy_verdicts.items()
            }

    def get_strategy_report(self) -> dict[str, Any]:
        with self._lock:
            return {
                "report": dict(self.state.strategy_report),
                "verdicts": {
                    name: dict(verdict)
                    for name, verdict in self.state.strategy_verdicts.items()
                },
                "supported_strategies": sorted(
                    item.value for item in SUPPORTED_STRATEGIES
                ),
            }

    # ------------------------------------------------------------------
    # AdaptiveEngineProtocol — jobs (A01)
    # ------------------------------------------------------------------
    def request_update(self, project_id: str, payload: UpdateRequest) -> UpdateJob:
        with self._lock:
            self.data.get_project(project_id)
            if payload.strategy not in SUPPORTED_STRATEGIES:
                self.state.append_event(
                    project_id=project_id,
                    event_type="UPDATE_STRATEGY_REJECTED",
                    message=(
                        f"strategy {payload.strategy.value} is not executable in this build"
                    ),
                    detail={"strategy": payload.strategy.value},
                )
                self._save()
                raise ValidationError(
                    f"update strategy {payload.strategy.value!r} is not executable in this "
                    "build; see backend/modules/adaptive/ADR.md (§7, R1.1 re-review)"
                )
            try:
                parameters = resolve_strategy_parameters(
                    payload.strategy,
                    forgetting_factor=payload.forgetting_factor,
                    window_size=payload.window_size,
                    learning_rate=payload.learning_rate,
                    epochs=self.settings.strategy_sgd_epochs,
                    prior_covariance=self.settings.strategy_prior_covariance,
                )
            except ValidationError as exc:
                self.state.append_event(
                    project_id=project_id,
                    event_type="UPDATE_STRATEGY_REJECTED",
                    message=exc.message,
                    detail={
                        "strategy": payload.strategy.value,
                        "forgetting_factor": payload.forgetting_factor,
                        "window_size": payload.window_size,
                        "learning_rate": payload.learning_rate,
                        "reason": "invalid parameters for this strategy",
                    },
                )
                self._save()
                raise
            verdict = self.state.strategy_verdicts.get(payload.strategy.value)
            if verdict is not None and verdict.get("status") == "rejected":
                reasons = "; ".join(verdict.get("reasons") or []) or "see the strategy report"
                self.state.append_event(
                    project_id=project_id,
                    event_type="UPDATE_STRATEGY_REJECTED",
                    message=(
                        f"strategy {payload.strategy.value} was rejected by its controlled "
                        f"comparison: {reasons}"
                    ),
                    detail={
                        "strategy": payload.strategy.value,
                        "verdict": verdict,
                    },
                )
                self._save()
                raise ValidationError(
                    f"update strategy {payload.strategy.value!r} was rejected by the "
                    f"controlled comparison recorded for this deployment: {reasons}. "
                    "Re-evaluate it with AdaptiveLearningEngine.evaluate_strategies after "
                    "the cause is understood; other strategies (full_retrain included) "
                    "remain available"
                )
            base = self._base_model(project_id, payload.base_model_version_id)
            fingerprint = self._dataset_fingerprint(project_id)
            key = (
                f"idempotency:{payload.idempotency_key}"
                if payload.idempotency_key
                else self._request_fingerprint(project_id, payload, base, fingerprint, parameters)
            )

            existing_id = self.state.idempotency.get(key)
            if existing_id:
                existing = self.state.jobs.get(existing_id)
                if existing is not None and (
                    payload.idempotency_key is not None or self._is_duplicate(existing)
                ):
                    self.state.append_event(
                        project_id=project_id,
                        event_type="UPDATE_DEDUPLICATED",
                        message=(
                            "an identical update event was already accepted; the existing job "
                            "was returned instead of starting a second run"
                        ),
                        job_id=existing.job_id,
                        model_version_id=existing.candidate_model_id,
                        base_model_version_id=existing.base_model_version_id,
                        detail={
                            "existing_status": existing.status.value,
                            "idempotency_key": payload.idempotency_key,
                        },
                    )
                    self._save()
                    return existing
                self.state.idempotency.pop(key, None)

            job = UpdateJob(
                job_id=new_id("job"),
                project_id=project_id,
                trigger_type=payload.trigger_type,
                strategy=payload.strategy,
                status=JobStatus.QUEUED,
                requested_by="user",
                requested_at=self._now(),
                base_model_version_id=base.model_version_id if base else None,
                auto_promote=payload.auto_promote,
                idempotency_key=payload.idempotency_key,
                forgetting_factor=parameters.forgetting_factor,
                window_size=parameters.window_size,
                learning_rate=parameters.learning_rate,
                progress=0.0,
                steps=[],
                notes=payload.notes,
            )
            self.state.jobs[job.job_id] = job
            self.state.traces[job.job_id] = WorkflowTrace.create()
            self.state.record_fingerprint(
                project_id, job.job_id, fingerprint, self.settings.max_fingerprints_per_project
            )
            self.state.idempotency[key] = job.job_id
            self.state.append_event(
                project_id=project_id,
                event_type="UPDATE_REQUESTED",
                message=f"update job queued ({payload.trigger_type.value}/{payload.strategy.value})",
                job_id=job.job_id,
                base_model_version_id=job.base_model_version_id,
                detail={
                    "trigger_type": payload.trigger_type.value,
                    "strategy": payload.strategy.value,
                    "auto_promote": payload.auto_promote,
                    "dataset_fingerprint": fingerprint.content_hash,
                    "actual_measurements": fingerprint.actual_measurement_count,
                },
            )
            self._save()
            return job

    def _is_duplicate(self, existing: UpdateJob) -> bool:
        """A01: in-flight duplicates always collide; a completed one only briefly.

        An identical event that is still queued/running must never run twice. An
        identical event that *finished* within ``dedupe_window_seconds`` is the same
        double-submit and is answered with the finished job; after that window a
        deliberate re-run is allowed (nothing about the dataset changed, so the
        result would be identical anyway).
        """

        if existing.status in {JobStatus.QUEUED, JobStatus.RUNNING}:
            return True
        if existing.status is not JobStatus.SUCCEEDED:
            return False
        window = float(self.settings.dedupe_window_seconds)
        if window <= 0:
            return False
        if existing.finished_at is None:  # pragma: no cover - SUCCEEDED requires finished_at
            return True
        age = (self._now() - existing.finished_at).total_seconds()
        return age <= window

    @staticmethod
    def _request_fingerprint(
        project_id: str,
        payload: UpdateRequest,
        base: ModelVersion | None,
        fingerprint: DatasetFingerprint,
        parameters: Any | None = None,
    ) -> str:
        """Identity of one update event (A01 duplicate-execution prevention)."""

        return content_hash(
            {
                "project_id": project_id,
                "trigger_type": payload.trigger_type.value,
                "strategy": payload.strategy.value,
                "strategy_parameters": (
                    parameters.to_dict() if parameters is not None else None
                ),
                "base_model_version_id": base.model_version_id if base else None,
                "auto_promote": payload.auto_promote,
                "notes": payload.notes,
                "dataset": fingerprint.content_hash,
            }
        )

    def train_candidate(self, job_id: str) -> UpdateJob:
        with self._lock:
            job = self._job(job_id)
            if job.status is not JobStatus.QUEUED:
                raise InvalidStateTransitionError(
                    f"update job {job_id} is {job.status.value}, not QUEUED"
                )
            running = self.state.running.get(job.project_id)
            if running and running != job_id:
                raise ConflictError(
                    f"another update job ({running}) is already running for this project",
                    details=[detail("job_id", running)],
                )
            self.state.running[job.project_id] = job_id
            started = self._now()
            job = self._rewrite_job(
                job, status=JobStatus.RUNNING, started_at=started, progress=1.0
            )
            self.state.jobs[job_id] = job
            self.state.append_event(
                project_id=job.project_id,
                event_type="JOB_STARTED",
                message="update job started",
                job_id=job_id,
                base_model_version_id=job.base_model_version_id,
                detail={"strategy": job.strategy.value, "trigger": job.trigger_type.value},
            )
            self._save()
            try:
                return self.orchestrator.run(job)
            finally:
                self.state.running.pop(job.project_id, None)
                self._save()

    def _job(self, job_id: str) -> UpdateJob:
        job = self.state.jobs.get(job_id)
        if job is None:
            raise not_found("update_job", job_id)
        return job

    def get_job_status(self, job_id: str) -> UpdateJob:
        return self._job(job_id)

    def get_update_history(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> UpdateJobList:
        self.data.get_project(project_id)
        jobs = sorted(
            self.state.jobs_of(project_id),
            key=lambda job: (job.requested_at, job.job_id),
            reverse=True,
        )
        total = len(jobs)
        return UpdateJobList(
            items=jobs[offset : offset + limit], total=total, limit=limit, offset=offset
        )

    # ------------------------------------------------------------------
    # AdaptiveEngineProtocol — analysis
    # ------------------------------------------------------------------
    def compare_models(self, payload: ModelComparisonRequest) -> ModelComparisonResult:
        models: list[ModelVersion] = []
        project_ids: set[str] = set()
        for model_id in payload.model_ids:
            model = self._view(self.regression.get_model(model_id))
            models.append(model)
            project_ids.add(model.project_id)
        if len(project_ids) != 1:
            raise ValidationError("models from different projects cannot be compared")
        basis = self._shared_basis(models, payload.snapshot_id)
        metrics, note = self._comparison_metrics(models, basis)
        return build_model_comparison(
            models=models,
            metric=payload.metric,
            snapshot_id=basis,
            metrics_by_model=metrics,
            basis_note=note,
        )

    def analyze_weight_delta(self, payload: WeightDeltaRequest) -> WeightDeltaReport:
        candidate = self._view(self.regression.get_model(payload.candidate_model_id))
        base = self._view(self.regression.get_model(payload.base_model_version_id))
        report = analyze_weight_evolution(
            candidate,
            base,
            response_id=payload.response_id,
            top_n=payload.top_n,
            history=self._coefficient_history(candidate.project_id),
        )
        return weight_delta_report(report, request=payload)

    def analyze_combination_impact(
        self, payload: CombinationImpactRequest
    ) -> CombinationImpactReport:
        self._view(self.regression.get_model(payload.model_version_id))
        return self.impact_analyzer.analyze(payload)

    # ------------------------------------------------------------------
    # AdaptiveEngineProtocol — lifecycle
    # ------------------------------------------------------------------
    def validate_candidate(self, model_version_id: str) -> ModelVersion:
        with self._lock:
            model = self._view(self.regression.get_model(model_version_id))
            if model.status is ModelLifecycleStatus.VALIDATED:
                return model
            if model.status is not ModelLifecycleStatus.CANDIDATE:
                assert_transition(model.status, ModelLifecycleStatus.VALIDATED)
            report = self._gate_report(model, refresh=True)
            self.state.append_event(
                project_id=model.project_id,
                event_type="GATE_EVALUATED",
                message=report.summary(),
                model_version_id=model_version_id,
                base_model_version_id=report.base_model_version_id,
                detail={
                    "passed": report.passed,
                    "failed_checks": [check.name for check in report.failed_checks],
                },
            )
            if not report.passed:
                self._save()
                raise gate_error(report)
            self._set_lifecycle(model_version_id, ModelLifecycleStatus.VALIDATED)
            self.state.append_event(
                project_id=model.project_id,
                event_type="CANDIDATE_VALIDATED",
                message="candidate passed the promotion gate and is VALIDATED",
                model_version_id=model_version_id,
                base_model_version_id=report.base_model_version_id,
            )
            self._save()
            return self._view(self.regression.get_model(model_version_id))

    def promote_model(
        self, model_version_id: str, payload: PromoteModelRequest
    ) -> ModelVersion:
        with self._lock:
            model = self._view(self.regression.get_model(model_version_id))
            project_id = model.project_id
            if model.status is ModelLifecycleStatus.ACTIVE:
                return model
            current = self._resolve_active(project_id)
            current_id = current.model_version_id if current else None
            if (
                payload.expected_active_model_version_id is not None
                and payload.expected_active_model_version_id != current_id
            ):
                raise ConflictError(
                    "the active model changed since this promotion was prepared",
                    details=[
                        detail("expected_active_model_version_id", f"active is {current_id}")
                    ],
                )
            if (
                current_id is not None
                and model.parent_model_version_id is not None
                and model.parent_model_version_id != current_id
            ):
                raise ConflictError(
                    "candidate is stale: it was trained against a model that is no longer ACTIVE",
                    details=[
                        detail(
                            "parent_model_version_id",
                            f"{model.parent_model_version_id}; active is {current_id}",
                        )
                    ],
                )
            if model.status is ModelLifecycleStatus.ARCHIVED:
                raise ConflictError(
                    "an ARCHIVED model is restored with rollback_model, not promoted"
                )
            if model.status is ModelLifecycleStatus.CANDIDATE and not payload.force:
                raise InvalidStateTransitionError(
                    "a CANDIDATE must be VALIDATED before promotion (or pass force=true)"
                )
            if model.status is ModelLifecycleStatus.REJECTED:
                assert_transition(model.status, ModelLifecycleStatus.ACTIVE)

            report: PromotionGateReport | None = None
            if payload.force:
                try:
                    report = self._gate_report(model, forced=True, refresh=True)
                except AMREError:
                    report = None
            else:
                report = self._gate_report(model)
                if not report.passed:
                    self.state.append_event(
                        project_id=project_id,
                        event_type="PROMOTION_BLOCKED",
                        message=report.summary(),
                        model_version_id=model_version_id,
                        base_model_version_id=report.base_model_version_id,
                        detail={
                            "failed_checks": [check.name for check in report.failed_checks]
                        },
                    )
                    self._save()
                    raise gate_error(report)

            prediction = self._prediction_snapshot_for(
                model, reason=f"promotion:{model_version_id}"
            )
            now = self._now()
            base_metric: float | None = None
            candidate_metric: float | None = None
            if report is not None:
                for check in report.checks:
                    if check.name == "validation_performance" and isinstance(
                        check.actual, dict
                    ):
                        base_metric = check.actual.get("base")
                        candidate_metric = check.actual.get("candidate")
            decision = PromotionDecision(
                decision=PromotionDecisionType.PROMOTED,
                reason=self._decision_reason(payload.reason, report),
                decided_at=now,
                compared_to_model_id=current_id,
                metric_name=self.policy.metric.value,
                metric_delta=(
                    (float(candidate_metric) - float(base_metric))
                    if candidate_metric is not None and base_metric is not None
                    else None
                ),
            )
            if current_id is not None and current_id != model_version_id:
                current_record = self.state.models.get(current_id)
                if current_record is not None and can_transition(
                    ModelLifecycleStatus(current_record.status), ModelLifecycleStatus.ARCHIVED
                ):
                    self._set_lifecycle(current_id, ModelLifecycleStatus.ARCHIVED)
            self._set_lifecycle(
                model_version_id,
                ModelLifecycleStatus.ACTIVE,
                decision=decision,
                prediction_snapshot_id=prediction.prediction_snapshot_id,
            )
            self.state.active[project_id] = model_version_id
            self.state.active_initialized.add(project_id)
            self.state.active_prediction_snapshot[project_id] = (
                prediction.prediction_snapshot_id
            )
            self.state.append_event(
                project_id=project_id,
                event_type="MODEL_PROMOTED",
                message=f"{model.version_label} promoted to ACTIVE",
                model_version_id=model_version_id,
                base_model_version_id=current_id,
                detail={
                    "prediction_snapshot_id": prediction.prediction_snapshot_id,
                    "reason": payload.reason,
                    "forced": payload.force,
                    "metric": self.policy.metric.value,
                    "metric_delta": decision.metric_delta,
                    "gate_passed": report.passed if report else None,
                },
            )
            self._save()
            return self._view(self.regression.get_model(model_version_id))

    @staticmethod
    def _decision_reason(reason: str, report: PromotionGateReport | None) -> str:
        if report is not None and report.forced:
            return f"{reason} [forced: {report.summary()}]"
        return reason

    def reject_model(self, model_version_id: str, payload: RejectModelRequest) -> ModelVersion:
        with self._lock:
            model = self._view(self.regression.get_model(model_version_id))
            assert_transition(model.status, ModelLifecycleStatus.REJECTED)
            decision = PromotionDecision(
                decision=PromotionDecisionType.REJECTED,
                reason=payload.reason,
                decided_at=self._now(),
            )
            self._set_lifecycle(
                model_version_id, ModelLifecycleStatus.REJECTED, decision=decision
            )
            self.state.append_event(
                project_id=model.project_id,
                event_type="MODEL_REJECTED",
                message=f"{model.version_label} rejected: {payload.reason}",
                model_version_id=model_version_id,
                base_model_version_id=model.parent_model_version_id,
                detail={"reason": payload.reason},
            )
            self._save()
            return self._view(self.regression.get_model(model_version_id))

    def rollback_model(self, project_id: str, payload: RollbackModelRequest) -> RollbackResult:
        with self._lock:
            self.data.get_project(project_id)
            target = self._view(self.regression.get_model(payload.target_model_version_id))
            if target.project_id != project_id:
                raise ValidationError("target model belongs to another project")
            current = self._resolve_active(project_id)
            current_id = current.model_version_id if current else None
            if target.status is ModelLifecycleStatus.ACTIVE:
                raise ConflictError("target model is already ACTIVE")
            assert_transition(target.status, ModelLifecycleStatus.ACTIVE)
            if target.status is not ModelLifecycleStatus.ARCHIVED:
                raise InvalidStateTransitionError(
                    f"only an ARCHIVED model can be rolled back to; target is {target.status.value}"
                )

            stored_record = self.state.models.get(target.model_version_id)
            previous_snapshot_id = (
                stored_record.prediction_snapshot_id if stored_record is not None else None
            )
            stored = (
                self.state.prediction_snapshots.get(previous_snapshot_id)
                if previous_snapshot_id
                else None
            )
            current_combinations = {
                combination.combination_id
                for combination in self._list_combinations(project_id, included_only=True)
            }
            restored_stored = stored is not None and set(stored.combinations) == current_combinations
            prediction = (
                stored if restored_stored else self._prediction_snapshot_for(target, reason=f"rollback:{target.model_version_id}")
            )
            assert prediction is not None

            now = self._now()
            archived: list[str] = []
            if current_id is not None and current_id != target.model_version_id:
                current_record = self.state.models.get(current_id)
                if current_record is not None and can_transition(
                    ModelLifecycleStatus(current_record.status), ModelLifecycleStatus.ARCHIVED
                ):
                    self._set_lifecycle(current_id, ModelLifecycleStatus.ARCHIVED)
                    archived.append(current_id)
            decision = PromotionDecision(
                decision=PromotionDecisionType.PROMOTED,
                reason=f"rollback: {payload.reason}",
                decided_at=now,
                compared_to_model_id=current_id,
            )
            self._set_lifecycle(
                target.model_version_id,
                ModelLifecycleStatus.ACTIVE,
                decision=decision,
                prediction_snapshot_id=prediction.prediction_snapshot_id,
            )
            self.state.active[project_id] = target.model_version_id
            self.state.active_initialized.add(project_id)
            self.state.active_prediction_snapshot[project_id] = prediction.prediction_snapshot_id
            self.state.append_event(
                project_id=project_id,
                event_type="MODEL_ROLLED_BACK",
                message=f"{target.version_label} restored as ACTIVE: {payload.reason}",
                model_version_id=target.model_version_id,
                base_model_version_id=current_id,
                detail={
                    "previous_active_model_version_id": current_id,
                    "archived_model_ids": archived,
                    "prediction_snapshot_id": prediction.prediction_snapshot_id,
                    "restored_stored_prediction_snapshot": restored_stored,
                    "actual_measurements_retained": True,
                },
            )
            self._save()
            return RollbackResult(
                project_id=project_id,
                previous_active_model_version_id=current_id,
                active_model_version_id=target.model_version_id,
                archived_model_ids=archived,
                rolled_back_at=now,
            )

    def get_active_model(self, project_id: str) -> ModelVersion | None:
        with self._lock:
            self.data.get_project(project_id)
            return self._resolve_active(project_id)

    # ------------------------------------------------------------------
    # WO-0003 evidence getters (module-only; not part of the frozen protocol)
    # ------------------------------------------------------------------
    def get_change_history(
        self, project_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        events = [event for event in self.state.change_events if event.project_id == project_id]
        events.sort(key=lambda event: event.sequence)
        return [event.to_dict() for event in events[offset : offset + limit]]

    def get_job_trace(self, job_id: str) -> dict[str, Any]:
        trace = self.state.traces.get(job_id)
        if trace is None:
            raise not_found("job_trace", job_id)
        return {"job_id": job_id, "stages": [stage.to_dict() for stage in trace.stages]}

    def get_gate_report(self, model_version_id: str) -> dict[str, Any]:
        report = self.state.gate_reports.get(model_version_id)
        if report is None:
            raise not_found("gate_report", model_version_id)
        return report.to_dict()

    def get_update_impact(self, model_version_id: str) -> dict[str, Any]:
        impact = self.state.impacts.get(model_version_id)
        if impact is None:
            raise not_found("update_impact", model_version_id)
        return impact.to_dict()

    def get_prediction_snapshot(self, prediction_snapshot_id: str) -> dict[str, Any]:
        snapshot = self.state.prediction_snapshots.get(prediction_snapshot_id)
        if snapshot is None:
            raise not_found("prediction_snapshot", prediction_snapshot_id)
        return snapshot.to_dict()

    def get_active_prediction_snapshot(self, project_id: str) -> dict[str, Any] | None:
        snapshot_id = self.state.active_prediction_snapshot.get(project_id)
        if not snapshot_id:
            return None
        snapshot = self.state.prediction_snapshots.get(snapshot_id)
        return snapshot.to_dict() if snapshot else None

    def get_weight_evolution(
        self, candidate_model_id: str, base_model_version_id: str, *, top_n: int | None = None
    ) -> WeightEvolutionReport:
        candidate = self._view(self.regression.get_model(candidate_model_id))
        base = self._view(self.regression.get_model(base_model_version_id))
        return analyze_weight_evolution(
            candidate,
            base,
            top_n=top_n,
            history=self._coefficient_history(candidate.project_id),
        )

    def _coefficient_history(self, project_id: str) -> tuple[dict[str, Any], ...]:
        return self.lifecycle.history(project_id)

    def get_operational_metrics(self, project_id: str) -> dict[str, Any]:
        """A08 operational metrics for one project."""

        self.data.get_project(project_id)
        jobs = sorted(self.state.jobs_of(project_id), key=lambda job: job.requested_at)
        metrics = [self.state.metrics[job.job_id] for job in jobs if job.job_id in self.state.metrics]
        held = sum(
            1
            for record in self.state.models.values()
            if record.project_id == project_id
            and record.promotion_decision is not None
            and record.promotion_decision.get("decision") == PromotionDecisionType.HELD.value
        )
        promotions = sum(
            1
            for event in self.state.change_events
            if event.project_id == project_id and event.event_type == "MODEL_PROMOTED"
        )
        rollbacks = sum(
            1
            for event in self.state.change_events
            if event.project_id == project_id and event.event_type == "MODEL_ROLLED_BACK"
        )
        fingerprint = self._dataset_fingerprint(project_id)
        entries = self.state.fingerprints.get(project_id, [])
        first_fingerprint = entries[0][1] if entries else None
        return {
            "project_id": project_id,
            "jobs": {
                "total": len(jobs),
                "succeeded": sum(1 for job in jobs if job.status is JobStatus.SUCCEEDED),
                "failed": sum(1 for job in jobs if job.status is JobStatus.FAILED),
                "queued": sum(1 for job in jobs if job.status is JobStatus.QUEUED),
                "held_promotions": held,
            },
            "promotions": promotions,
            "rollbacks": rollbacks,
            "timings_seconds": {
                "per_job": [
                    {
                        "job_id": item.job_id,
                        "total": item.total_seconds,
                        "training": item.training_seconds,
                        "reprediction": item.reprediction_seconds,
                        "impact": item.impact_seconds,
                    }
                    for item in metrics
                ],
                "training": _series([item.training_seconds for item in metrics]),
                "reprediction": _series([item.reprediction_seconds for item in metrics]),
                "impact": _series([item.impact_seconds for item in metrics]),
                "total": _series([item.total_seconds for item in metrics]),
            },
            "actual_data": {
                "current_measurements": fingerprint.actual_measurement_count,
                "current_combinations": fingerprint.combination_count,
                "initial_measurements": (
                    first_fingerprint.actual_measurement_count if first_fingerprint else None
                ),
                "growth_since_first_job": (
                    fingerprint.actual_measurement_count
                    - first_fingerprint.actual_measurement_count
                    if first_fingerprint
                    else None
                ),
            },
            "prediction_error_trend": [
                {
                    "job_id": item.job_id,
                    "candidate_metric": item.metric_value,
                    "base_metric": item.base_metric_value,
                    "metric": self.policy.metric.value,
                }
                for item in metrics
                if item.metric_value is not None
            ],
            "model_performance_trend": [
                {
                    "model_version_id": record.model_version_id,
                    "version_label": record.version_label,
                    "status": record.status,
                    "trained_at": record.trained_at,
                    "metric": (record.evaluation or {}).get("metric"),
                    "value": (record.evaluation or {}).get("value"),
                }
                for record in sorted(
                    (
                        record
                        for record in self.state.models.values()
                        if record.project_id == project_id
                    ),
                    key=lambda record: (
                        record.trained_at or record.created_at,
                        record.model_version_id,
                    ),
                )
            ],
        }

    # ------------------------------------------------------------------
    # A01 automatic update policy
    # ------------------------------------------------------------------
    def get_auto_update_policy(self, project_id: str) -> AutoUpdatePolicy:
        self.data.get_project(project_id)
        document = self.state.auto_policies.get(project_id)
        return AutoUpdatePolicy.from_dict(document) if document else AutoUpdatePolicy()

    def set_auto_update_policy(
        self, project_id: str, policy: AutoUpdatePolicy
    ) -> AutoUpdatePolicy:
        """Activate or deactivate (``enabled=False``) the automatic update policy."""

        with self._lock:
            self.data.get_project(project_id)
            policy = policy.validate()
            self.state.auto_policies[project_id] = policy.to_dict()
            self.state.append_event(
                project_id=project_id,
                event_type="AUTO_UPDATE_POLICY_CHANGED",
                message=(
                    f"auto update policy {'enabled' if policy.enabled else 'disabled'}"
                ),
                detail=policy.to_dict(),
            )
            self._save()
            return policy

    def evaluate_auto_update(self, project_id: str) -> dict[str, Any]:
        """Decide whether the policy asks for an update now (read-only)."""

        with self._lock:
            self.data.get_project(project_id)
            policy = self.get_auto_update_policy(project_id)
            fingerprint = self._dataset_fingerprint(project_id)
            previous = None
            for job_id, stored in reversed(self.state.fingerprints.get(project_id, [])):
                previous = stored
                break
            delta = fingerprint.delta(previous)
            if previous is None:
                # No previous job: the active model's dataset snapshot is the baseline.
                active = self._resolve_active(project_id)
                baseline = None
                if active is not None and active.snapshot_id:
                    try:
                        baseline = self.data.get_snapshot(active.snapshot_id)
                    except NotFoundError:
                        baseline = None
                if baseline is not None:
                    delta = DatasetDelta(
                        detectable=False,
                        actual_measurement_delta=(
                            fingerprint.actual_measurement_count
                            - baseline.counts.measurement_actual
                        ),
                        combination_count_delta=(
                            fingerprint.combination_count - baseline.counts.combination_count
                        ),
                        reason="baseline is the active model snapshot",
                    )
            last_finished = max(
                (
                    job.finished_at
                    for job in self.state.jobs_of(project_id)
                    if job.finished_at is not None
                ),
                default=None,
            )
            evidence: dict[str, Any] = {
                "new_actual_measurements": delta.new_measurements,
                "actual_measurement_delta": delta.actual_measurement_delta,
                "changed_measurements": delta.changed_measurements,
                "removed_measurements": delta.removed_measurements,
                "last_update_finished_at": _iso(last_finished) if last_finished else None,
                "policy": policy.to_dict(),
            }
            if not policy.enabled:
                return {
                    "should_update": False,
                    "trigger_type": None,
                    "reason": "auto update policy is disabled",
                    "evidence": evidence,
                }
            if self._resolve_active(project_id) is None and previous is None:
                if fingerprint.actual_measurement_count > 0:
                    return {
                        "should_update": True,
                        "trigger_type": UpdateTriggerType.DATA_THRESHOLD.value,
                        "reason": "no active model yet: bootstrap update",
                        "evidence": evidence,
                    }
                return {
                    "should_update": False,
                    "trigger_type": None,
                    "reason": "no active model and no ACTUAL data",
                    "evidence": evidence,
                }
            new_measurements = max(delta.new_measurements, delta.actual_measurement_delta)
            if new_measurements >= policy.min_new_actual_measurements:
                return {
                    "should_update": True,
                    "trigger_type": UpdateTriggerType.DATA_THRESHOLD.value,
                    "reason": f"{new_measurements} new actual measurement(s)",
                    "evidence": evidence,
                }
            degradation = self._active_model_degradation(project_id)
            evidence["active_model_degradation_ratio"] = degradation
            if (
                policy.max_metric_degradation_ratio is not None
                and degradation is not None
                and degradation > policy.max_metric_degradation_ratio
            ):
                return {
                    "should_update": True,
                    "trigger_type": UpdateTriggerType.PERFORMANCE_DEGRADATION.value,
                    "reason": (
                        f"active model error degraded by {degradation:.1%} on current data"
                    ),
                    "evidence": evidence,
                }
            if policy.max_interval_hours is not None and last_finished is not None:
                age_hours = (self._now() - last_finished).total_seconds() / 3600.0
                evidence["hours_since_last_update"] = age_hours
                if age_hours >= float(policy.max_interval_hours):
                    return {
                        "should_update": True,
                        "trigger_type": UpdateTriggerType.SCHEDULED.value,
                        "reason": f"{age_hours:.1f}h since the last update",
                        "evidence": evidence,
                    }
            if policy.max_interval_hours is not None and last_finished is None:
                return {
                    "should_update": True,
                    "trigger_type": UpdateTriggerType.SCHEDULED.value,
                    "reason": "no completed update yet",
                    "evidence": evidence,
                }
            return {
                "should_update": False,
                "trigger_type": None,
                "reason": "no automatic update condition is met",
                "evidence": evidence,
            }

    def _active_model_degradation(self, project_id: str) -> float | None:
        """Ratio by which the active model's current error exceeds its own snapshot error.

        Both errors are measured the same way (in-sample on a dataset snapshot), so the
        ratio compares data, not estimation methods. Measuring the *current* data needs
        a fresh snapshot; that snapshot is only created when the policy asks for a
        performance rule at all.
        """

        active = self._resolve_active(project_id)
        if active is None or active.evaluation_metrics is None:
            return None
        try:
            stored = evaluate_on_snapshot(
                self.regression, active.model_version_id, active.snapshot_id
            ).rmse_macro
        except AMREError:
            return None
        if stored is None:
            return None
        probe = self.data.create_snapshot(
            project_id,
            SnapshotCreateRequest(
                label=f"degradation probe {_iso(self._now())}", include_predicted=False
            ),
        )
        try:
            current = evaluate_on_snapshot(
                self.regression, active.model_version_id, probe.snapshot_id
            ).rmse_macro
        except AMREError:
            return None
        if current is None:
            return None
        if stored <= 1e-12:
            # A perfect reference fit has no ratio; any measurable error is a full
            # degradation. Kept finite so it can be logged.
            return 1.0 if current > 1e-9 else 0.0
        return max(0.0, (current - stored) / abs(stored))

    def apply_auto_update(self, project_id: str, *, execute: bool = True) -> UpdateJob | None:
        """Run the policy's update when it asks for one; return the job (or ``None``)."""

        decision = self.evaluate_auto_update(project_id)
        if not decision["should_update"]:
            return None
        policy = self.get_auto_update_policy(project_id)
        job = self.request_update(
            project_id,
            UpdateRequest(
                trigger_type=UpdateTriggerType(decision["trigger_type"]),
                strategy=policy.strategy,
                notes=f"auto update: {decision['reason']}",
                auto_promote=policy.auto_promote,
            ),
        )
        if execute:
            return self.train_candidate(job.job_id)
        return job

    # ------------------------------------------------------------------
    # A02 benchmark (ADR evidence; never the production training path)
    # ------------------------------------------------------------------
    def benchmark_strategies(
        self,
        project_id: str,
        *,
        response_ids: Sequence[str] | None = None,
        test_size: float = 0.25,
        random_seed: int = 42,
    ) -> dict[str, Any]:
        from .benchmark import LearningStrategyBenchmark

        return LearningStrategyBenchmark(self.data, self.settings).run(
            project_id,
            response_ids=response_ids,
            test_size=test_size,
            random_seed=random_seed,
        )


__all__ = ["AdaptiveLearningEngine", "utcnow"]
