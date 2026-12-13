"""WO-0003 analysis: weight evolution (A03), update impact (A04), model comparison.

Everything here is computed from what the two engines actually return — coefficients,
metrics and predictions of trained models — never from a hardcoded association factor
(A04: "조합 간 영향 관계는 실제 학습 모델을 통해 계산하며 임의의 연관계수를
하드코딩하지 않는다").

The module talks only to ``RegressionEngineProtocol`` and ``DataEngineProtocol``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from backend.core.contracts.dto import (
    CombinationImpactEntry,
    CombinationImpactReport,
    CombinationImpactRequest,
    EvaluateModelRequest,
    ModelComparisonResult,
    ModelComparisonRow,
    PredictRequest,
    WeightDeltaEntry,
    WeightDeltaReport,
    WeightDeltaRequest,
)
from backend.core.contracts.entities import (
    EvaluationMetrics,
    FeatureSchemaEntry,
    ModelVersion,
    OutOfDomainWarning,
    PredictionRecord,
)
from backend.core.contracts.enums import (
    ConstraintType,
    DataValueType,
    FactorType,
    ImpactStrategy,
    MetricName,
)
from backend.core.contracts.errors import (
    ArtifactUnavailableError,
    ValidationError,
)
from backend.core.contracts.protocols import DataEngineProtocol, RegressionEngineProtocol

from .config import EngineSettings, PromotionPolicy
from .records import (
    ImpactRow,
    UpdateImpactReport,
    WeightEvolutionReport,
    WeightTermEvolution,
    PredictionSnapshot,
)

HIGHER_IS_BETTER = frozenset({MetricName.R2})
RANGE_SWEEP_STEPS = 5


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# ACTUAL value index — predictions and measurements stay separate
# ---------------------------------------------------------------------------


class ActualValueIndex:
    """ACTUAL measurements of a project keyed by ``(combination_id, response_id)``.

    Only ``ACTUAL`` measurements enter the index: a ``PREDICTED`` value can never
    become an actual value and therefore never a residual (Contract Lock §4.1).
    """

    def __init__(self, values: Mapping[tuple[str, str], float] | None = None) -> None:
        self._values = dict(values or {})

    def __len__(self) -> int:
        return len(self._values)

    def get(self, combination_id: str, response_id: str) -> float | None:
        return self._values.get((combination_id, response_id))

    def measured_combinations(self) -> set[str]:
        return {combination_id for combination_id, _ in self._values}

    def to_dict(self) -> dict[str, float]:
        return {f"{combination_id}|{response_id}": value for (combination_id, response_id), value in self._values.items()}

    @classmethod
    def from_measurements(cls, measurements: Iterable[Any]) -> "ActualValueIndex":
        buckets: dict[tuple[str, str], list[float]] = {}
        for measurement in measurements:
            if measurement.value_type is not DataValueType.ACTUAL:
                continue
            value = measurement.effective_value
            if value is None:
                continue
            buckets.setdefault((measurement.combination_id, measurement.response_id), []).append(
                float(value)
            )
        return cls({key: sum(items) / len(items) for key, items in buckets.items()})

    @classmethod
    def build(
        cls, data: DataEngineProtocol, project_id: str, settings: EngineSettings
    ) -> "ActualValueIndex":
        from backend.core.contracts.dto import MeasurementQuery

        collected: list[Any] = []
        offset = 0
        while True:
            page = data.query_measurements(
                project_id,
                MeasurementQuery(
                    value_type=DataValueType.ACTUAL,
                    limit=settings.measurement_page_size,
                    offset=offset,
                ),
            )
            collected.extend(page.items)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
        return cls.from_measurements(collected)


# ---------------------------------------------------------------------------
# Weight evolution (A03)
# ---------------------------------------------------------------------------


def coefficient_map(coeffs: Any) -> dict[tuple[str, str], float]:
    if coeffs is None:
        return {}
    return {(term.response_id, term.term): float(term.coefficient) for term in coeffs.terms}


def intercept_map(coeffs: Any) -> dict[str, float]:
    if coeffs is None:
        return {}
    return {response_id: float(value) for response_id, value in coeffs.intercept.items()}


def term_factor_id(term: str, schema: Sequence[FeatureSchemaEntry]) -> str:
    for entry in schema:
        if term in entry.columns or term == entry.name:
            return entry.factor_id
        if term.startswith(f"{entry.name}^"):
            return entry.factor_id
    if "*" in term:
        first = term.split("*", 1)[0]
        for entry in schema:
            if entry.name == first:
                return entry.factor_id
    return "unmapped"


def incomparability_reasons(base: ModelVersion, candidate: ModelVersion) -> tuple[str, ...]:
    """Why two models' coefficients cannot be compared directly (A03).

    Feature schema changes (a level added/removed, a factor renamed, a polynomial or
    interaction column appearing) and preprocessing changes (standardization or
    imputation policy, encoder) both change what a coefficient *means*, so a raw
    delta would be misleading. The reason is reported instead of being hidden.
    """

    reasons: list[str] = []
    base_schema = {entry.factor_id: entry for entry in base.feature_schema}
    candidate_schema = {entry.factor_id: entry for entry in candidate.feature_schema}
    if set(base_schema) != set(candidate_schema):
        only_base = sorted(set(base_schema) - set(candidate_schema))
        only_candidate = sorted(set(candidate_schema) - set(base_schema))
        reasons.append(
            f"feature set changed (removed factors: {only_base or 'none'}, "
            f"added factors: {only_candidate or 'none'})"
        )
    for factor_id in sorted(set(base_schema) & set(candidate_schema)):
        before = base_schema[factor_id]
        after = candidate_schema[factor_id]
        if before.name != after.name:
            reasons.append(f"factor {factor_id} renamed ({before.name} -> {after.name})")
        if list(before.columns) != list(after.columns):
            reasons.append(
                f"factor {before.name} columns changed "
                f"({list(before.columns)} -> {list(after.columns)})"
            )
        if [level.level_id for level in before.levels] != [
            level.level_id for level in after.levels
        ]:
            reasons.append(f"factor {before.name} levels changed")
    base_prep = base.preprocessing_config
    candidate_prep = candidate.preprocessing_config
    if base_prep.encoder is not candidate_prep.encoder:
        reasons.append(
            f"encoder changed ({base_prep.encoder.value} -> {candidate_prep.encoder.value})"
        )
    if base_prep.standardize != candidate_prep.standardize:
        reasons.append(
            f"standardization changed ({base_prep.standardize} -> {candidate_prep.standardize})"
        )
    if base_prep.polynomial_degree != candidate_prep.polynomial_degree:
        reasons.append(
            "polynomial degree changed "
            f"({base_prep.polynomial_degree} -> {candidate_prep.polynomial_degree})"
        )
    if base_prep.include_interactions != candidate_prep.include_interactions:
        reasons.append(
            "interaction terms changed "
            f"({base_prep.include_interactions} -> {candidate_prep.include_interactions})"
        )
    if base_prep.missing_policy != candidate_prep.missing_policy:
        reasons.append(
            f"missing policy changed ({base_prep.missing_policy} -> {candidate_prep.missing_policy})"
        )
    return tuple(reasons)


def analyze_weight_evolution(
    candidate: ModelVersion,
    base: ModelVersion,
    *,
    response_id: str | None = None,
    top_n: int | None = None,
    history: Sequence[Mapping[str, Any]] = (),
    generated_at: datetime | None = None,
) -> WeightEvolutionReport:
    """A03: old vs new coefficients, intercept delta, factor-impact delta, history."""

    if candidate.project_id != base.project_id:
        raise ValidationError("models from different projects cannot be compared")
    if candidate.coefficients is None or base.coefficients is None:
        raise ArtifactUnavailableError("both models must carry coefficients")

    reasons = incomparability_reasons(base, candidate)
    comparable = not reasons
    base_terms = coefficient_map(base.coefficients)
    candidate_terms = coefficient_map(candidate.coefficients)
    base_intercepts = intercept_map(base.coefficients)
    candidate_intercepts = intercept_map(candidate.coefficients)

    schema = list(candidate.feature_schema)
    entries: list[WeightTermEvolution] = []
    for key in sorted(set(base_terms) | set(candidate_terms)):
        term_response, term = key
        if response_id and term_response != response_id:
            continue
        before = base_terms.get(key)
        after = candidate_terms.get(key)
        if before is None and after is None:  # pragma: no cover - defensive
            continue
        delta = float((after or 0.0) - (before or 0.0))
        if before is not None and abs(before) > 1e-12:
            relative: float | None = delta / abs(before)
        else:
            relative = None
        if not comparable:
            status = "incomparable"
        elif before is None:
            status = "added"
        elif after is None:
            status = "removed"
        else:
            status = "comparable"
        entries.append(
            WeightTermEvolution(
                term=term,
                response_id=term_response,
                base_coefficient=before,
                candidate_coefficient=after,
                delta=delta,
                relative_delta=relative,
                status=status,
            )
        )
    entries.sort(key=lambda item: abs(item.delta), reverse=True)

    # Aggregates cover every compared term; the reported list may be truncated by top_n.
    all_deltas = np.asarray([abs(item.delta) for item in entries], dtype=float)
    l1 = float(np.sum(all_deltas)) if len(all_deltas) else 0.0
    l2 = float(np.sqrt(np.sum(all_deltas**2))) if len(all_deltas) else 0.0
    max_abs = float(np.max(all_deltas)) if len(all_deltas) else 0.0
    max_term = entries[0].term if entries else None

    intercept: dict[str, dict[str, float | None]] = {}
    for rid in sorted(set(base_intercepts) | set(candidate_intercepts)):
        if response_id and rid != response_id:
            continue
        before = base_intercepts.get(rid)
        after = candidate_intercepts.get(rid)
        delta = float((after or 0.0) - (before or 0.0))
        intercept[rid] = {
            "base": before,
            "candidate": after,
            "delta": delta,
            "relative_delta": (delta / abs(before)) if before and abs(before) > 1e-12 else None,
        }

    factor_impact: dict[str, dict[str, float]] = {}
    for response_key, term in sorted(set(base_terms) | set(candidate_terms)):
        if response_id and response_key != response_id:
            continue
        factor_id = term_factor_id(term, schema)
        buckets = factor_impact.setdefault(
            factor_id,
            {"base": 0.0, "candidate": 0.0, "delta": 0.0},
        )
        buckets["base"] += abs(base_terms.get((response_key, term), 0.0))
        buckets["candidate"] += abs(candidate_terms.get((response_key, term), 0.0))
        buckets["delta"] = buckets["candidate"] - buckets["base"]

    reported = entries[:top_n] if top_n is not None else entries

    if not comparable:
        summary = "coefficients are not directly comparable: " + "; ".join(reasons)
    elif reported:
        summary = (
            f"{len(reported)} term(s) reported; largest move {reported[0].term!r} "
            f"({reported[0].delta:+.6g})"
        )
    else:
        summary = "no coefficient differences for the requested scope"

    return WeightEvolutionReport(
        candidate_model_id=candidate.model_version_id,
        base_model_version_id=base.model_version_id,
        comparable=comparable,
        incomparability_reasons=reasons,
        intercept=intercept,
        terms=tuple(reported),
        factor_impact=factor_impact,
        l1_delta=l1,
        l2_delta=l2,
        max_abs_delta=max_abs,
        max_abs_term=max_term,
        generated_at=(generated_at or utcnow()).isoformat(),
        history=tuple(dict(item) for item in history),
        summary=summary,
    )


def weight_delta_report(
    report: WeightEvolutionReport,
    *,
    request: WeightDeltaRequest,
    generated_at: datetime | None = None,
) -> WeightDeltaReport:
    """Project the rich A03 report onto the frozen ``WeightDeltaReport`` DTO."""

    entries = [
        WeightDeltaEntry(
            term=item.term,
            response_id=item.response_id,
            base_coefficient=float(item.base_coefficient or 0.0),
            candidate_coefficient=float(item.candidate_coefficient or 0.0),
            delta=item.delta,
            relative_delta=item.relative_delta,
        )
        for item in report.terms[: request.top_n]
    ]
    summary = report.summary
    if report.intercept:
        intercept_bits = ", ".join(
            f"{rid} {values['delta']:+.6g}" for rid, values in sorted(report.intercept.items())
        )
        summary = f"{summary}; intercept delta {intercept_bits}"
    return WeightDeltaReport(
        candidate_model_id=report.candidate_model_id,
        base_model_version_id=report.base_model_version_id,
        entries=entries,
        l1_delta=report.l1_delta,
        l2_delta=report.l2_delta,
        max_abs_delta=report.max_abs_delta,
        generated_at=generated_at or utcnow(),
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Response constraints, recomputed from the predicted values
# ---------------------------------------------------------------------------

CONSTRAINT_TOLERANCE = 1e-6
SUM_100_TOLERANCE = 1.0


def recompute_constraint_violations(
    predictions: Mapping[str, Mapping[str, float]],
    responses: Sequence[Any],
    *,
    tolerance: float = CONSTRAINT_TOLERANCE,
) -> dict[str, list[dict[str, Any]]]:
    """Check predicted values against each response's contractual constraint.

    WO-0003 must not take the regression engine's word for it: a bound violated by a
    prediction is a bound violated, whoever computed the value (A05 "Response
    Constraint 준수"). The result is keyed by ``combination_id``.
    """

    schema = {entry.response_id: entry for entry in responses}
    violations: dict[str, list[dict[str, Any]]] = {}
    groups: dict[str, list[Any]] = {}
    for entry in responses:
        if entry.constraint_type is ConstraintType.SUM_100_GROUP and entry.group_id:
            groups.setdefault(entry.group_id, []).append(entry)
    for combination_id, values in predictions.items():
        found: list[dict[str, Any]] = []
        for response_id, value in values.items():
            entry = schema.get(response_id)
            if entry is None:
                continue
            if entry.min_value is not None and value < entry.min_value - tolerance:
                found.append(
                    {
                        "response_id": response_id,
                        "constraint_type": entry.constraint_type.value,
                        "message": (
                            f"{entry.display_name}={value:.6g} is below {entry.min_value}"
                        ),
                        "value": float(value),
                        "min_value": entry.min_value,
                        "max_value": entry.max_value,
                        "group_id": entry.group_id,
                    }
                )
            if entry.max_value is not None and value > entry.max_value + tolerance:
                found.append(
                    {
                        "response_id": response_id,
                        "constraint_type": entry.constraint_type.value,
                        "message": (
                            f"{entry.display_name}={value:.6g} is above {entry.max_value}"
                        ),
                        "value": float(value),
                        "min_value": entry.min_value,
                        "max_value": entry.max_value,
                        "group_id": entry.group_id,
                    }
                )
        for group_id, entries in groups.items():
            members = [values.get(entry.response_id) for entry in entries]
            if any(member is None for member in members):
                continue
            total = float(sum(members))  # type: ignore[arg-type]
            if abs(total - 100.0) > SUM_100_TOLERANCE:
                found.append(
                    {
                        "response_id": entries[0].response_id,
                        "constraint_type": ConstraintType.SUM_100_GROUP.value,
                        "message": f"group {group_id!r} sums to {total:.6g}, not 100",
                        "value": total,
                        "min_value": 0.0,
                        "max_value": 100.0,
                        "group_id": group_id,
                    }
                )
        if found:
            violations[combination_id] = found
    return violations


# ---------------------------------------------------------------------------
# Update impact (A04)
# ---------------------------------------------------------------------------


def analyze_update_impact(
    *,
    project_id: str,
    base_model_version_id: str | None,
    candidate: ModelVersion,
    candidate_snapshot: PredictionSnapshot,
    base_snapshot: PredictionSnapshot | None,
    actuals: ActualValueIndex,
    policy: PromotionPolicy,
    generated_at: datetime | None = None,
) -> UpdateImpactReport:
    """A04: previous vs updated prediction, deltas, actual values and residuals."""

    response_ids = tuple(entry.response_id for entry in candidate.response_schema)
    tolerance = float(policy.impact_absolute_tolerance)
    rows: list[ImpactRow] = []
    affected: set[str] = set()
    per_response: dict[str, dict[str, float]] = {
        response_id: {
            "compared": 0,
            "affected": 0,
            "mean_absolute_delta": 0.0,
            "max_absolute_delta": 0.0,
        }
        for response_id in response_ids
    }
    residual_base: dict[str, list[float]] = {response_id: [] for response_id in response_ids}
    residual_updated: dict[str, list[float]] = {response_id: [] for response_id in response_ids}

    base_predictions = base_snapshot.predictions if base_snapshot else {}
    compared_combinations: set[str] = set()
    for combination_id in candidate_snapshot.combinations:
        updated_values = candidate_snapshot.predictions.get(combination_id)
        previous_values = base_predictions.get(combination_id)
        for response_id in response_ids:
            updated = None if updated_values is None else updated_values.get(response_id)
            previous = None if previous_values is None else previous_values.get(response_id)
            if updated is None:
                continue
            absolute_delta: float | None = None
            relative_delta: float | None = None
            if previous is not None:
                compared_combinations.add(combination_id)
                absolute_delta = updated - previous
                relative_delta = (
                    absolute_delta / abs(previous) if abs(previous) > 1e-12 else None
                )
                bucket = per_response[response_id]
                bucket["compared"] += 1
                bucket["mean_absolute_delta"] += abs(absolute_delta)
                bucket["max_absolute_delta"] = max(
                    bucket["max_absolute_delta"], abs(absolute_delta)
                )
                if abs(absolute_delta) > tolerance:
                    bucket["affected"] += 1
                    affected.add(combination_id)
            actual = actuals.get(combination_id, response_id)
            previous_residual = None
            updated_residual = None
            if actual is not None and previous is not None and updated is not None:
                previous_residual = actual - previous
                updated_residual = actual - updated
                residual_base[response_id].append(abs(previous_residual))
                residual_updated[response_id].append(abs(updated_residual))
            rows.append(
                ImpactRow(
                    combination_id=combination_id,
                    response_id=response_id,
                    previous_prediction=previous,
                    updated_prediction=updated,
                    absolute_delta=absolute_delta,
                    relative_delta=relative_delta,
                    actual_value=actual,
                    previous_residual=previous_residual,
                    updated_residual=updated_residual,
                )
            )

    for bucket in per_response.values():
        if bucket["compared"]:
            bucket["mean_absolute_delta"] = bucket["mean_absolute_delta"] / bucket["compared"]

    ranked = sorted(
        (row for row in rows if row.absolute_delta is not None),
        key=lambda row: abs(row.absolute_delta or 0.0),
        reverse=True,
    )
    max_change = None
    if ranked:
        top = ranked[0]
        max_change = {
            "combination_id": top.combination_id,
            "response_id": top.response_id,
            "previous_prediction": top.previous_prediction,
            "updated_prediction": top.updated_prediction,
            "absolute_delta": top.absolute_delta,
            "relative_delta": top.relative_delta,
            "actual_value": top.actual_value,
        }

    residual_improvement = {
        response_id: {
            "mean_absolute_previous_residual": (
                float(np.mean(residual_base[response_id])) if residual_base[response_id] else None
            ),
            "mean_absolute_updated_residual": (
                float(np.mean(residual_updated[response_id]))
                if residual_updated[response_id]
                else None
            ),
            "compared": len(residual_base[response_id]),
        }
        for response_id in response_ids
    }

    out_of_scope = tuple(sorted({item["combination_id"] for item in candidate_snapshot.failures}))
    recomputed = recompute_constraint_violations(
        candidate_snapshot.predictions, candidate.response_schema
    )
    merged: dict[str, list[dict[str, Any]]] = {
        combination_id: list(records) for combination_id, records in recomputed.items()
    }
    for combination_id, records in candidate_snapshot.constraint_violations.items():
        bucket = merged.setdefault(combination_id, [])
        known = {(item.get("response_id"), item.get("message")) for item in bucket}
        for record in records:
            if (record.get("response_id"), record.get("message")) not in known:
                bucket.append(dict(record))
    return UpdateImpactReport(
        project_id=project_id,
        base_model_version_id=base_model_version_id,
        candidate_model_id=candidate.model_version_id,
        generated_at=(generated_at or utcnow()).isoformat(),
        base_prediction_snapshot_id=(
            base_snapshot.prediction_snapshot_id if base_snapshot else None
        ),
        candidate_prediction_snapshot_id=candidate_snapshot.prediction_snapshot_id,
        response_ids=response_ids,
        combination_count=len(candidate_snapshot.combinations),
        compared_combination_count=len(compared_combinations),
        affected_count=len(affected),
        tolerance=tolerance,
        max_change=max_change,
        per_response=per_response,
        constraint_violations=tuple(
            {"combination_id": combination_id, **violation}
            for combination_id, violations in sorted(merged.items())
            for violation in violations
        ),
        out_of_scope=out_of_scope,
        rows=tuple(rows[: policy.impact_top_rows]),
        residual_improvement=residual_improvement,
    )


# ---------------------------------------------------------------------------
# Model comparison on one validation basis
# ---------------------------------------------------------------------------


def metric_value(metrics: EvaluationMetrics, metric: MetricName) -> float:
    if metric is MetricName.R2:
        if metrics.r2_macro is not None:
            return float(metrics.r2_macro)
        values = [m.r2 for m in metrics.response_metrics.values() if m.r2 is not None]
    elif metric is MetricName.RMSE:
        if metrics.rmse_macro is not None:
            return float(metrics.rmse_macro)
        values = [m.rmse for m in metrics.response_metrics.values()]
    else:
        values = [
            getattr(m, metric.value)
            for m in metrics.response_metrics.values()
            if getattr(m, metric.value) is not None
        ]
    if not values:
        raise ValidationError(f"model has no {metric.value} score")
    return float(np.mean(values))


def evaluate_on_snapshot(
    regression: RegressionEngineProtocol, model_version_id: str, snapshot_id: str | None
) -> EvaluationMetrics:
    """Score one model on a fixed dataset so two models share the same basis."""

    report = regression.evaluate_model(
        model_version_id,
        EvaluateModelRequest(snapshot_id=snapshot_id, test_size=0.2, cv_folds=None, random_seed=42),
    )
    return report.metrics


def build_model_comparison(
    *,
    models: Sequence[ModelVersion],
    metric: MetricName,
    snapshot_id: str | None,
    metrics_by_model: Mapping[str, EvaluationMetrics],
    basis_note: str,
    generated_at: datetime | None = None,
) -> ModelComparisonResult:
    scores = {model.model_version_id: metric_value(metrics_by_model[model.model_version_id], metric) for model in models}
    higher_is_better = metric in HIGHER_IS_BETTER
    ordered = sorted(
        models,
        key=lambda model: (
            -scores[model.model_version_id] if higher_is_better else scores[model.model_version_id],
            model.model_version_id,
        ),
    )
    best = scores[ordered[0].model_version_id]
    rows = [
        ModelComparisonRow(
            model_version_id=model.model_version_id,
            version_label=model.version_label,
            status=model.status.value,
            metric_value=scores[model.model_version_id],
            rank=rank,
            delta_to_best=abs(scores[model.model_version_id] - best),
        )
        for rank, model in enumerate(ordered, start=1)
    ]
    return ModelComparisonResult(
        metric=metric,
        snapshot_id=snapshot_id,
        winner_model_id=ordered[0].model_version_id,
        rows=rows,
        compared_at=generated_at or utcnow(),
        note=basis_note,
    )


# ---------------------------------------------------------------------------
# Combination impact (contract DTO) — computed by probing the trained model
# ---------------------------------------------------------------------------


class CombinationImpactAnalyzer:
    """Factor-level impact of one trained model, measured by re-predicting probes.

    The contract's ``CombinationImpactReport`` is a *main-effect* view. Every number
    comes from ``regression.predict`` on the stored model, so the report always
    matches the model that is actually in use.
    """

    def __init__(self, regression: RegressionEngineProtocol) -> None:
        self.regression = regression

    def analyze(self, payload: CombinationImpactRequest) -> CombinationImpactReport:
        model = self.regression.get_model(payload.model_version_id)
        response = next(
            (entry for entry in model.response_schema if entry.response_id == payload.response_id),
            None,
        )
        if response is None:
            raise ValidationError("the model does not predict this response")

        center: dict[str, Any] = {}
        probes: list[tuple[FeatureSchemaEntry, str | None, float | None, Any]] = []
        for entry in model.feature_schema:
            if entry.factor_type is FactorType.CATEGORICAL:
                if not entry.levels:
                    continue
                center[entry.factor_id] = entry.levels[0].level_id
                options: list[Any] = [level.level_id for level in entry.levels]
                if payload.factor_id and entry.factor_id != payload.factor_id:
                    continue
                for level_id in options:
                    probes.append((entry, level_id, None, level_id))
            else:
                if entry.range is None:  # pragma: no cover - contract guarantees range
                    continue
                center[entry.factor_id] = (entry.range.min + entry.range.max) / 2.0
                if payload.factor_id and entry.factor_id != payload.factor_id:
                    continue
                if payload.strategy is ImpactStrategy.RANGE_SWEEP:
                    for value in np.linspace(entry.range.min, entry.range.max, RANGE_SWEEP_STEPS):
                        probes.append((entry, None, float(value), float(value)))
                else:
                    for value in (entry.range.min, entry.range.max):
                        probes.append((entry, None, float(value), float(value)))
        if payload.factor_id and all(entry.factor_id != payload.factor_id for entry, *_ in probes):
            raise ValidationError("the requested factor is not part of this model")

        baseline_record = self._predict(model, center, payload.response_id)
        baseline = baseline_record.predicted_values[payload.response_id]
        entries: list[CombinationImpactEntry] = []
        for entry, level_id, value, raw_value in probes:
            probe_values = dict(center)
            probe_values[entry.factor_id] = raw_value
            record = self._predict(model, probe_values, payload.response_id)
            predicted = record.predicted_values[payload.response_id]
            entries.append(
                CombinationImpactEntry(
                    factor_id=entry.factor_id,
                    factor_name=entry.name,
                    level_id=level_id,
                    value=value,
                    predicted_mean=float(predicted),
                    effect=float(predicted - baseline),
                    rank=1,
                )
            )
        entries.sort(key=lambda item: abs(item.effect), reverse=True)
        entries = entries[: payload.top_n]
        entries = [
            entry.model_copy(update={"rank": index}) for index, entry in enumerate(entries, start=1)
        ]
        return CombinationImpactReport(
            model_version_id=model.model_version_id,
            response_id=payload.response_id,
            entries=entries,
            generated_at=utcnow(),
            note=(
                f"{payload.strategy.value} effect measured against the centre point "
                f"(baseline {baseline:.6g}); computed by re-predicting the stored model"
            ),
        )

    def _predict(
        self, model: ModelVersion, factor_values: Mapping[str, Any], response_id: str
    ) -> PredictionRecord:
        record = self.regression.predict(
            model.model_version_id,
            PredictRequest(
                factor_values=dict(factor_values),
                response_ids=[response_id],
            ),
        )
        self._assert_usable(record)
        return record

    @staticmethod
    def _assert_usable(record: PredictionRecord) -> None:
        warning: OutOfDomainWarning | None = record.out_of_domain_warning
        if warning is not None and warning.is_out_of_domain:
            raise ValidationError(
                f"impact probe is outside the fitted domain: {warning.message}"
            )


__all__ = [
    "ActualValueIndex",
    "coefficient_map",
    "intercept_map",
    "term_factor_id",
    "incomparability_reasons",
    "analyze_weight_evolution",
    "weight_delta_report",
    "analyze_update_impact",
    "recompute_constraint_violations",
    "CONSTRAINT_TOLERANCE",
    "metric_value",
    "evaluate_on_snapshot",
    "build_model_comparison",
    "CombinationImpactAnalyzer",
    "HIGHER_IS_BETTER",
]
