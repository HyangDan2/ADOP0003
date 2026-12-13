"""Explainability reports (WO-0002 R06).

The frozen ``ModelVersion`` record stores standardized coefficients plus the scaling
statistics, which is enough to reconstruct raw coefficients, per-term contributions,
residuals and factor effects without changing any contract shape:

* :func:`coefficient_analysis` — raw vs standardized coefficients and intercepts.
* :func:`residual_analysis` — residual summary, Durbin-Watson, worst formulations.
* :func:`factor_impact` — main effect of each factor over its range/levels plus the
  interaction terms that contributed.
* :func:`explain_prediction` — per-term contribution of one stored prediction, raw vs
  delivered value and every sum-100 adjustment.

Nothing here claims causality: these are statistical associations on the fitted design.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.core.contracts.entities import ModelVersion, PredictionRecord
from backend.core.contracts.enums import FactorType
from backend.core.contracts.errors import ArtifactUnavailableError

from .constraints import Adjustment, group_members
from .features import FittedPreprocessor
from .metrics import ResidualSummary


# ---------------------------------------------------------------------------
# Prediction reuse
# ---------------------------------------------------------------------------


def model_predictions(
    model: ModelVersion, preprocessor: FittedPreprocessor, factor_values: Mapping[str, Any]
) -> dict[str, float]:
    if model.coefficients is None:
        raise ArtifactUnavailableError("model has no coefficients")
    vector = preprocessor.transform_one(factor_values)
    index = preprocessor.column_index
    predictions: dict[str, float] = {}
    for response in model.response_schema:
        total = float(model.coefficients.intercept.get(response.response_id, 0.0))
        for term in model.coefficients.terms:
            if term.response_id != response.response_id:
                continue
            position = index.get(term.term)
            if position is None:
                raise ArtifactUnavailableError(
                    f"coefficient term {term.term!r} is not part of the model design"
                )
            total += term.coefficient * float(vector[position])
        predictions[response.response_id] = total
    return predictions


def model_prediction_matrix(
    model: ModelVersion,
    preprocessor: FittedPreprocessor,
    factor_values: Sequence[Mapping[str, Any]],
) -> dict[str, np.ndarray]:
    if model.coefficients is None:
        raise ArtifactUnavailableError("model has no coefficients")
    design = preprocessor.transform_rows(factor_values)
    index = preprocessor.column_index
    result: dict[str, np.ndarray] = {}
    for response in model.response_schema:
        total = np.full(design.shape[0], float(model.coefficients.intercept.get(response.response_id, 0.0)))
        for term in model.coefficients.terms:
            if term.response_id != response.response_id:
                continue
            position = index.get(term.term)
            if position is None:
                raise ArtifactUnavailableError(
                    f"coefficient term {term.term!r} is not part of the model design"
                )
            total = total + term.coefficient * design[:, position]
        result[response.response_id] = total
    return result


# ---------------------------------------------------------------------------
# Coefficients
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CoefficientEntry:
    term: str
    response_id: str
    raw: float
    standardized: float | None
    std_error: float | None


@dataclass(frozen=True)
class ResponseCoefficientAnalysis:
    response_id: str
    intercept_standardized: float
    intercept_raw: float
    entries: tuple[CoefficientEntry, ...]


@dataclass(frozen=True)
class CoefficientAnalysis:
    model_version_id: str
    standardize: bool
    responses: tuple[ResponseCoefficientAnalysis, ...]


def coefficient_analysis(model: ModelVersion) -> CoefficientAnalysis:
    if model.coefficients is None:
        raise ArtifactUnavailableError("model has no coefficients")
    stats = {stat.column: stat for stat in model.feature_stats}
    standardize = bool(model.preprocessing_config.standardize)
    by_response: dict[str, list[CoefficientEntry]] = {
        entry.response_id: [] for entry in model.response_schema
    }
    raw_offsets: dict[str, float] = {entry.response_id: 0.0 for entry in model.response_schema}
    for term in model.coefficients.terms:
        stat = stats.get(term.term)
        scale = stat.std if stat is not None and abs(stat.std) > 1e-12 else 1.0
        raw = term.coefficient / scale if standardize else term.coefficient
        by_response.setdefault(term.response_id, []).append(
            CoefficientEntry(
                term=term.term,
                response_id=term.response_id,
                raw=raw,
                standardized=term.coefficient if standardize else None,
                std_error=term.std_error,
            )
        )
        if standardize and stat is not None:
            raw_offsets[term.response_id] = raw_offsets.get(term.response_id, 0.0) + raw * stat.mean
    responses: list[ResponseCoefficientAnalysis] = []
    for entry in model.response_schema:
        intercept = float(model.coefficients.intercept.get(entry.response_id, 0.0))
        responses.append(
            ResponseCoefficientAnalysis(
                response_id=entry.response_id,
                intercept_standardized=intercept,
                intercept_raw=intercept - raw_offsets.get(entry.response_id, 0.0),
                entries=tuple(by_response.get(entry.response_id, [])),
            )
        )
    return CoefficientAnalysis(
        model_version_id=model.model_version_id,
        standardize=standardize,
        responses=tuple(responses),
    )


# ---------------------------------------------------------------------------
# Residuals
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResidualPoint:
    combination_id: str
    actual: float
    predicted: float
    residual: float


@dataclass(frozen=True)
class ResponseResiduals:
    response_id: str
    summary: ResidualSummary
    worst: tuple[ResidualPoint, ...] = ()


@dataclass(frozen=True)
class ResidualAnalysis:
    model_version_id: str
    responses: tuple[ResponseResiduals, ...]


def residual_analysis(
    model: ModelVersion,
    preprocessor: FittedPreprocessor,
    rows: Sequence[Any],
    response_ids: Sequence[str] | None = None,
    *,
    worst: int = 5,
) -> ResidualAnalysis:
    wanted = list(response_ids) if response_ids else [entry.response_id for entry in model.response_schema]
    if not rows:
        raise ValueError("residual analysis needs at least one row")
    predictions = model_prediction_matrix(
        model, preprocessor, [row.factor_values for row in rows]
    )
    reports: list[ResponseResiduals] = []
    for response_id in wanted:
        actual = np.asarray([row.values[response_id] for row in rows], dtype=float)
        predicted = predictions[response_id]
        summary = ResidualSummary.from_arrays(response_id, actual, predicted)
        points = [
            ResidualPoint(
                combination_id=row.combination_id,
                actual=float(actual[index]),
                predicted=float(predicted[index]),
                residual=float(actual[index] - predicted[index]),
            )
            for index, row in enumerate(rows)
        ]
        points.sort(key=lambda point: abs(point.residual), reverse=True)
        reports.append(
            ResponseResiduals(
                response_id=response_id,
                summary=summary,
                worst=tuple(points[: max(1, worst)]),
            )
        )
    return ResidualAnalysis(model_version_id=model.model_version_id, responses=tuple(reports))


# ---------------------------------------------------------------------------
# Factor impact
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectPoint:
    value: float | None
    label: str
    predicted: float


@dataclass(frozen=True)
class FactorEffect:
    factor_id: str
    name: str
    display_name: str
    kind: str
    baseline_value: float | str | None
    effect: float
    points: tuple[EffectPoint, ...]


@dataclass(frozen=True)
class InteractionContribution:
    term: str
    raw_coefficient: float
    standardized_coefficient: float
    contribution_at_baseline: float


@dataclass(frozen=True)
class FactorImpactReport:
    model_version_id: str
    response_id: str
    baseline_prediction: float
    factors: tuple[FactorEffect, ...]
    interactions: tuple[InteractionContribution, ...]
    note: str = "statistical association on the fitted design, not physical causation"


def _baseline_values(
    model: ModelVersion, preprocessor: FittedPreprocessor
) -> tuple[dict[str, Any], dict[str, float]]:
    stats = {stat.column: stat for stat in model.feature_stats}
    baseline: dict[str, Any] = {}
    numeric: dict[str, float] = {}
    for entry in model.feature_schema:
        if entry.factor_type is FactorType.CATEGORICAL:
            level = entry.levels[0] if entry.levels else None
            baseline[entry.factor_id] = level.level_id if level else None
        else:
            stat = stats.get(entry.name)
            if stat is not None:
                value = stat.mean
            elif entry.range is not None:
                value = (entry.range.min + entry.range.max) / 2.0
            else:  # pragma: no cover - continuous factors always have a range
                value = 0.0
            numeric[entry.name] = float(value)
            baseline[entry.factor_id] = float(value)
    return baseline, numeric


def factor_impact(
    model: ModelVersion, preprocessor: FittedPreprocessor, response_id: str
) -> FactorImpactReport:
    if response_id not in {entry.response_id for entry in model.response_schema}:
        raise ArtifactUnavailableError(f"model does not predict response {response_id}")
    baseline, _numeric = _baseline_values(model, preprocessor)
    baseline_prediction = model_predictions(model, preprocessor, baseline)[response_id]
    stats = {stat.column: stat for stat in model.feature_stats}
    effects: list[FactorEffect] = []
    for entry in model.feature_schema:
        points: list[EffectPoint] = []
        baseline_value = baseline.get(entry.factor_id)
        if entry.factor_type is FactorType.CATEGORICAL:
            for level in entry.levels:
                values = dict(baseline)
                values[entry.factor_id] = level.level_id
                predicted = model_predictions(model, preprocessor, values)[response_id]
                points.append(
                    EffectPoint(value=None, label=level.label, predicted=float(predicted))
                )
        else:
            candidates: list[float] = []
            stat = stats.get(entry.name)
            if entry.range is not None:
                candidates = [entry.range.min, (entry.range.min + entry.range.max) / 2.0, entry.range.max]
            elif stat is not None and stat.min_value is not None and stat.max_value is not None:
                candidates = [stat.min_value, (stat.min_value + stat.max_value) / 2.0, stat.max_value]
            if not candidates and stat is not None:
                candidates = [stat.mean]
            for value in dict.fromkeys(candidates):
                values = dict(baseline)
                values[entry.factor_id] = float(value)
                predicted = model_predictions(model, preprocessor, values)[response_id]
                points.append(
                    EffectPoint(value=float(value), label=f"{value:g}", predicted=float(predicted))
                )
        magnitudes = [point.predicted for point in points]
        effect = (max(magnitudes) - min(magnitudes)) if magnitudes else 0.0
        effects.append(
            FactorEffect(
                factor_id=entry.factor_id,
                name=entry.name,
                display_name=entry.display_name,
                kind=entry.factor_type.value,
                baseline_value=baseline_value,
                effect=float(effect),
                points=tuple(points),
            )
        )
    effects.sort(key=lambda item: item.effect, reverse=True)
    interactions: list[InteractionContribution] = []
    if model.coefficients is not None:
        vector = preprocessor.transform_one(baseline)
        index = preprocessor.column_index
        for rule in preprocessor.interaction_rules():
            scale = 1.0
            if model.preprocessing_config.standardize:
                stat = stats.get(rule.name)
                if stat is not None and abs(stat.std) > 1e-12:
                    scale = stat.std
            for term in model.coefficients.terms:
                if term.term == rule.name and term.response_id == response_id:
                    position = index.get(term.term)
                    contribution = (
                        term.coefficient * float(vector[position]) if position is not None else 0.0
                    )
                    interactions.append(
                        InteractionContribution(
                            term=term.term,
                            raw_coefficient=term.coefficient / scale if scale else term.coefficient,
                            standardized_coefficient=term.coefficient,
                            contribution_at_baseline=float(contribution),
                        )
                    )
    return FactorImpactReport(
        model_version_id=model.model_version_id,
        response_id=response_id,
        baseline_prediction=float(baseline_prediction),
        factors=tuple(effects),
        interactions=tuple(interactions),
    )


# ---------------------------------------------------------------------------
# Prediction explanation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TermContribution:
    term: str
    coefficient: float
    standardized_value: float
    contribution: float


@dataclass(frozen=True)
class ResponseExplanation:
    response_id: str
    intercept: float
    terms: tuple[TermContribution, ...]
    raw_prediction: float
    delivered_prediction: float


@dataclass(frozen=True)
class SumAdjustment:
    response_id: str
    group_id: str
    raw_value: float
    delivered_value: float


@dataclass(frozen=True)
class PredictionExplanation:
    prediction_id: str
    model_version_id: str
    responses: tuple[ResponseExplanation, ...]
    out_of_domain_factors: tuple[str, ...]
    adjustments: tuple[SumAdjustment, ...]
    group_sums: Mapping[str, float]
    constraint_summary: tuple[str, ...] = ()


def explain_prediction(
    model: ModelVersion,
    preprocessor: FittedPreprocessor,
    record: PredictionRecord,
    adjustments: Sequence[Adjustment] = (),
) -> PredictionExplanation:
    if model.coefficients is None:
        raise ArtifactUnavailableError("model has no coefficients")
    vector = preprocessor.transform_one(record.input_values)
    index = preprocessor.column_index
    explanations: list[ResponseExplanation] = []
    for response in model.response_schema:
        intercept = float(model.coefficients.intercept.get(response.response_id, 0.0))
        terms: list[TermContribution] = []
        total = intercept
        for term in model.coefficients.terms:
            if term.response_id != response.response_id:
                continue
            position = index.get(term.term)
            if position is None:
                continue
            contribution = term.coefficient * float(vector[position])
            total += contribution
            terms.append(
                TermContribution(
                    term=term.term,
                    coefficient=term.coefficient,
                    standardized_value=float(vector[position]),
                    contribution=float(contribution),
                )
            )
        delivered = float(
            record.predicted_values.get(response.response_id, total)
        )
        explanations.append(
            ResponseExplanation(
                response_id=response.response_id,
                intercept=intercept,
                terms=tuple(terms),
                raw_prediction=float(total),
                delivered_prediction=delivered,
            )
        )
    adjustments_out = tuple(
        SumAdjustment(
            response_id=item.response_id,
            group_id=item.group_id,
            raw_value=item.raw_value,
            delivered_value=item.adjusted_value,
        )
        for item in adjustments
    )
    groups = group_members(model.response_schema)
    group_sums: dict[str, float] = {}
    for group_id, members in groups.items():
        if any(member.response_id not in record.predicted_values for member in members):
            continue
        group_sums[group_id] = float(
            sum(record.predicted_values[member.response_id] for member in members)
        )
    summary = tuple(
        violation.message for violation in record.constraint_violation
    )
    warning = record.out_of_domain_warning
    return PredictionExplanation(
        prediction_id=record.prediction_id,
        model_version_id=record.model_version_id,
        responses=tuple(explanations),
        out_of_domain_factors=tuple(warning.factor_ids) if warning else (),
        adjustments=adjustments_out,
        group_sums=group_sums,
        constraint_summary=summary,
    )


__all__ = [
    "CoefficientEntry",
    "ResponseCoefficientAnalysis",
    "CoefficientAnalysis",
    "ResidualPoint",
    "ResponseResiduals",
    "ResidualAnalysis",
    "EffectPoint",
    "FactorEffect",
    "InteractionContribution",
    "FactorImpactReport",
    "TermContribution",
    "ResponseExplanation",
    "SumAdjustment",
    "PredictionExplanation",
    "model_predictions",
    "model_prediction_matrix",
    "coefficient_analysis",
    "residual_analysis",
    "factor_impact",
    "explain_prediction",
]
