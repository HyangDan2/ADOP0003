"""Internal, non-contract records owned by WO-0003.

The frozen API contract (``backend/core/contracts``) fixes the *wire* shapes; it does
not carry a structured slot for the engineering evidence WO-0003 must keep:

* the per-check promotion gate report (A05),
* the full re-prediction snapshot of the active model (A06/A07),
* the update impact report — previous/updated prediction, deltas, residuals,
  constraint violations, out-of-scope combinations (A04),
* the weight-evolution report with intercept and factor-impact deltas plus the
  "coefficients are not directly comparable" flag (A03),
* the 11-step workflow trace (WO §2), the model lifecycle record (A06) and the
  change history (A06/A07 step 11).

All of them are therefore module-local value objects with explicit JSON
serialisation. They are surfaced through ``JobStepLog.detail``, the module-only
report getters, and the persisted state document — never through a new wire field
(the contract is frozen and only the Lead Engineer may revise it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else value.isoformat()


# ---------------------------------------------------------------------------
# Dataset fingerprint / delta (A01: duplicate events, retrain on edit/delete)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DatasetFingerprint:
    """Point-in-time digest of the ACTUAL dataset a job trains on.

    ``entries`` maps ``"<combination_id>|<response_id>"`` to a short digest of the
    measurement's value, so two fingerprints can tell new rows from edited and
    deleted rows without reading a snapshot payload. Large projects truncate the
    entry map (``truncated=True``) and then only aggregate counts are comparable.
    """

    content_hash: str
    combination_count: int = 0
    included_combination_count: int = 0
    actual_measurement_count: int = 0
    measured_combination_count: int = 0
    entries: dict[str, str] = field(default_factory=dict)
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "content_hash": self.content_hash,
            "combination_count": self.combination_count,
            "included_combination_count": self.included_combination_count,
            "actual_measurement_count": self.actual_measurement_count,
            "measured_combination_count": self.measured_combination_count,
            "entries": dict(self.entries),
            "truncated": self.truncated,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "DatasetFingerprint":
        return cls(
            content_hash=str(document["content_hash"]),
            combination_count=int(document.get("combination_count", 0)),
            included_combination_count=int(document.get("included_combination_count", 0)),
            actual_measurement_count=int(document.get("actual_measurement_count", 0)),
            measured_combination_count=int(document.get("measured_combination_count", 0)),
            entries={str(k): str(v) for k, v in dict(document.get("entries") or {}).items()},
            truncated=bool(document.get("truncated", False)),
        )

    def delta(self, previous: "DatasetFingerprint | None") -> "DatasetDelta":
        if previous is None:
            return DatasetDelta(detectable=False, reason="no previous fingerprint")
        new = removed = changed = unchanged = 0
        detectable = not (self.truncated or previous.truncated)
        if detectable:
            keys = set(self.entries) | set(previous.entries)
            for key in keys:
                before = previous.entries.get(key)
                after = self.entries.get(key)
                if before is None:
                    new += 1
                elif after is None:
                    removed += 1
                elif after != before:
                    changed += 1
                else:
                    unchanged += 1
        return DatasetDelta(
            detectable=detectable,
            new_measurements=new,
            removed_measurements=removed,
            changed_measurements=changed,
            unchanged_measurements=unchanged,
            combination_count_delta=self.combination_count - previous.combination_count,
            included_combination_delta=(
                self.included_combination_count - previous.included_combination_count
            ),
            actual_measurement_delta=(
                self.actual_measurement_count - previous.actual_measurement_count
            ),
            reason="" if detectable else "fingerprint entries were truncated",
        )


@dataclass(frozen=True)
class DatasetDelta:
    """What changed in the dataset since a previous update job."""

    detectable: bool
    new_measurements: int = 0
    removed_measurements: int = 0
    changed_measurements: int = 0
    unchanged_measurements: int = 0
    combination_count_delta: int = 0
    included_combination_delta: int = 0
    actual_measurement_delta: int = 0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "detectable": self.detectable,
            "new_measurements": self.new_measurements,
            "removed_measurements": self.removed_measurements,
            "changed_measurements": self.changed_measurements,
            "unchanged_measurements": self.unchanged_measurements,
            "combination_count_delta": self.combination_count_delta,
            "included_combination_delta": self.included_combination_delta,
            "actual_measurement_delta": self.actual_measurement_delta,
            "reason": self.reason,
            "update_reason": self.update_reason(),
        }

    def update_reason(self) -> str:
        reasons: list[str] = []
        if self.new_measurements:
            reasons.append(f"{self.new_measurements} new actual measurement(s)")
        if self.changed_measurements:
            reasons.append(f"{self.changed_measurements} edited measurement(s)")
        if self.removed_measurements:
            reasons.append(f"{self.removed_measurements} deleted measurement(s)")
        if not self.detectable and self.actual_measurement_delta:
            reasons.append(f"actual measurement count changed by {self.actual_measurement_delta}")
        if self.combination_count_delta:
            reasons.append(f"design changed by {self.combination_count_delta} combination(s)")
        if reasons:
            return "; ".join(reasons)
        if self.reason == "no previous fingerprint":
            return "first update for this project: no previous fingerprint to compare"
        return "no dataset change detected"


# ---------------------------------------------------------------------------
# Promotion gate (A05)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateCheck:
    """One promotion-gate check with its evidence."""

    name: str
    passed: bool
    code: str
    actual: Any
    threshold: Any
    reason: str
    blocking: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "code": self.code,
            "actual": self.actual,
            "threshold": self.threshold,
            "reason": self.reason,
            "blocking": self.blocking,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "GateCheck":
        return cls(
            name=str(document["name"]),
            passed=bool(document["passed"]),
            code=str(document.get("code", "INTERNAL_ERROR")),
            actual=document.get("actual"),
            threshold=document.get("threshold"),
            reason=str(document.get("reason", "")),
            blocking=bool(document.get("blocking", True)),
        )


@dataclass(frozen=True)
class PromotionGateReport:
    """Structured result of evaluating the WO-0003 A05 gate."""

    model_version_id: str
    base_model_version_id: str | None
    checks: tuple[GateCheck, ...]
    passed: bool
    initial_model: bool
    evaluated_at: str
    policy_digest: str
    dataset_fingerprint: str
    forced: bool = False

    @property
    def failed_checks(self) -> tuple[GateCheck, ...]:
        return tuple(check for check in self.checks if not check.passed and check.blocking)

    def summary(self) -> str:
        if self.passed and not self.forced:
            return "promotion gate satisfied"
        failed = ", ".join(check.name for check in self.failed_checks) or "none"
        prefix = "forced promotion; gate not satisfied" if self.forced else "promotion gate not satisfied"
        return f"{prefix} (failed: {failed})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_version_id": self.model_version_id,
            "base_model_version_id": self.base_model_version_id,
            "checks": [check.to_dict() for check in self.checks],
            "passed": self.passed,
            "initial_model": self.initial_model,
            "evaluated_at": self.evaluated_at,
            "policy_digest": self.policy_digest,
            "dataset_fingerprint": self.dataset_fingerprint,
            "forced": self.forced,
            "summary": self.summary(),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "PromotionGateReport":
        return cls(
            model_version_id=str(document["model_version_id"]),
            base_model_version_id=document.get("base_model_version_id"),
            checks=tuple(GateCheck.from_dict(item) for item in document.get("checks", [])),
            passed=bool(document.get("passed", False)),
            initial_model=bool(document.get("initial_model", False)),
            evaluated_at=str(document.get("evaluated_at", "")),
            policy_digest=str(document.get("policy_digest", "")),
            dataset_fingerprint=str(document.get("dataset_fingerprint", "")),
            forced=bool(document.get("forced", False)),
        )


# ---------------------------------------------------------------------------
# Prediction snapshots (A06/A07)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PredictionSnapshot:
    """Full re-prediction of the valid combination set by one model version.

    ``predictions`` and ``constraint_violations`` are keyed by ``combination_id`` and
    hold plain JSON so a rollback can restore exactly the predictions that belonged
    to the model version that was active at the time.
    """

    prediction_snapshot_id: str
    project_id: str
    model_version_id: str
    dataset_snapshot_id: str | None
    created_at: str
    reason: str
    combinations: tuple[str, ...] = ()
    predictions: dict[str, dict[str, float]] = field(default_factory=dict)
    constraint_violations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    out_of_domain: tuple[str, ...] = ()
    failures: tuple[Mapping[str, str], ...] = ()
    batch_id: str | None = None

    @property
    def predicted_count(self) -> int:
        return len(self.predictions)

    @property
    def violation_count(self) -> int:
        return sum(1 for records in self.constraint_violations.values() if records)

    @property
    def failure_count(self) -> int:
        return len(self.failures)

    def values(self, combination_id: str) -> dict[str, float]:
        return dict(self.predictions.get(combination_id, {}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "prediction_snapshot_id": self.prediction_snapshot_id,
            "project_id": self.project_id,
            "model_version_id": self.model_version_id,
            "dataset_snapshot_id": self.dataset_snapshot_id,
            "created_at": self.created_at,
            "reason": self.reason,
            "combinations": list(self.combinations),
            "predictions": {key: dict(value) for key, value in self.predictions.items()},
            "constraint_violations": {
                key: [dict(item) for item in value]
                for key, value in self.constraint_violations.items()
            },
            "out_of_domain": list(self.out_of_domain),
            "failures": [dict(item) for item in self.failures],
            "batch_id": self.batch_id,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "PredictionSnapshot":
        return cls(
            prediction_snapshot_id=str(document["prediction_snapshot_id"]),
            project_id=str(document["project_id"]),
            model_version_id=str(document["model_version_id"]),
            dataset_snapshot_id=document.get("dataset_snapshot_id"),
            created_at=str(document.get("created_at", "")),
            reason=str(document.get("reason", "")),
            combinations=tuple(str(item) for item in document.get("combinations", [])),
            predictions={
                str(key): {str(k): float(v) for k, v in dict(value).items()}
                for key, value in dict(document.get("predictions") or {}).items()
            },
            constraint_violations={
                str(key): [dict(item) for item in value]
                for key, value in dict(document.get("constraint_violations") or {}).items()
            },
            out_of_domain=tuple(str(item) for item in document.get("out_of_domain", [])),
            failures=tuple(dict(item) for item in document.get("failures", [])),
            batch_id=document.get("batch_id"),
        )


# ---------------------------------------------------------------------------
# Weight evolution (A03)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WeightTermEvolution:
    term: str
    response_id: str
    base_coefficient: float | None
    candidate_coefficient: float | None
    delta: float
    relative_delta: float | None
    status: str  # comparable | added | removed | incomparable

    def to_dict(self) -> dict[str, Any]:
        return {
            "term": self.term,
            "response_id": self.response_id,
            "base_coefficient": self.base_coefficient,
            "candidate_coefficient": self.candidate_coefficient,
            "delta": self.delta,
            "relative_delta": self.relative_delta,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "WeightTermEvolution":
        return cls(
            term=str(document["term"]),
            response_id=str(document["response_id"]),
            base_coefficient=document.get("base_coefficient"),
            candidate_coefficient=document.get("candidate_coefficient"),
            delta=float(document.get("delta", 0.0)),
            relative_delta=document.get("relative_delta"),
            status=str(document.get("status", "comparable")),
        )


@dataclass(frozen=True)
class WeightEvolutionReport:
    """A03 weight evolution: coefficients, intercepts, factor impact, history."""

    candidate_model_id: str
    base_model_version_id: str
    comparable: bool
    incomparability_reasons: tuple[str, ...]
    intercept: dict[str, dict[str, float | None]]
    terms: tuple[WeightTermEvolution, ...]
    factor_impact: dict[str, dict[str, float]]
    l1_delta: float
    l2_delta: float
    max_abs_delta: float
    max_abs_term: str | None
    generated_at: str
    history: tuple[dict[str, Any], ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_model_id": self.candidate_model_id,
            "base_model_version_id": self.base_model_version_id,
            "comparable": self.comparable,
            "incomparability_reasons": list(self.incomparability_reasons),
            "intercept": {key: dict(value) for key, value in self.intercept.items()},
            "terms": [term.to_dict() for term in self.terms],
            "factor_impact": {key: dict(value) for key, value in self.factor_impact.items()},
            "l1_delta": self.l1_delta,
            "l2_delta": self.l2_delta,
            "max_abs_delta": self.max_abs_delta,
            "max_abs_term": self.max_abs_term,
            "generated_at": self.generated_at,
            "history": [dict(item) for item in self.history],
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "WeightEvolutionReport":
        return cls(
            candidate_model_id=str(document["candidate_model_id"]),
            base_model_version_id=str(document["base_model_version_id"]),
            comparable=bool(document.get("comparable", True)),
            incomparability_reasons=tuple(
                str(item) for item in document.get("incomparability_reasons", [])
            ),
            intercept={key: dict(value) for key, value in dict(document.get("intercept") or {}).items()},
            terms=tuple(
                WeightTermEvolution.from_dict(item) for item in document.get("terms", [])
            ),
            factor_impact={
                key: {str(k): float(v) for k, v in dict(value).items()}
                for key, value in dict(document.get("factor_impact") or {}).items()
            },
            l1_delta=float(document.get("l1_delta", 0.0)),
            l2_delta=float(document.get("l2_delta", 0.0)),
            max_abs_delta=float(document.get("max_abs_delta", 0.0)),
            max_abs_term=document.get("max_abs_term"),
            generated_at=str(document.get("generated_at", "")),
            history=tuple(dict(item) for item in document.get("history", [])),
            summary=str(document.get("summary", "")),
        )


# ---------------------------------------------------------------------------
# Update impact analysis (A04)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ImpactRow:
    """One combination × response before/after an update.

    Predicted values stay strictly separate from the ACTUAL value: ``actual_value``
    is only filled from a real measurement and residuals are ``None`` when no
    ACTUAL value exists.
    """

    combination_id: str
    response_id: str
    previous_prediction: float | None
    updated_prediction: float | None
    absolute_delta: float | None
    relative_delta: float | None
    actual_value: float | None
    previous_residual: float | None
    updated_residual: float | None
    out_of_scope: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "combination_id": self.combination_id,
            "response_id": self.response_id,
            "previous_prediction": self.previous_prediction,
            "updated_prediction": self.updated_prediction,
            "absolute_delta": self.absolute_delta,
            "relative_delta": self.relative_delta,
            "actual_value": self.actual_value,
            "previous_residual": self.previous_residual,
            "updated_residual": self.updated_residual,
            "out_of_scope": self.out_of_scope,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "ImpactRow":
        return cls(**{name: document.get(name) for name in cls.__dataclass_fields__})  # type: ignore[arg-type]


@dataclass(frozen=True)
class UpdateImpactReport:
    """A04 impact of replacing the base model with the candidate model."""

    project_id: str
    base_model_version_id: str | None
    candidate_model_id: str
    generated_at: str
    base_prediction_snapshot_id: str | None
    candidate_prediction_snapshot_id: str
    response_ids: tuple[str, ...]
    combination_count: int
    compared_combination_count: int
    affected_count: int
    tolerance: float
    max_change: dict[str, Any] | None = None
    per_response: dict[str, dict[str, float]] = field(default_factory=dict)
    constraint_violations: tuple[dict[str, Any], ...] = ()
    out_of_scope: tuple[str, ...] = ()
    rows: tuple[ImpactRow, ...] = ()
    residual_improvement: dict[str, dict[str, float | None]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "base_model_version_id": self.base_model_version_id,
            "candidate_model_id": self.candidate_model_id,
            "generated_at": self.generated_at,
            "base_prediction_snapshot_id": self.base_prediction_snapshot_id,
            "candidate_prediction_snapshot_id": self.candidate_prediction_snapshot_id,
            "response_ids": list(self.response_ids),
            "combination_count": self.combination_count,
            "compared_combination_count": self.compared_combination_count,
            "affected_count": self.affected_count,
            "tolerance": self.tolerance,
            "max_change": dict(self.max_change) if self.max_change else None,
            "per_response": {key: dict(value) for key, value in self.per_response.items()},
            "constraint_violations": [dict(item) for item in self.constraint_violations],
            "out_of_scope": list(self.out_of_scope),
            "rows": [row.to_dict() for row in self.rows],
            "residual_improvement": {
                key: dict(value) for key, value in self.residual_improvement.items()
            },
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "UpdateImpactReport":
        return cls(
            project_id=str(document["project_id"]),
            base_model_version_id=document.get("base_model_version_id"),
            candidate_model_id=str(document["candidate_model_id"]),
            generated_at=str(document.get("generated_at", "")),
            base_prediction_snapshot_id=document.get("base_prediction_snapshot_id"),
            candidate_prediction_snapshot_id=str(
                document.get("candidate_prediction_snapshot_id", "")
            ),
            response_ids=tuple(str(item) for item in document.get("response_ids", [])),
            combination_count=int(document.get("combination_count", 0)),
            compared_combination_count=int(document.get("compared_combination_count", 0)),
            affected_count=int(document.get("affected_count", 0)),
            tolerance=float(document.get("tolerance", 0.0)),
            max_change=dict(document["max_change"]) if document.get("max_change") else None,
            per_response={
                key: {str(k): float(v) for k, v in dict(value).items()}
                for key, value in dict(document.get("per_response") or {}).items()
            },
            constraint_violations=tuple(
                dict(item) for item in document.get("constraint_violations", [])
            ),
            out_of_scope=tuple(str(item) for item in document.get("out_of_scope", [])),
            rows=tuple(ImpactRow.from_dict(item) for item in document.get("rows", [])),
            residual_improvement={
                key: dict(value) for key, value in dict(document.get("residual_improvement") or {}).items()
            },
        )


# ---------------------------------------------------------------------------
# Workflow trace (WO §2 — eleven ordered steps)
# ---------------------------------------------------------------------------

WORKFLOW_STAGES: tuple[str, ...] = (
    "register_actual_measurement",
    "dataset_snapshot",
    "active_model_lookup",
    "train_candidate",
    "compare_models",
    "quality_and_constraint_verification",
    "full_combination_reprediction",
    "impact_analysis",
    "promotion_decision",
    "atomic_activation",
    "change_history",
)


@dataclass
class TraceStage:
    stage: str
    status: str = "PENDING"  # PENDING | RUNNING | SUCCEEDED | FAILED | SKIPPED
    started_at: str | None = None
    finished_at: str | None = None
    message: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "message": self.message,
            "detail": dict(self.detail),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "TraceStage":
        return cls(
            stage=str(document["stage"]),
            status=str(document.get("status", "PENDING")),
            started_at=document.get("started_at"),
            finished_at=document.get("finished_at"),
            message=str(document.get("message", "")),
            detail=dict(document.get("detail") or {}),
        )


@dataclass
class WorkflowTrace:
    """Ordered 11-step trace of one update job."""

    stages: list[TraceStage] = field(default_factory=list)

    @classmethod
    def create(cls) -> "WorkflowTrace":
        return cls(stages=[TraceStage(stage=name) for name in WORKFLOW_STAGES])

    def stage(self, name: str) -> TraceStage:
        for item in self.stages:
            if item.stage == name:
                return item
        raise KeyError(f"unknown workflow stage {name!r}")

    def start(self, name: str, at: str, message: str = "") -> None:
        item = self.stage(name)
        item.status = "RUNNING"
        item.started_at = at
        item.finished_at = None
        if message:
            item.message = message

    def finish(
        self,
        name: str,
        status: str,
        at: str,
        message: str = "",
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        item = self.stage(name)
        item.status = status
        item.finished_at = at
        if item.started_at is None:
            item.started_at = at
        if message:
            item.message = message
        if detail:
            item.detail.update({key: value for key, value in detail.items()})

    def skip_remaining(self, at: str, reason: str) -> None:
        for item in self.stages:
            if item.status == "PENDING":
                item.status = "SKIPPED"
                item.finished_at = at
                item.message = item.message or reason

    def failed_stage(self) -> str | None:
        for item in self.stages:
            if item.status == "FAILED":
                return item.stage
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"stages": [item.to_dict() for item in self.stages]}

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "WorkflowTrace":
        return cls(stages=[TraceStage.from_dict(item) for item in document.get("stages", [])])


# ---------------------------------------------------------------------------
# Model lifecycle record (A06)
# ---------------------------------------------------------------------------


@dataclass
class ModelRecord:
    """WO-0003-owned lifecycle metadata for one model version.

    WO-0002 owns training and the artifact; WO-0003 owns the update policy and the
    운영 모델 lifecycle (WO-0003 §5). The status here is therefore the authoritative
    lifecycle view for the adaptive engine, layered over the model version the
    regression engine returns.
    """

    model_version_id: str
    project_id: str
    version_label: str
    status: str = "CANDIDATE"
    parent_model_version_id: str | None = None
    dataset_snapshot_id: str | None = None
    update_strategy: str | None = None
    update_reason: str = ""
    job_id: str | None = None
    coefficient_delta: dict[str, Any] | None = None
    coefficient_digest: str | None = None
    coefficients: dict[str, float] = field(default_factory=dict)
    evaluation: dict[str, Any] | None = None
    promotion_decision: dict[str, Any] | None = None
    prediction_snapshot_id: str | None = None
    trained_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    validated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_version_id": self.model_version_id,
            "project_id": self.project_id,
            "version_label": self.version_label,
            "status": self.status,
            "parent_model_version_id": self.parent_model_version_id,
            "dataset_snapshot_id": self.dataset_snapshot_id,
            "update_strategy": self.update_strategy,
            "update_reason": self.update_reason,
            "job_id": self.job_id,
            "coefficient_delta": self.coefficient_delta,
            "coefficient_digest": self.coefficient_digest,
            "coefficients": dict(self.coefficients),
            "evaluation": self.evaluation,
            "promotion_decision": self.promotion_decision,
            "prediction_snapshot_id": self.prediction_snapshot_id,
            "trained_at": self.trained_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "validated_at": self.validated_at,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "ModelRecord":
        return cls(
            model_version_id=str(document["model_version_id"]),
            project_id=str(document["project_id"]),
            version_label=str(document.get("version_label", "v1")),
            status=str(document.get("status", "CANDIDATE")),
            parent_model_version_id=document.get("parent_model_version_id"),
            dataset_snapshot_id=document.get("dataset_snapshot_id"),
            update_strategy=document.get("update_strategy"),
            update_reason=str(document.get("update_reason", "")),
            job_id=document.get("job_id"),
            coefficient_delta=document.get("coefficient_delta"),
            coefficient_digest=document.get("coefficient_digest"),
            coefficients={
                str(k): float(v) for k, v in dict(document.get("coefficients") or {}).items()
            },
            evaluation=document.get("evaluation"),
            promotion_decision=document.get("promotion_decision"),
            prediction_snapshot_id=document.get("prediction_snapshot_id"),
            trained_at=document.get("trained_at"),
            created_at=str(document.get("created_at", "")),
            updated_at=str(document.get("updated_at", "")),
            validated_at=document.get("validated_at"),
        )


# ---------------------------------------------------------------------------
# Change history (A06 / WO §2 step 11)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChangeEvent:
    sequence: int
    at: str
    project_id: str
    event_type: str
    message: str
    job_id: str | None = None
    model_version_id: str | None = None
    base_model_version_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "at": self.at,
            "project_id": self.project_id,
            "event_type": self.event_type,
            "message": self.message,
            "job_id": self.job_id,
            "model_version_id": self.model_version_id,
            "base_model_version_id": self.base_model_version_id,
            "detail": dict(self.detail),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "ChangeEvent":
        return cls(
            sequence=int(document.get("sequence", 0)),
            at=str(document.get("at", "")),
            project_id=str(document.get("project_id", "")),
            event_type=str(document.get("event_type", "")),
            message=str(document.get("message", "")),
            job_id=document.get("job_id"),
            model_version_id=document.get("model_version_id"),
            base_model_version_id=document.get("base_model_version_id"),
            detail=dict(document.get("detail") or {}),
        )


# ---------------------------------------------------------------------------
# Operational metrics (A08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JobMetrics:
    job_id: str
    project_id: str
    strategy: str
    trigger_type: str
    status: str
    total_seconds: float
    training_seconds: float
    reprediction_seconds: float
    impact_seconds: float
    candidate_model_id: str | None = None
    base_model_version_id: str | None = None
    metric_value: float | None = None
    base_metric_value: float | None = None
    decision: str = ""
    combination_count: int = 0
    prediction_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "strategy": self.strategy,
            "trigger_type": self.trigger_type,
            "status": self.status,
            "total_seconds": self.total_seconds,
            "training_seconds": self.training_seconds,
            "reprediction_seconds": self.reprediction_seconds,
            "impact_seconds": self.impact_seconds,
            "candidate_model_id": self.candidate_model_id,
            "base_model_version_id": self.base_model_version_id,
            "metric_value": self.metric_value,
            "base_metric_value": self.base_metric_value,
            "decision": self.decision,
            "combination_count": self.combination_count,
            "prediction_count": self.prediction_count,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "JobMetrics":
        return cls(
            job_id=str(document["job_id"]),
            project_id=str(document.get("project_id", "")),
            strategy=str(document.get("strategy", "")),
            trigger_type=str(document.get("trigger_type", "")),
            status=str(document.get("status", "")),
            total_seconds=float(document.get("total_seconds", 0.0)),
            training_seconds=float(document.get("training_seconds", 0.0)),
            reprediction_seconds=float(document.get("reprediction_seconds", 0.0)),
            impact_seconds=float(document.get("impact_seconds", 0.0)),
            candidate_model_id=document.get("candidate_model_id"),
            base_model_version_id=document.get("base_model_version_id"),
            metric_value=document.get("metric_value"),
            base_metric_value=document.get("base_metric_value"),
            decision=str(document.get("decision", "")),
            combination_count=int(document.get("combination_count", 0)),
            prediction_count=int(document.get("prediction_count", 0)),
        )


__all__ = [
    "DatasetFingerprint",
    "DatasetDelta",
    "GateCheck",
    "PromotionGateReport",
    "PredictionSnapshot",
    "WeightTermEvolution",
    "WeightEvolutionReport",
    "ImpactRow",
    "UpdateImpactReport",
    "WORKFLOW_STAGES",
    "TraceStage",
    "WorkflowTrace",
    "ModelRecord",
    "ChangeEvent",
    "JobMetrics",
]
