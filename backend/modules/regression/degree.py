"""1차 vs 2차 comparison under REV.01 §2.

Rules enforced here, and recorded on ``ModelVersion.degree_comparison``:

1. One grouped split over formulation ids (``combination_id``) is built once, so
   repeated measurements of a formulation never land on both sides.
2. Preprocessing is fitted on the train rows only, separately for each degree, and
   applied unchanged to the shared validation rows.
3. Both degrees are scored with the *same* metric on that same validation split.
4. Degree 2 is adopted only when its validation error is strictly better than degree
   1; otherwise degree 1 stays selected and the reason (with the two numbers, or the
   specific insufficiency) is recorded. No domain error threshold is invented.

When the caller requested the default degree 1, no comparison is run and the record
says so: the user's degree choice is a feature setting, not something the engine
silently overrides.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from backend.core.contracts.entities import DegreeComparison, PreprocessingConfig
from backend.core.contracts.enums import (
    AlgorithmName,
    MetricName,
    PolynomialDegreeDecision,
)
from backend.core.contracts.errors import AMREError

from .dataset import TrainingRow
from .features import FactorSpec, FeatureLayout
from .fitting import FitResult, fit_on_rows
from .metrics import MetricSet, is_better, macro, metric_set
from .splitting import GroupSplit, group_holdout


@dataclass(frozen=True)
class DegreeEvaluation:
    degree: int
    validation_error: float | None
    train_formulations: int
    validation_formulations: int
    train_rows: int
    validation_rows: int
    feature_count: int
    per_response_error: Mapping[str, float | None] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True)
class DegreeComparisonOutcome:
    comparison: DegreeComparison
    effective_degree: int
    split: GroupSplit
    evaluations: Mapping[int, DegreeEvaluation]
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.comparison.metric.value,
            "split_method": self.comparison.split_method.value,
            "formulation_key": self.comparison.formulation_key,
            "compared_degrees": list(self.comparison.compared_degrees),
            "validation_error": dict(self.comparison.validation_error),
            "selected_degree": self.comparison.selected_degree,
            "decision": self.comparison.decision.value,
            "reason": self.comparison.reason,
            "train_formulations": len(self.split.train_ids),
            "validation_formulations": len(self.split.validation_ids),
            "overlap": len(self.split.overlap),
            "evaluations": {
                str(degree): {
                    "validation_error": evaluation.validation_error,
                    "train_rows": evaluation.train_rows,
                    "validation_rows": evaluation.validation_rows,
                    "feature_count": evaluation.feature_count,
                    "per_response_error": dict(evaluation.per_response_error),
                    "note": evaluation.note,
                }
                for degree, evaluation in self.evaluations.items()
            },
        }


def evaluate_degree(
    *,
    degree: int,
    specs: Sequence[FactorSpec],
    rows: Sequence[TrainingRow],
    response_ids: Sequence[str],
    config: PreprocessingConfig,
    algorithm: AlgorithmName,
    hyperparameters: Mapping[str, object],
    metric: MetricName,
    split: GroupSplit,
    warnings: list[str],
) -> tuple[DegreeEvaluation, FitResult | None]:
    degree_config = config.model_copy(update={"polynomial_degree": degree})
    layout = FeatureLayout.build(specs, degree_config)
    train_ids = set(split.train_ids)
    validation_ids = set(split.validation_ids)
    train_rows = [row for row in rows if row.combination_id in train_ids]
    validation_rows = [row for row in rows if row.combination_id in validation_ids]
    base = {
        "degree": degree,
        "train_formulations": len({row.combination_id for row in train_rows}),
        "validation_formulations": len({row.combination_id for row in validation_rows}),
        "train_rows": len(train_rows),
        "validation_rows": len(validation_rows),
        "feature_count": len(layout.columns),
    }
    try:
        fit = fit_on_rows(
            layout,
            train_rows,
            response_ids,
            algorithm,
            hyperparameters,
            warnings=warnings,
        )
        predictions = fit.predict_rows(validation_rows)
    except AMREError as error:
        message = getattr(error, "message", str(error))
        return (
            DegreeEvaluation(
                validation_error=None,
                per_response_error={},
                note=f"{degree}차 모형을 학습할 수 없다: {message}",
                **base,
            ),
            None,
        )

    metrics: dict[str, MetricSet] = {}
    for response_id in response_ids:
        actual = [row.values[response_id] for row in validation_rows]
        predicted = predictions[response_id]
        metrics[response_id] = metric_set(
            response_id,
            actual,
            predicted,
            n_train=len(fit.rows),
            n_test=len(validation_rows),
            predictors=fit.predictors,
        )
    value = macro(metrics, metric)
    per_response = {response_id: _pick(item, metric) for response_id, item in metrics.items()}
    return (
        DegreeEvaluation(
            validation_error=value,
            per_response_error=per_response,
            **base,
        ),
        fit,
    )


def _pick(metrics: MetricSet, metric: MetricName) -> float | None:
    if metric is MetricName.RMSE:
        return metrics.rmse
    if metric is MetricName.MAE:
        return metrics.mae
    if metric is MetricName.MAPE:
        return metrics.mape
    return metrics.r2


def compare_degrees(
    *,
    specs: Sequence[FactorSpec],
    rows: Sequence[TrainingRow],
    response_ids: Sequence[str],
    config: PreprocessingConfig,
    algorithm: AlgorithmName,
    hyperparameters: Mapping[str, object],
    metric: MetricName = MetricName.RMSE,
    test_size: float = 0.2,
    seed: int | None = None,
) -> DegreeComparisonOutcome:
    ids = [row.combination_id for row in rows]
    split = group_holdout(ids, test_size, int(config.random_seed if seed is None else seed))
    warnings: list[str] = []
    evaluations: dict[int, DegreeEvaluation] = {}
    fitted: dict[int, FitResult | None] = {}
    for degree in (1, 2):
        evaluation, fit = evaluate_degree(
            degree=degree,
            specs=specs,
            rows=rows,
            response_ids=response_ids,
            config=config,
            algorithm=algorithm,
            hyperparameters=hyperparameters,
            metric=metric,
            split=split,
            warnings=warnings,
        )
        evaluations[degree] = evaluation
        fitted[degree] = fit

    first = evaluations[1].validation_error
    second = evaluations[2].validation_error
    label = metric.value.upper()
    if first is None or second is None:
        reason = _insufficient_reason(evaluations, label)
        comparison = DegreeComparison(
            metric=metric,
            validation_error={"1": first, "2": second},
            selected_degree=1,
            decision=PolynomialDegreeDecision.RETAINED,
            reason=reason,
        )
        return DegreeComparisonOutcome(comparison, 1, split, evaluations, tuple(warnings))

    if is_better(metric, second, first):
        reason = (
            f"2차항이 동일 검증 분할의 {label}를 줄였다 "
            f"(1차={first:.6g}, 2차={second:.6g})"
        )
        comparison = DegreeComparison(
            metric=metric,
            validation_error={"1": first, "2": second},
            selected_degree=2,
            decision=PolynomialDegreeDecision.ADOPTED,
            reason=reason,
        )
        return DegreeComparisonOutcome(comparison, 2, split, evaluations, tuple(warnings))

    reason = (
        f"2차항이 검증 {label}를 줄이지 못해 1차항을 유지했다 "
        f"(1차={first:.6g}, 2차={second:.6g})"
    )
    comparison = DegreeComparison(
        metric=metric,
        validation_error={"1": first, "2": second},
        selected_degree=1,
        decision=PolynomialDegreeDecision.RETAINED,
        reason=reason,
    )
    return DegreeComparisonOutcome(comparison, 1, split, evaluations, tuple(warnings))


def _insufficient_reason(
    evaluations: Mapping[int, DegreeEvaluation], label: str
) -> str:
    notes = [
        evaluation.note
        for degree, evaluation in sorted(evaluations.items())
        if evaluation.note
    ]
    if notes:
        return "검증 오차를 같은 조건에서 계산할 수 없어 1차항을 유지했다: " + " / ".join(notes)
    return (
        f"검증 {label}를 계산할 수 없어 1차항을 유지했다 "
        "(검증 배합이 부족하거나 2차 모형을 식별할 수 없다)"
    )


def default_degree_comparison(
    *, reason: str, metric: MetricName = MetricName.RMSE
) -> DegreeComparison:
    """Record for a degree-1 request where no comparison was requested."""

    return DegreeComparison(
        metric=metric,
        validation_error={},
        selected_degree=1,
        decision=PolynomialDegreeDecision.RETAINED,
        reason=reason,
    )


__all__ = [
    "DegreeEvaluation",
    "DegreeComparisonOutcome",
    "evaluate_degree",
    "compare_degrees",
    "default_degree_comparison",
]
