"""WO-0003 update orchestrator — the eleven-step adaptive update workflow.

The sequence is the one fixed by the work order (§2) and traced stage by stage:

1. new actual measurement registration check (data fingerprint + delta),
2. dataset snapshot creation (immutable, hashed),
3. active production model lookup,
4. candidate model training (delegated to WO-0002),
5. old vs candidate comparison (same validation basis) and weight evolution,
6. quality and constraint evidence (stability, data sufficiency, response bounds),
7. full valid-combination re-prediction,
8. change impact analysis (previous vs updated prediction, deltas, residuals),
9. promotion decision through the A05 gate (approve / reject / hold),
10. atomic production-model and prediction-set activation,
11. change-history preservation.

The contract's ``JobStep`` enum is the fixed coarse-grained log; every step carries
the concrete result in ``JobStepLog.detail`` and the ordered eleven-stage trace is
kept alongside it (``get_job_trace``). A failing stage fails the job, and because the
only state mutation happens in stage 10, a failed job never leaves a half-updated
production model.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from backend.core.contracts.dto import (
    PromoteModelRequest,
    SnapshotCreateRequest,
)
from backend.core.contracts.entities import (
    DatasetSnapshot,
    EvaluationMetrics,
    JobError,
    JobStepLog,
    ModelVersion,
    PromotionDecision,
    UpdateJob,
)
from backend.core.contracts.enums import (
    JobStatus,
    JobStep,
    ModelLifecycleStatus,
    PromotionDecisionType,
    StepStatus,
    UpdateStrategy,
)
from backend.core.contracts.errors import AMREError, InsufficientDataError

from .analysis import HIGHER_IS_BETTER, analyze_weight_evolution, evaluate_on_snapshot, metric_value
from .records import (
    DatasetDelta,
    DatasetFingerprint,
    JobMetrics,
    PredictionSnapshot,
    PromotionGateReport,
    UpdateImpactReport,
    WeightEvolutionReport,
    WorkflowTrace,
)

from .strategies import STREAMING_STRATEGIES

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .engine import AdaptiveLearningEngine


def _iso(value: datetime) -> str:
    return value.isoformat()


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


@dataclass
class _Run:
    """Everything one job learns while it runs."""

    job: UpdateJob
    trace: WorkflowTrace
    started_monotonic: float = field(default_factory=time.monotonic)
    fingerprint: DatasetFingerprint | None = None
    delta: DatasetDelta | None = None
    base: ModelVersion | None = None
    snapshot: DatasetSnapshot | None = None
    reference: ModelVersion | None = None
    candidate: ModelVersion | None = None
    strategy_evidence: dict[str, Any] | None = None
    responses: list[str] = field(default_factory=list)
    quality: dict[str, Any] = field(default_factory=dict)
    prediction: PredictionSnapshot | None = None
    impact: UpdateImpactReport | None = None
    gate: PromotionGateReport | None = None
    activation: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, float] = field(default_factory=dict)
    decision: str = "pending"


class UpdateOrchestrator:
    """Runs one update job end to end and returns its final ``UpdateJob``."""

    def __init__(self, engine: "AdaptiveLearningEngine") -> None:
        self.engine = engine

    # -- plumbing --------------------------------------------------------
    def _persist(self, run: _Run, *, progress: float | None = None, **changes: Any) -> None:
        document = run.job.model_dump(mode="json")
        if progress is not None:
            document["progress"] = progress
        document.update(changes)
        run.job = UpdateJob.model_validate(document)
        self.engine.state.jobs[run.job.job_id] = run.job
        self.engine.state.traces[run.job.job_id] = run.trace
        self.engine._save()

    def _add_step(
        self,
        run: _Run,
        step: JobStep,
        status: StepStatus,
        message: str,
        detail: dict[str, Any] | None = None,
        *,
        started: datetime | None = None,
        finished: datetime | None = None,
    ) -> None:
        now = self.engine._now()
        run.job = self.engine._rewrite_job(
            run.job,
            steps=[
                *run.job.steps,
                JobStepLog(
                    step=step,
                    status=status,
                    started_at=started or now,
                    finished_at=finished or now,
                    message=message,
                    detail=detail or {},
                ),
            ],
        )

    def _begin(self, run: _Run, stage: str, message: str = "") -> datetime:
        now = self.engine._now()
        run.trace.start(stage, _iso(now), message)
        self.engine.state.traces[run.job.job_id] = run.trace
        return now

    def _end(
        self,
        run: _Run,
        stage: str,
        message: str,
        detail: dict[str, Any] | None = None,
        *,
        status: str = "SUCCEEDED",
    ) -> None:
        run.trace.finish(stage, status, _iso(self.engine._now()), message, detail)
        self.engine.state.traces[run.job.job_id] = run.trace

    # -- entry point -----------------------------------------------------
    def run(self, job: UpdateJob) -> UpdateJob:
        trace = self.engine.state.traces.setdefault(job.job_id, WorkflowTrace.create())
        run = _Run(job=job, trace=trace)
        try:
            self._register_actual_measurement(run)
            self._build_snapshot(run)
            self._lookup_active_model(run)
            self._train_candidate(run)
            self._compare(run)
            self._verify_quality(run)
            self._repredict(run)
            self._analyze_impact(run)
            self._decide(run)
            return self._finalize(run)
        except AMREError as exc:
            return self._fail(run, exc)
        except Exception as exc:  # noqa: BLE001 - a job must end with a reason
            return self._fail(run, exc, code="INTERNAL_ERROR")

    # -- stage 1 ---------------------------------------------------------
    def _register_actual_measurement(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "register_actual_measurement")
        project_id = run.job.project_id
        engine.data.get_project(project_id)

        fingerprint = engine._dataset_fingerprint(project_id)
        previous = engine.state.previous_fingerprint(project_id, run.job.job_id)
        delta = fingerprint.delta(previous)
        engine.state.record_fingerprint(
            project_id, run.job.job_id, fingerprint, engine.settings.max_fingerprints_per_project
        )
        run.fingerprint = fingerprint
        run.delta = delta

        base = engine._base_model(project_id, run.job.base_model_version_id)
        run.base = base
        if base is not None:
            responses = [entry.response_id for entry in base.response_schema]
        else:
            responses = [item.response_id for item in engine.data.list_responses(project_id)]
        run.responses = responses
        if not responses:
            raise InsufficientDataError("project has no responses to train")

        complete_rows, included, per_response = engine._data_summary(
            project_id, responses, fingerprint=fingerprint.content_hash
        )
        if included == 0:
            raise InsufficientDataError("project has no included combination to predict")
        if complete_rows == 0:
            raise InsufficientDataError(
                "no combination has ACTUAL values for every response yet; nothing to learn from"
            )

        detail = {
            "trigger_type": run.job.trigger_type.value,
            "strategy": run.job.strategy.value,
            "base_model_version_id": base.model_version_id if base else None,
            "base_version_label": base.version_label if base else None,
            "responses": responses,
            "complete_rows": min(complete_rows, 1_000_000),
            "included_combinations": included,
            "actual_per_response": per_response,
            "dataset": {
                "fingerprint": fingerprint.content_hash,
                "combinations": fingerprint.combination_count,
                "included_combinations": fingerprint.included_combination_count,
                "actual_measurements": fingerprint.actual_measurement_count,
                "measured_combinations": fingerprint.measured_combination_count,
                "delta": delta.to_dict(),
            },
        }
        self._add_step(
            run,
            JobStep.VALIDATE_INPUT,
            StepStatus.SUCCEEDED,
            "input and dataset validated",
            detail,
            started=started,
        )
        self._end(
            run,
            "register_actual_measurement",
            f"dataset inspected: {delta.update_reason()}",
            {
                "fingerprint": fingerprint.content_hash,
                "update_reason": delta.update_reason(),
                "delta": delta.to_dict(),
            },
        )
        self._persist(
            run,
            progress=10.0,
            base_model_version_id=base.model_version_id if base else None,
        )

    # -- stage 2 ---------------------------------------------------------
    def _build_snapshot(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "dataset_snapshot")
        snapshot = engine.data.create_snapshot(
            run.job.project_id,
            SnapshotCreateRequest(
                label=f"update job {run.job.job_id}", include_predicted=False
            ),
        )
        if snapshot.project_id != run.job.project_id:  # pragma: no cover - contract guarantees
            raise InsufficientDataError("dataset snapshot belongs to another project")
        run.snapshot = snapshot
        engine.state.append_event(
            project_id=run.job.project_id,
            event_type="SNAPSHOT_CREATED",
            message="dataset snapshot created for the update job",
            job_id=run.job.job_id,
            detail={
                "snapshot_id": snapshot.snapshot_id,
                "content_hash": snapshot.content_hash,
                "counts": snapshot.counts.model_dump(mode="json"),
            },
        )
        detail = {
            "snapshot_id": snapshot.snapshot_id,
            "content_hash": snapshot.content_hash,
            "counts": snapshot.counts.model_dump(mode="json"),
            "label": snapshot.label,
        }
        self._add_step(
            run,
            JobStep.BUILD_SNAPSHOT,
            StepStatus.SUCCEEDED,
            "immutable dataset snapshot created",
            detail,
            started=started,
        )
        self._end(
            run, "dataset_snapshot", f"snapshot {snapshot.snapshot_id} created", detail
        )
        self._persist(run, progress=20.0, snapshot_id=snapshot.snapshot_id)

    # -- stage 3 ---------------------------------------------------------
    def _lookup_active_model(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "active_model_lookup")
        active = engine._resolve_active(run.job.project_id)
        base = run.base
        if base is not None and active is not None and base.model_version_id == active.model_version_id:
            mode = "active production model"
        elif base is not None:
            mode = "explicit base model (not the active production model)"
        else:
            mode = "no active model: first model policy applies"
        detail = {
            "active_model_version_id": active.model_version_id if active else None,
            "base_model_version_id": base.model_version_id if base else None,
            "base_version_label": base.version_label if base else None,
            "base_status": base.status.value if base else None,
            "resolution": mode,
            "initial_model": base is None,
        }
        self._end(run, "active_model_lookup", mode, detail, status="SUCCEEDED")
        del started

    # -- stage 4 ---------------------------------------------------------
    def _train_candidate(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "train_candidate")
        started_monotonic = time.monotonic()
        assert run.snapshot is not None
        reference = engine._fit_candidate(
            run.job.project_id, run.snapshot.snapshot_id, run.base
        )
        run.reference = reference
        strategy_evidence: dict[str, Any] | None = None
        candidate = reference
        if run.job.strategy in STREAMING_STRATEGIES:
            candidate, strategy_evidence = engine._strategy_candidate(
                run.job,
                reference=reference,
                base=run.base,
                snapshot_id=run.snapshot.snapshot_id,
            )
        run.timings["training"] = time.monotonic() - started_monotonic
        run.candidate = engine._view(candidate)
        run.strategy_evidence = strategy_evidence
        record = engine._register_record(
            candidate,
            job=run.job,
            status=ModelLifecycleStatus.CANDIDATE.value,
            update_reason=(run.delta.update_reason() if run.delta else ""),
        )
        record.dataset_snapshot_id = run.snapshot.snapshot_id
        if candidate.model_version_id != reference.model_version_id:
            # The full-retrain reference stays in the registry as the fallback this
            # strategy candidate was compared against; record it so it is not orphaned.
            reference_record = engine._register_record(
                reference,
                job=run.job,
                status=ModelLifecycleStatus.CANDIDATE.value,
                update_reason=(
                    f"full-retrain reference for strategy {run.job.strategy.value}"
                ),
            )
            reference_record.dataset_snapshot_id = run.snapshot.snapshot_id

        detail = {
            "candidate_model_id": candidate.model_version_id,
            "version_label": candidate.version_label,
            "algorithm": candidate.algorithm.value,
            "parent_model_version_id": candidate.parent_model_version_id,
            "snapshot_id": run.snapshot.snapshot_id,
            "update_strategy": run.job.strategy.value,
            "update_reason": record.update_reason,
            "preprocessing": candidate.preprocessing_config.model_dump(mode="json"),
            "training_seconds": round(run.timings["training"], 6),
            "strategy": strategy_evidence,
        }
        if run.job.strategy in STREAMING_STRATEGIES:
            fallback = bool(strategy_evidence and strategy_evidence.get("fallback"))
            message = (
                f"candidate {candidate.version_label} produced by strategy "
                f"{run.job.strategy.value}"
                + (" (full-retrain fallback)" if fallback else "")
            )
        else:
            message = f"candidate {candidate.version_label} trained by WO-0002"
        self._add_step(
            run,
            JobStep.TRAIN_CANDIDATE,
            StepStatus.SUCCEEDED,
            message,
            detail,
            started=started,
        )
        self._end(run, "train_candidate", message, detail)
        self._persist(run, progress=55.0, candidate_model_id=candidate.model_version_id)

    # -- stage 5 ---------------------------------------------------------
    def _compare(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "compare_models")
        assert run.candidate is not None and run.snapshot is not None
        candidate = run.candidate

        candidate_metrics = evaluate_on_snapshot(
            engine.regression, candidate.model_version_id, run.snapshot.snapshot_id
        )
        base_metrics: EvaluationMetrics | None = None
        basis_note = "no base model: initial model policy"
        if run.base is not None:
            try:
                base_metrics = evaluate_on_snapshot(
                    engine.regression, run.base.model_version_id, run.snapshot.snapshot_id
                )
                basis_note = (
                    f"both models re-evaluated on snapshot {run.snapshot.snapshot_id} "
                    "(same validation basis and split parameters)"
                )
            except AMREError:
                base_metrics = run.base.evaluation_metrics
                basis_note = "base re-evaluation failed; stored base metrics were used"

        candidate_value = self._metric(candidate_metrics)
        base_value = self._metric(base_metrics) if base_metrics is not None else None
        record = engine.state.models.get(candidate.model_version_id)
        if record is not None:
            record.evaluation = {
                "metric": engine.policy.metric.value,
                "value": candidate_value,
                "base_value": base_value,
                "delta": (
                    (candidate_value - base_value)
                    if candidate_value is not None and base_value is not None
                    else None
                ),
                "basis": basis_note,
            }

        weight: WeightEvolutionReport | None = None
        weight_detail: dict[str, Any] | None = None
        if run.base is not None:
            weight = analyze_weight_evolution(
                candidate,
                run.base,
                history=engine._coefficient_history(run.job.project_id),
            )
            if record is not None:
                record.coefficient_delta = {
                    "comparable": weight.comparable,
                    "incomparability_reasons": list(weight.incomparability_reasons),
                    "l1_delta": weight.l1_delta,
                    "l2_delta": weight.l2_delta,
                    "max_abs_delta": weight.max_abs_delta,
                    "max_abs_term": weight.max_abs_term,
                    "intercept": weight.intercept,
                    "terms_reported": len(weight.terms),
                }
            weight_detail = {
                "comparable": weight.comparable,
                "incomparability_reasons": list(weight.incomparability_reasons),
                "l1_delta": weight.l1_delta,
                "l2_delta": weight.l2_delta,
                "max_abs_delta": weight.max_abs_delta,
                "max_abs_term": weight.max_abs_term,
                "intercept": weight.intercept,
                "factor_impact": weight.factor_impact,
                "summary": weight.summary,
            }

        winner = self._winner(
            candidate_value, base_value, run.base, candidate.model_version_id
        )
        comparison_detail = {
            "metric": engine.policy.metric.value,
            "candidate_value": candidate_value,
            "base_value": base_value,
            "winner_model_id": winner,
            "basis": basis_note,
            "snapshot_id": run.snapshot.snapshot_id,
        }
        if run.job.strategy is UpdateStrategy.CHALLENGER:
            # ``challenger`` is the full-retrain computation plus an explicit
            # challenger-vs-champion verdict on the shared validation basis, so the
            # decision is recorded even when the gate later holds the candidate.
            comparison_detail["challenger"] = {
                "strategy": UpdateStrategy.CHALLENGER.value,
                "champion_model_version_id": (
                    run.base.model_version_id if run.base else None
                ),
                "challenger_model_version_id": candidate.model_version_id,
                "metric": engine.policy.metric.value,
                "champion_value": base_value,
                "challenger_value": candidate_value,
                "delta": (
                    (candidate_value - base_value)
                    if candidate_value is not None and base_value is not None
                    else None
                ),
                "beats_champion": (
                    run.base is None or winner == candidate.model_version_id
                ),
                "basis": basis_note,
            }
        self._add_step(
            run,
            JobStep.EVALUATE_CANDIDATE,
            StepStatus.SUCCEEDED,
            "candidate evaluated on the shared validation basis",
            {
                "metric": engine.policy.metric.value,
                "candidate_value": candidate_value,
                "base_value": base_value,
                "basis": basis_note,
                "per_response": {
                    response_id: {
                        "rmse": metric.rmse,
                        "mae": metric.mae,
                        "r2": metric.r2,
                        "n_train": metric.n_train,
                        "n_test": metric.n_test,
                    }
                    for response_id, metric in candidate_metrics.response_metrics.items()
                },
            },
            started=started,
        )
        self._add_step(
            run,
            JobStep.COMPARE_MODELS,
            StepStatus.SUCCEEDED,
            "candidate compared with the base model",
            {"comparison": comparison_detail, "weight_evolution": weight_detail},
        )
        self._end(
            run,
            "compare_models",
            weight.summary if weight is not None else "initial model: no coefficient delta",
            {"comparison": comparison_detail, "weight_evolution": weight_detail},
        )
        self._persist(run, progress=70.0)

    def _metric(self, metrics: EvaluationMetrics | None) -> float | None:
        if metrics is None:
            return None
        try:
            return metric_value(metrics, self.engine.policy.metric)
        except AMREError:
            return None

    def _winner(
        self,
        candidate_value: float | None,
        base_value: float | None,
        base: ModelVersion | None,
        candidate_id: str,
    ) -> str | None:
        """Which model wins on the comparison basis (candidate must be *strictly* better)."""

        if base is None:
            return candidate_id
        if candidate_value is None or base_value is None:
            return None
        higher_is_better = self.engine.policy.metric in HIGHER_IS_BETTER
        if higher_is_better and candidate_value > base_value:
            return candidate_id
        if not higher_is_better and candidate_value < base_value:
            return candidate_id
        return base.model_version_id

    # -- stage 6 ---------------------------------------------------------
    def _verify_quality(self, run: _Run) -> None:
        engine = self.engine
        self._begin(run, "quality_and_constraint_verification")
        assert run.candidate is not None and run.fingerprint is not None
        candidate = run.candidate
        coefficients = [
            float(term.coefficient) for term in (candidate.coefficients.terms if candidate.coefficients else [])
        ]
        intercepts = [float(value) for value in (candidate.coefficients.intercept if candidate.coefficients else {}).values()]
        values = coefficients + intercepts
        complete_rows, included, per_response = engine._data_summary(
            run.job.project_id, run.responses, fingerprint=run.fingerprint.content_hash
        )
        run.quality = {
            "strategy": run.strategy_evidence,
            "coefficient_count": len(coefficients),
            "finite_coefficients": all(abs(value) < float("inf") for value in values),
            "max_abs_coefficient": max((abs(value) for value in values), default=0.0),
            "complete_rows": complete_rows,
            "included_combinations": included,
            "actual_per_response": per_response,
            "response_constraints": {
                entry.response_id: {
                    "constraint_type": entry.constraint_type.value,
                    "min_value": entry.min_value,
                    "max_value": entry.max_value,
                    "group_id": entry.group_id,
                }
                for entry in candidate.response_schema
            },
            "evaluation": (engine.state.models[candidate.model_version_id].evaluation or {})
            if candidate.model_version_id in engine.state.models
            else {},
        }
        self._end(
            run,
            "quality_and_constraint_verification",
            "quality evidence collected; constraints are verified on the full re-prediction",
            run.quality,
        )
        self._persist(run, progress=78.0)

    # -- stage 7 ---------------------------------------------------------
    def _repredict(self, run: _Run) -> None:
        engine = self.engine
        self._begin(run, "full_combination_reprediction")
        assert run.candidate is not None
        started_monotonic = time.monotonic()
        prediction = engine._repredict(
            run.candidate, reason=f"update job {run.job.job_id}"
        )
        run.timings["reprediction"] = time.monotonic() - started_monotonic
        run.prediction = prediction
        record = engine.state.models.get(run.candidate.model_version_id)
        if record is not None:
            record.prediction_snapshot_id = prediction.prediction_snapshot_id
        detail = {
            "prediction_snapshot_id": prediction.prediction_snapshot_id,
            "batch_id": prediction.batch_id,
            "requested_combinations": len(prediction.combinations),
            "predicted_combinations": prediction.predicted_count,
            "failed_combinations": prediction.failure_count,
            "failures": [dict(failure) for failure in prediction.failures][:20],
            "constraint_violating_combinations": prediction.violation_count,
            "out_of_domain_combinations": len(prediction.out_of_domain),
            "reprediction_seconds": round(run.timings["reprediction"], 6),
        }
        self._end(
            run,
            "full_combination_reprediction",
            f"{prediction.predicted_count}/{len(prediction.combinations)} valid combinations re-predicted",
            detail,
        )
        self._persist(run, progress=86.0)

    # -- stage 8 ---------------------------------------------------------
    def _analyze_impact(self, run: _Run) -> None:
        engine = self.engine
        self._begin(run, "impact_analysis")
        assert run.candidate is not None
        if run.base is None:
            self._end(
                run,
                "impact_analysis",
                "initial model: no previous prediction set to compare against",
                {"impact": None, "reason": "initial_model"},
                status="SKIPPED",
            )
            self._persist(run, progress=90.0)
            return
        started_monotonic = time.monotonic()
        impact = engine._update_impact(run.candidate, run.base)
        run.timings["impact"] = time.monotonic() - started_monotonic
        run.impact = impact
        summary: dict[str, Any] = (
            {
                "affected_combinations": impact.affected_count,
                "compared_combinations": impact.compared_combination_count,
                "max_change": impact.max_change,
                "constraint_violations": len(impact.constraint_violations),
                "out_of_scope": len(impact.out_of_scope),
                "residual_improvement": impact.residual_improvement,
                "impact_seconds": round(run.timings.get("impact", 0.0), 6),
            }
            if impact is not None
            else {"impact": None}
        )
        self._end(
            run,
            "impact_analysis",
            (
                f"{impact.affected_count} of {impact.compared_combination_count} compared "
                "combinations changed"
                if impact is not None
                else "no impact computed"
            ),
            summary,
        )
        self._persist(run, progress=92.0)

    # -- stage 9 (+10) ---------------------------------------------------
    def _decide(self, run: _Run) -> None:
        engine = self.engine
        started = self._begin(run, "promotion_decision")
        assert run.candidate is not None and run.prediction is not None
        candidate = run.candidate
        report = engine._gate_report(
            candidate, base=run.base, forced=False, refresh=True
        )
        run.gate = report
        engine.state.gate_reports[candidate.model_version_id] = report

        metric_delta: float | None = None
        for check in report.checks:
            if check.name == "validation_performance" and isinstance(check.actual, dict):
                base_value = check.actual.get("base")
                candidate_value = check.actual.get("candidate")
                if base_value is not None and candidate_value is not None:
                    metric_delta = float(candidate_value) - float(base_value)

        validate_detail = {
            "gate": report.to_dict(),
            "quality": run.quality,
            "reprediction": {
                "prediction_snapshot_id": run.prediction.prediction_snapshot_id,
                "predicted": run.prediction.predicted_count,
                "requested": len(run.prediction.combinations),
                "failed": run.prediction.failure_count,
                "constraint_violating": run.prediction.violation_count,
                "out_of_domain": len(run.prediction.out_of_domain),
            },
            "impact": (
                {
                    "affected_combinations": run.impact.affected_count,
                    "max_change": run.impact.max_change,
                    "out_of_scope": len(run.impact.out_of_scope),
                }
                if run.impact is not None
                else None
            ),
        }
        self._add_step(
            run,
            JobStep.VALIDATE_CANDIDATE,
            StepStatus.SUCCEEDED if report.passed else StepStatus.FAILED,
            report.summary(),
            validate_detail,
            started=started,
        )
        self._end(run, "promotion_decision", report.summary(), {"gate": report.to_dict()})

        if not report.passed:
            run.decision = "held"
            decision = PromotionDecision(
                decision=PromotionDecisionType.HELD,
                reason=report.summary(),
                decided_at=engine._now(),
                compared_to_model_id=run.base.model_version_id if run.base else None,
                metric_name=engine.policy.metric.value,
                metric_delta=metric_delta,
            )
            engine._set_lifecycle(
                candidate.model_version_id,
                ModelLifecycleStatus.CANDIDATE,
                decision=decision,
                prediction_snapshot_id=run.prediction.prediction_snapshot_id,
            )
            engine.state.append_event(
                project_id=run.job.project_id,
                event_type="CANDIDATE_HELD",
                message="candidate held: the promotion gate is not satisfied",
                job_id=run.job.job_id,
                model_version_id=candidate.model_version_id,
                base_model_version_id=run.base.model_version_id if run.base else None,
                detail={
                    "failed_checks": [check.name for check in report.failed_checks],
                    "active_model_retained": True,
                },
            )
            self._add_step(
                run,
                JobStep.PROMOTE,
                StepStatus.SKIPPED,
                "held: the promotion gate is not satisfied; the active model is retained",
                {
                    "decision": "held",
                    "failed_checks": [check.name for check in report.failed_checks],
                },
            )
            self._begin(run, "atomic_activation")
            self._end(
                run,
                "atomic_activation",
                "no activation: active model and prediction set unchanged",
                {"activated": False, "reason": "gate_not_satisfied"},
                status="SKIPPED",
            )
            self._persist(run, progress=97.0)
            return

        engine._set_lifecycle(
            candidate.model_version_id,
            ModelLifecycleStatus.VALIDATED,
            prediction_snapshot_id=run.prediction.prediction_snapshot_id,
        )
        engine.state.append_event(
            project_id=run.job.project_id,
            event_type="CANDIDATE_VALIDATED",
            message="candidate passed the promotion gate and is VALIDATED",
            job_id=run.job.job_id,
            model_version_id=candidate.model_version_id,
            base_model_version_id=run.base.model_version_id if run.base else None,
            detail={"metric_delta": metric_delta},
        )

        if not run.job.auto_promote:
            run.decision = "validated"
            self._add_step(
                run,
                JobStep.PROMOTE,
                StepStatus.SKIPPED,
                "candidate validated; promotion awaits an explicit approve request",
                {"decision": "validated", "auto_promote": False},
            )
            self._begin(run, "atomic_activation")
            self._end(
                run,
                "atomic_activation",
                "no activation: auto-promote is disabled",
                {"activated": False, "reason": "awaiting_manual_approval"},
                status="SKIPPED",
            )
            self._persist(run, progress=97.0)
            return

        run.decision = "promoted"
        self._begin(run, "atomic_activation")
        promoted = engine.promote_model(
            candidate.model_version_id,
            PromoteModelRequest(
                reason=f"auto-promote by update job {run.job.job_id}",
                expected_active_model_version_id=(
                    run.base.model_version_id if run.base else None
                ),
                force=False,
            ),
        )
        active_snapshot = engine.state.active_prediction_snapshot.get(run.job.project_id)
        run.activation = {
            "activated": True,
            "model_version_id": promoted.model_version_id,
            "version_label": promoted.version_label,
            "status": promoted.status.value,
            "previous_active_model_version_id": (
                run.base.model_version_id if run.base else None
            ),
            "prediction_snapshot_id": active_snapshot,
            "metric_delta": metric_delta,
        }
        self._add_step(
            run,
            JobStep.PROMOTE,
            StepStatus.SUCCEEDED,
            f"{promoted.version_label} promoted to ACTIVE",
            run.activation,
        )
        self._end(
            run, "atomic_activation", f"{promoted.version_label} activated", run.activation
        )
        self._persist(run, progress=99.0)

    # -- stage 11 --------------------------------------------------------
    def _finalize(self, run: _Run) -> UpdateJob:
        engine = self.engine
        now = engine._now()
        self._begin(run, "change_history")
        try:
            engine.state.append_event(
                project_id=run.job.project_id,
                event_type="UPDATE_COMPLETED",
                message=f"update job finished: {run.decision}",
                job_id=run.job.job_id,
                model_version_id=run.candidate.model_version_id if run.candidate else None,
                base_model_version_id=run.base.model_version_id if run.base else None,
                detail={
                    "decision": run.decision,
                    "gate_passed": run.gate.passed if run.gate else None,
                    "snapshot_id": run.job.snapshot_id,
                    "update_strategy": run.job.strategy.value,
                    "strategy_fallback": bool(
                        run.strategy_evidence and run.strategy_evidence.get("fallback")
                    ),
                    "timings": {key: round(value, 6) for key, value in run.timings.items()},
                },
                at=_iso(now),
            )
            self._end(
                run,
                "change_history",
                "change history preserved",
                {
                    "decision": run.decision,
                    "events_recorded": True,
                    "prediction_snapshot_id": (
                        run.prediction.prediction_snapshot_id if run.prediction else None
                    ),
                },
            )
        except Exception as exc:  # noqa: BLE001 - bookkeeping must not undo a promotion
            run.trace.finish(
                "change_history", "FAILED", _iso(now), f"history write failed: {exc}"
            )

        self._add_step(
            run,
            JobStep.FINALIZE,
            StepStatus.SUCCEEDED,
            f"job completed: {run.decision}",
            {
                "decision": run.decision,
                "timings_seconds": {key: round(value, 6) for key, value in run.timings.items()},
                "total_seconds": round(time.monotonic() - run.started_monotonic, 6),
            },
        )
        total = time.monotonic() - run.started_monotonic
        run.job = engine._rewrite_job(
            run.job,
            status=JobStatus.SUCCEEDED,
            finished_at=now,
            progress=100.0,
            steps=run.job.steps,
        )
        engine.state.jobs[run.job.job_id] = run.job
        engine.state.traces[run.job.job_id] = run.trace
        engine.state.metrics[run.job.job_id] = JobMetrics(
            job_id=run.job.job_id,
            project_id=run.job.project_id,
            strategy=run.job.strategy.value,
            trigger_type=run.job.trigger_type.value,
            status=run.job.status.value,
            total_seconds=total,
            training_seconds=run.timings.get("training", 0.0),
            reprediction_seconds=run.timings.get("reprediction", 0.0),
            impact_seconds=run.timings.get("impact", 0.0),
            candidate_model_id=run.candidate.model_version_id if run.candidate else None,
            base_model_version_id=run.base.model_version_id if run.base else None,
            metric_value=self._metric(
                run.candidate.evaluation_metrics if run.candidate else None
            ),
            base_metric_value=self._metric(run.base.evaluation_metrics if run.base else None),
            decision=run.decision,
            combination_count=(
                len(run.prediction.combinations) if run.prediction else 0
            ),
            prediction_count=run.prediction.predicted_count if run.prediction else 0,
        )
        engine._save()
        return run.job

    # -- failure ---------------------------------------------------------
    def _fail(self, run: _Run, exc: Exception, *, code: str | None = None) -> UpdateJob:
        engine = self.engine
        now = engine._now()
        message = str(exc) or exc.__class__.__name__
        for stage in run.trace.stages:
            if stage.status == "RUNNING":
                stage.status = "FAILED"
                stage.finished_at = _iso(now)
                stage.message = message
        run.trace.skip_remaining(_iso(now), "skipped: the job failed earlier")
        engine.state.traces[run.job.job_id] = run.trace
        error_code = (
            code
            or (exc.code.value if isinstance(exc, AMREError) else "INTERNAL_ERROR")
        )
        details = (
            [item.model_dump(mode="json") for item in exc.details]
            if isinstance(exc, AMREError)
            else []
        )
        self._add_step(
            run,
            JobStep.FINALIZE,
            StepStatus.FAILED,
            message,
            {
                "error_code": error_code,
                "stage": run.trace.failed_stage(),
                "details": details,
                "active_model_retained": True,
            },
        )
        run.job = engine._rewrite_job(
            run.job,
            status=JobStatus.FAILED,
            finished_at=now,
            steps=run.job.steps,
            error=JobError(
                code=error_code,
                message=message,
                detail={
                    "stage": run.trace.failed_stage(),
                    "details": details,
                },
            ),
        )
        engine.state.jobs[run.job.job_id] = run.job
        engine.state.append_event(
            project_id=run.job.project_id,
            event_type="JOB_FAILED",
            message=f"update job failed: {message}",
            job_id=run.job.job_id,
            model_version_id=run.candidate.model_version_id if run.candidate else None,
            base_model_version_id=run.base.model_version_id if run.base else None,
            detail={
                "error_code": error_code,
                "stage": run.trace.failed_stage(),
                "active_model_retained": True,
            },
            at=_iso(now),
        )
        engine.state.metrics[run.job.job_id] = JobMetrics(
            job_id=run.job.job_id,
            project_id=run.job.project_id,
            strategy=run.job.strategy.value,
            trigger_type=run.job.trigger_type.value,
            status=JobStatus.FAILED.value,
            total_seconds=time.monotonic() - run.started_monotonic,
            training_seconds=run.timings.get("training", 0.0),
            reprediction_seconds=run.timings.get("reprediction", 0.0),
            impact_seconds=run.timings.get("impact", 0.0),
            candidate_model_id=run.candidate.model_version_id if run.candidate else None,
            base_model_version_id=run.base.model_version_id if run.base else None,
            decision="failed",
        )
        engine._save()
        return run.job


__all__ = ["UpdateOrchestrator"]
