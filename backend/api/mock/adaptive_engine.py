"""Reference implementation of WO-0003 (AdaptiveEngineProtocol).

Update jobs, candidate training, model comparison, promotion and rollback over
the mock WO-0002 engine. The lifecycle state machine and the audit trail are the
contractual parts; the training itself is the mock least-squares fit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np

from backend.core.contracts.dto import (
    CombinationImpactEntry,
    CombinationImpactReport,
    CombinationImpactRequest,
    FitModelRequest,
    ModelComparisonRequest,
    ModelComparisonResult,
    ModelComparisonRow,
    PreprocessingRequestInput,
    PromoteModelRequest,
    RejectModelRequest,
    RollbackModelRequest,
    RollbackResult,
    SnapshotCreateRequest,
    UpdateJobList,
    UpdateRequest,
    WeightDeltaEntry,
    WeightDeltaReport,
    WeightDeltaRequest,
)
from backend.core.contracts.entities import (
    JobError,
    JobStepLog,
    ModelVersion,
    PromotionDecision,
    UpdateJob,
    assert_transition,
)
from backend.core.contracts.enums import (
    AlgorithmName,
    FactorType,
    ImpactStrategy,
    JobStatus,
    JobStep,
    MetricName,
    ModelLifecycleStatus,
    PromotionDecisionType,
    StepStatus,
)
from backend.core.contracts.errors import (
    ArtifactUnavailableError,
    ConflictError,
    InsufficientDataError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
    detail,
    not_found,
)
from backend.core.contracts.ids import new_id
from backend.core.contracts.protocols import DataEngineProtocol, RegressionEngineProtocol

from .store import Store


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MockAdaptiveEngine:
    """WO-0003 reference implementation."""

    def __init__(
        self,
        store: Store,
        data: DataEngineProtocol,
        regression: RegressionEngineProtocol,
    ) -> None:
        self.store = store
        self.data = data
        self.regression = regression

    # ------------------------------------------------------------------
    # jobs
    # ------------------------------------------------------------------
    def request_update(self, project_id: str, payload: UpdateRequest) -> UpdateJob:
        self.data.get_project(project_id)
        base_id = payload.base_model_version_id or self.store.active_models.get(project_id)
        if base_id is not None:
            base = self.store.models.get(base_id)
            if base is None:
                raise not_found("model_version", base_id)
            if base.project_id != project_id:
                raise ValidationError("base model belongs to another project")
        job = UpdateJob(
            job_id=new_id("job"),
            project_id=project_id,
            trigger_type=payload.trigger_type,
            strategy=payload.strategy,
            status=JobStatus.QUEUED,
            requested_by="user",
            requested_at=utcnow(),
            base_model_version_id=base_id,
            auto_promote=payload.auto_promote,
            notes=payload.notes,
            steps=[],
        )
        with self.store.lock:
            self.store.jobs[job.job_id] = job
        return job

    def _job(self, job_id: str) -> UpdateJob:
        job = self.store.jobs.get(job_id)
        if job is None:
            raise not_found("update_job", job_id)
        return job

    @staticmethod
    def _rewrite(job: UpdateJob, **changes: Any) -> UpdateJob:
        document = job.model_dump(mode="json")
        document.update(changes)
        return UpdateJob.model_validate(document)

    def _step(
        self,
        steps: list[JobStepLog],
        step: JobStep,
        status: StepStatus,
        message: str = "",
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        detail: dict[str, Any] | None = None,
    ) -> list[JobStepLog]:
        return [
            *steps,
            JobStepLog(
                step=step,
                status=status,
                message=message,
                started_at=started_at,
                finished_at=finished_at,
                detail=detail or {},
            ),
        ]

    def train_candidate(self, job_id: str) -> UpdateJob:
        job = self._job(job_id)
        if job.status is not JobStatus.QUEUED:
            raise InvalidStateTransitionError(
                f"update job {job_id} is {job.status.value}, not QUEUED"
            )
        started = utcnow()
        job = self._rewrite(
            job,
            status=JobStatus.RUNNING,
            started_at=started,
            progress=5.0,
            steps=self._step(
                [], JobStep.VALIDATE_INPUT, StepStatus.RUNNING, started_at=started
            ),
        )
        self._save(job)
        steps = list(job.steps)
        try:
            base = (
                self.store.models.get(job.base_model_version_id)
                if job.base_model_version_id
                else None
            )
            responses = (
                [entry.response_id for entry in base.response_schema]
                if base
                else [r.response_id for r in self.data.list_responses(job.project_id)]
            )
            if not responses:
                raise InsufficientDataError("project has no responses to train")
            algorithm = base.algorithm if base else AlgorithmName.OLS
            preprocessing = (
                PreprocessingRequestInput(
                    encoder=base.preprocessing_config.encoder,
                    missing_policy=base.preprocessing_config.missing_policy,
                    standardize=base.preprocessing_config.standardize,
                    polynomial_degree=base.preprocessing_config.polynomial_degree,
                    include_interactions=base.preprocessing_config.include_interactions,
                    random_seed=base.preprocessing_config.random_seed,
                )
                if base
                else PreprocessingRequestInput()
            )
            steps.append(
                JobStepLog(
                    step=JobStep.VALIDATE_INPUT,
                    status=StepStatus.SUCCEEDED,
                    started_at=started,
                    finished_at=utcnow(),
                    message="input validated",
                )
            )
            job = self._rewrite(job, progress=20.0, steps=steps)
            self._save(job)

            snapshot = self.data.create_snapshot(
                job.project_id,
                SnapshotCreateRequest(
                    label=f"update job {job.job_id}",
                    include_predicted=False,
                ),
            )
            steps.append(
                JobStepLog(
                    step=JobStep.BUILD_SNAPSHOT,
                    status=StepStatus.SUCCEEDED,
                    started_at=utcnow(),
                    finished_at=utcnow(),
                    message="snapshot created",
                    detail={"snapshot_id": snapshot.snapshot_id},
                )
            )
            job = self._rewrite(
                job, progress=30.0, snapshot_id=snapshot.snapshot_id, steps=steps
            )
            self._save(job)

            fit_request = FitModelRequest(
                algorithm=algorithm,
                response_ids=responses,
                snapshot_id=snapshot.snapshot_id,
                parent_model_version_id=job.base_model_version_id,
                preprocessing=preprocessing,
            )
            candidate = self.regression.fit_model(job.project_id, fit_request)
            steps.append(
                JobStepLog(
                    step=JobStep.TRAIN_CANDIDATE,
                    status=StepStatus.SUCCEEDED,
                    started_at=utcnow(),
                    finished_at=utcnow(),
                    message=f"candidate {candidate.model_version_id} trained",
                    detail={"candidate_model_id": candidate.model_version_id},
                )
            )
            job = self._rewrite(
                job,
                progress=60.0,
                candidate_model_id=candidate.model_version_id,
                steps=steps,
            )
            self._save(job)

            if candidate.evaluation_metrics is None:
                raise InsufficientDataError("candidate has no evaluation metrics")
            steps.append(
                JobStepLog(
                    step=JobStep.EVALUATE_CANDIDATE,
                    status=StepStatus.SUCCEEDED,
                    started_at=utcnow(),
                    finished_at=utcnow(),
                    message="candidate evaluated",
                    detail={
                        "rmse_macro": candidate.evaluation_metrics.rmse_macro,
                        "r2_macro": candidate.evaluation_metrics.r2_macro,
                    },
                )
            )

            active_id = self.store.active_models.get(job.project_id)
            active = self.store.models.get(active_id) if active_id else None
            comparison_detail: dict[str, Any] = {}
            candidate_wins = True
            if active is not None:
                comparison = self.compare_models(
                    ModelComparisonRequest(
                        model_ids=[active.model_version_id, candidate.model_version_id],
                        metric=MetricName.RMSE,
                        snapshot_id=snapshot.snapshot_id,
                    )
                )
                candidate_wins = comparison.winner_model_id == candidate.model_version_id
                comparison_detail = {
                    "winner_model_id": comparison.winner_model_id,
                    "metric": comparison.metric.value,
                    "candidate_value": next(
                        row.metric_value
                        for row in comparison.rows
                        if row.model_version_id == candidate.model_version_id
                    ),
                }
            steps.append(
                JobStepLog(
                    step=JobStep.COMPARE_MODELS,
                    status=StepStatus.SUCCEEDED,
                    started_at=utcnow(),
                    finished_at=utcnow(),
                    message="candidate compared with the active model"
                    if active
                    else "no active model to compare against",
                    detail=comparison_detail,
                )
            )
            job = self._rewrite(job, progress=80.0, steps=steps)
            self._save(job)

            if job.auto_promote and candidate_wins:
                validated = self.validate_candidate(candidate.model_version_id)
                steps.append(
                    JobStepLog(
                        step=JobStep.VALIDATE_CANDIDATE,
                        status=StepStatus.SUCCEEDED,
                        started_at=utcnow(),
                        finished_at=utcnow(),
                        message="candidate validated",
                    )
                )
                promoted = self.promote_model(
                    validated.model_version_id,
                    PromoteModelRequest(
                        reason=f"auto-promote by update job {job.job_id}",
                        expected_active_model_version_id=active_id,
                        force=False,
                    ),
                )
                steps.append(
                    JobStepLog(
                        step=JobStep.PROMOTE,
                        status=StepStatus.SUCCEEDED,
                        started_at=utcnow(),
                        finished_at=utcnow(),
                        message=f"{promoted.version_label} promoted to ACTIVE",
                        detail={"model_version_id": promoted.model_version_id},
                    )
                )
            finished = utcnow()
            steps.append(
                JobStepLog(
                    step=JobStep.FINALIZE,
                    status=StepStatus.SUCCEEDED,
                    started_at=finished,
                    finished_at=finished,
                    message="job completed",
                )
            )
            job = self._rewrite(
                job,
                status=JobStatus.SUCCEEDED,
                finished_at=finished,
                progress=100.0,
                steps=steps,
            )
            self._save(job)
            return job
        except Exception as exc:  # noqa: BLE001 - job must end FAILED with the reason
            finished = utcnow()
            failed_steps = list(job.steps)
            failed_steps.append(
                JobStepLog(
                    step=JobStep.FINALIZE,
                    status=StepStatus.FAILED,
                    started_at=finished,
                    finished_at=finished,
                    message=str(exc),
                )
            )
            failed = self._rewrite(
                job,
                status=JobStatus.FAILED,
                finished_at=finished,
                steps=failed_steps,
                error=JobError(code=type(exc).__name__, message=str(exc)),
            )
            self._save(failed)
            return failed

    def _save(self, job: UpdateJob) -> None:
        with self.store.lock:
            self.store.jobs[job.job_id] = job

    def get_job_status(self, job_id: str) -> UpdateJob:
        return self._job(job_id)

    def get_update_history(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> UpdateJobList:
        self.data.get_project(project_id)
        jobs = sorted(
            (j for j in self.store.jobs.values() if j.project_id == project_id),
            key=lambda j: (j.requested_at, j.job_id),
            reverse=True,
        )
        total = len(jobs)
        return UpdateJobList(
            items=jobs[offset : offset + limit], total=total, limit=limit, offset=offset
        )

    # ------------------------------------------------------------------
    # comparison / analysis
    # ------------------------------------------------------------------
    def compare_models(self, payload: ModelComparisonRequest) -> ModelComparisonResult:
        models = []
        project_ids = set()
        for model_id in payload.model_ids:
            model = self.store.models.get(model_id)
            if model is None:
                raise not_found("model_version", model_id)
            if model.evaluation_metrics is None:
                raise ValidationError(f"model {model_id} has no evaluation metrics")
            models.append(model)
            project_ids.add(model.project_id)
        if len(project_ids) != 1:
            raise ValidationError("models from different projects cannot be compared")

        def metric_value(model: ModelVersion) -> float:
            metrics = model.evaluation_metrics
            assert metrics is not None
            if payload.metric is MetricName.R2:
                if metrics.r2_macro is None:
                    raise ValidationError(f"model {model.model_version_id} has no r2 score")
                return float(metrics.r2_macro)
            if payload.metric is MetricName.RMSE:
                if metrics.rmse_macro is None:
                    raise ValidationError(f"model {model.model_version_id} has no rmse score")
                return float(metrics.rmse_macro)
            values = [
                getattr(m, payload.metric.value)
                for m in metrics.response_metrics.values()
                if getattr(m, payload.metric.value) is not None
            ]
            if not values:
                raise ValidationError(
                    f"model {model.model_version_id} has no {payload.metric.value} score"
                )
            return float(np.mean(values))

        higher_is_better = payload.metric is MetricName.R2
        ordered = sorted(models, key=metric_value, reverse=higher_is_better)
        best = metric_value(ordered[0])
        rows = [
            ModelComparisonRow(
                model_version_id=model.model_version_id,
                version_label=model.version_label,
                status=model.status.value,
                metric_value=metric_value(model),
                rank=rank,
                delta_to_best=abs(metric_value(model) - best),
            )
            for rank, model in enumerate(ordered, start=1)
        ]
        return ModelComparisonResult(
            metric=payload.metric,
            snapshot_id=payload.snapshot_id,
            winner_model_id=ordered[0].model_version_id,
            rows=rows,
            compared_at=utcnow(),
            note="lower is better for rmse/mae/mape; higher is better for r2",
        )

    def analyze_weight_delta(self, payload: WeightDeltaRequest) -> WeightDeltaReport:
        candidate = self._model(payload.candidate_model_id)
        base = self._model(payload.base_model_version_id)
        if candidate.project_id != base.project_id:
            raise ValidationError("models from different projects cannot be compared")
        if candidate.coefficients is None or base.coefficients is None:
            raise ArtifactUnavailableError("both models must carry coefficients")
        base_terms = {
            (t.response_id, t.term): t.coefficient for t in base.coefficients.terms
        }
        candidate_terms = {
            (t.response_id, t.term): t.coefficient for t in candidate.coefficients.terms
        }
        entries: list[WeightDeltaEntry] = []
        for key in sorted(set(base_terms) | set(candidate_terms)):
            response_id, term = key
            if payload.response_id and response_id != payload.response_id:
                continue
            before = base_terms.get(key, 0.0)
            after = candidate_terms.get(key, 0.0)
            delta = after - before
            relative = (delta / abs(before)) if abs(before) > 1e-12 else None
            entries.append(
                WeightDeltaEntry(
                    term=term,
                    response_id=response_id,
                    base_coefficient=before,
                    candidate_coefficient=after,
                    delta=delta,
                    relative_delta=relative,
                )
            )
        entries.sort(key=lambda entry: abs(entry.delta), reverse=True)
        entries = entries[: payload.top_n]
        l1 = float(sum(abs(e.delta) for e in entries))
        l2 = float(np.sqrt(sum(e.delta**2 for e in entries)))
        max_abs = float(max((abs(e.delta) for e in entries), default=0.0))
        return WeightDeltaReport(
            candidate_model_id=candidate.model_version_id,
            base_model_version_id=base.model_version_id,
            entries=entries,
            l1_delta=l1,
            l2_delta=l2,
            max_abs_delta=max_abs,
            generated_at=utcnow(),
            summary=(
                f"{len(entries)} changed term(s); largest move "
                f"{entries[0].term!r} ({entries[0].delta:+.6g})"
                if entries
                else "no coefficient differences"
            ),
        )

    def analyze_combination_impact(
        self, payload: CombinationImpactRequest
    ) -> CombinationImpactReport:
        model = self._model(payload.model_version_id)
        response = next(
            (e for e in model.response_schema if e.response_id == payload.response_id), None
        )
        if response is None:
            raise ValidationError("the model does not predict this response")
        center: dict[str, Any] = {}
        variants: dict[str, list[tuple[str | None, float | None, Any]]] = {}
        for entry in model.feature_schema:
            if payload.factor_id and entry.factor_id != payload.factor_id:
                continue
            if entry.factor_type is FactorType.CATEGORICAL:
                if not entry.levels:
                    continue
                center_value = entry.levels[0].level_id
                if payload.strategy is ImpactStrategy.MAIN_EFFECT:
                    options = [
                        (level.level_id, None, level.level_id) for level in entry.levels[1:]
                    ]
                else:
                    options = [
                        (level.level_id, None, level.level_id) for level in entry.levels[1:]
                    ]
                variants[entry.name] = options
            else:
                assert entry.range is not None
                center_value = (entry.range.min + entry.range.max) / 2.0
                if payload.strategy is ImpactStrategy.RANGE_SWEEP:
                    options = [
                        (None, entry.range.min, entry.range.min),
                        (None, entry.range.max, entry.range.max),
                    ]
                else:
                    options = [
                        (None, entry.range.min, entry.range.min),
                        (None, entry.range.max, entry.range.max),
                    ]
                variants[entry.name] = options
            center[entry.factor_id] = center_value

        base_values, _, _ = self.regression._predict_values(  # noqa: SLF001 - same package mock
            model, center, [payload.response_id]
        )
        baseline = base_values[payload.response_id]

        entries: list[CombinationImpactEntry] = []
        for entry in model.feature_schema:
            if entry.name not in variants:
                continue
            for level_id, value, raw_value in variants[entry.name]:
                probe = dict(center)
                probe[entry.factor_id] = raw_value
                predicted, _, _ = self.regression._predict_values(  # noqa: SLF001
                    model, probe, [payload.response_id]
                )
                effect = predicted[payload.response_id] - baseline
                entries.append(
                    CombinationImpactEntry(
                        factor_id=entry.factor_id,
                        factor_name=entry.name,
                        level_id=level_id,
                        value=value,
                        predicted_mean=predicted[payload.response_id],
                        effect=effect,
                        rank=1,
                    )
                )
        entries.sort(key=lambda item: abs(item.effect), reverse=True)
        entries = entries[: payload.top_n]
        entries = [
            item.model_copy(update={"rank": index})
            for index, item in enumerate(entries, start=1)
        ]
        return CombinationImpactReport(
            model_version_id=model.model_version_id,
            response_id=payload.response_id,
            entries=entries,
            generated_at=utcnow(),
            note=f"effect measured against the centre point (baseline {baseline:.6g})",
        )

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def _model(self, model_version_id: str) -> ModelVersion:
        model = self.store.models.get(model_version_id)
        if model is None:
            raise not_found("model_version", model_version_id)
        return model

    def validate_candidate(self, model_version_id: str) -> ModelVersion:
        model = self._model(model_version_id)
        if model.status is ModelLifecycleStatus.VALIDATED:
            return model
        assert_transition(model.status, ModelLifecycleStatus.VALIDATED)
        if model.evaluation_metrics is None:
            raise ValidationError("a candidate without evaluation metrics cannot be validated")
        updated = model.model_copy(
            update={"status": ModelLifecycleStatus.VALIDATED, "updated_at": utcnow()}
        )
        with self.store.lock:
            self.store.models[model_version_id] = updated
        return updated

    def promote_model(self, model_version_id: str, payload: PromoteModelRequest) -> ModelVersion:
        model = self._model(model_version_id)
        current_active_id = self.store.active_models.get(model.project_id)
        if (
            payload.expected_active_model_version_id is not None
            and payload.expected_active_model_version_id != current_active_id
        ):
            raise ConflictError(
                "the active model changed since this promotion was prepared",
                details=[
                    detail("expected_active_model_version_id", f"active is {current_active_id}")
                ],
            )
        if model.status is ModelLifecycleStatus.CANDIDATE and not payload.force:
            raise InvalidStateTransitionError(
                "a CANDIDATE must be VALIDATED before promotion (or pass force=true)"
            )
        if model.status is not ModelLifecycleStatus.VALIDATED and not payload.force:
            assert_transition(model.status, ModelLifecycleStatus.ACTIVE)
        if model.status is ModelLifecycleStatus.ACTIVE:
            return model

        now = utcnow()
        with self.store.lock:
            if current_active_id and current_active_id != model_version_id:
                current = self.store.models.get(current_active_id)
                if current is not None and current.status is ModelLifecycleStatus.ACTIVE:
                    archived = current.model_copy(
                        update={
                            "status": ModelLifecycleStatus.ARCHIVED,
                            "updated_at": now,
                        }
                    )
                    self.store.models[archived.model_version_id] = archived
            decision = PromotionDecision(
                decision=PromotionDecisionType.PROMOTED,
                reason=payload.reason,
                decided_at=now,
                compared_to_model_id=current_active_id,
            )
            promoted = model.model_copy(
                update={
                    "status": ModelLifecycleStatus.ACTIVE,
                    "promotion_decision": decision,
                    "updated_at": now,
                }
            )
            self.store.models[model_version_id] = promoted
            self.store.active_models[model.project_id] = model_version_id
        return promoted

    def reject_model(self, model_version_id: str, payload: RejectModelRequest) -> ModelVersion:
        model = self._model(model_version_id)
        assert_transition(model.status, ModelLifecycleStatus.REJECTED)
        now = utcnow()
        decision = PromotionDecision(
            decision=PromotionDecisionType.REJECTED,
            reason=payload.reason,
            decided_at=now,
        )
        rejected = model.model_copy(
            update={
                "status": ModelLifecycleStatus.REJECTED,
                "promotion_decision": decision,
                "updated_at": now,
            }
        )
        with self.store.lock:
            self.store.models[model_version_id] = rejected
        return rejected

    def rollback_model(self, project_id: str, payload: RollbackModelRequest) -> RollbackResult:
        self.data.get_project(project_id)
        target = self._model(payload.target_model_version_id)
        if target.project_id != project_id:
            raise ValidationError("target model belongs to another project")
        if target.status is ModelLifecycleStatus.ACTIVE:
            raise ConflictError("target model is already ACTIVE")
        if target.status is not ModelLifecycleStatus.ARCHIVED:
            raise InvalidStateTransitionError(
                f"only an ARCHIVED model can be rolled back to; target is {target.status.value}"
            )
        now = utcnow()
        previous_active_id = self.store.active_models.get(project_id)
        archived_ids: list[str] = []
        with self.store.lock:
            if previous_active_id and previous_active_id != target.model_version_id:
                previous = self.store.models.get(previous_active_id)
                if previous is not None and previous.status is ModelLifecycleStatus.ACTIVE:
                    archived = previous.model_copy(
                        update={
                            "status": ModelLifecycleStatus.ARCHIVED,
                            "updated_at": now,
                        }
                    )
                    self.store.models[archived.model_version_id] = archived
                    archived_ids.append(archived.model_version_id)
            decision = PromotionDecision(
                decision=PromotionDecisionType.PROMOTED,
                reason=payload.reason,
                decided_at=now,
                compared_to_model_id=previous_active_id,
            )
            restored = target.model_copy(
                update={
                    "status": ModelLifecycleStatus.ACTIVE,
                    "promotion_decision": decision,
                    "updated_at": now,
                }
            )
            self.store.models[target.model_version_id] = restored
            self.store.active_models[project_id] = target.model_version_id
        return RollbackResult(
            project_id=project_id,
            previous_active_model_version_id=previous_active_id,
            active_model_version_id=target.model_version_id,
            archived_model_ids=archived_ids,
            rolled_back_at=now,
        )

    def get_active_model(self, project_id: str) -> ModelVersion | None:
        active_id = self.store.active_models.get(project_id)
        if not active_id:
            return None
        return self.store.models.get(active_id)
