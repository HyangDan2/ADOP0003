"""Reference implementation of WO-0002 (RegressionEngineProtocol).

Deterministic least-squares reference model over the frozen feature schema. It is
a *mock*: it proves the contract, the preprocessing metadata and the prediction
provenance rules, not production modelling. No network, no LLM, no external CDN —
only numpy.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from backend.core.contracts.dto import (
    BatchPredictRequest,
    BatchPredictionResult,
    EvaluateModelRequest,
    EvaluationReport,
    FeatureImportanceEntry,
    FeatureImportanceReport,
    FitModelRequest,
    ModelArtifact,
    ModelDeserializeRequest,
    Page,
    PredictRequest,
    PredictionValidationResult,
    SnapshotCreateRequest,
)
from backend.core.contracts.entities import (
    CoefficientTerm,
    Combination,
    ConstraintViolation,
    EvaluationMetrics,
    Factor,
    FeatureSchemaEntry,
    FeatureStat,
    FoldScore,
    Measurement,
    ModelCoefficients,
    ModelVersion,
    OutOfDomainWarning,
    PreprocessingConfig,
    PredictionRecord,
    Response,
    ResponseMetrics,
    ResponseSchemaEntry,
)
from backend.core.contracts.enums import (
    ConstraintType,
    DataValueType,
    FactorType,
    ImportanceMethod,
    ModelLifecycleStatus,
)
from backend.core.contracts.errors import (
    ArtifactUnavailableError,
    InsufficientDataError,
    ModelNotActiveError,
    NotFoundError,
    OutOfDomainError,
    ValidationError,
    not_found,
)
from backend.core.contracts.ids import content_hash, new_id
from backend.core.contracts.protocols import DataEngineProtocol
from backend.core.contracts.version import CONTRACT_VERSION

from .store import Store

SUM_TOLERANCE = 1e-6
PREDICTABLE_STATUSES = {
    ModelLifecycleStatus.CANDIDATE,
    ModelLifecycleStatus.VALIDATED,
    ModelLifecycleStatus.ACTIVE,
}
ARTIFACT_SERIALIZER_VERSION = "amre-mock-artifact/1"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def interaction_columns(
    schema: Sequence[FeatureSchemaEntry],
) -> list[tuple[str, str, str]]:
    """Pairwise interaction terms between continuous factors (WO-0002 R01).

    Returns ``(column, first_factor, second_factor)`` in schema order so training
    and prediction build exactly the same design columns.
    """

    continuous = [entry.name for entry in schema if entry.factor_type is FactorType.CONTINUOUS]
    return [
        (f"{first}*{second}", first, second)
        for index, first in enumerate(continuous)
        for second in continuous[index + 1 :]
    ]


@dataclass(frozen=True)
class DatasetView:
    factors: list[Factor]
    responses: list[Response]
    combinations: list[Combination]
    measurements: list[Measurement]


@dataclass
class Encoded:
    matrix: np.ndarray
    warnings: list[str]
    out_of_domain_factors: set[str]
    max_relative_distance: float


class MockRegressionEngine:
    """WO-0002 reference implementation."""

    def __init__(self, store: Store, data: DataEngineProtocol) -> None:
        self.store = store
        self.data = data
        self.artifact_dir = Path(
            os.environ.get("AMRE_ARTIFACT_DIR", str(Path.cwd() / "var" / "artifacts"))
        )

    # ------------------------------------------------------------------
    # dataset access
    # ------------------------------------------------------------------
    def _view(self, project_id: str, snapshot_id: str | None = None) -> DatasetView:
        if snapshot_id is None:
            return DatasetView(
                factors=self.data.list_factors(project_id),
                responses=self.data.list_responses(project_id),
                combinations=self.store.combinations_of(project_id),
                measurements=self.store.measurements_of(project_id),
            )
        snapshot = self.store.snapshots.get(snapshot_id)
        if snapshot is None:
            raise not_found("snapshot", snapshot_id)
        if snapshot.project_id != project_id:
            raise ValidationError("snapshot belongs to another project")
        document = self.store.snapshot_payloads.get(snapshot_id)
        if document is None:
            raise NotFoundError("snapshot payload is no longer available")
        return DatasetView(
            factors=[Factor.model_validate(item) for item in document["factors"]],
            responses=[Response.model_validate(item) for item in document["responses"]],
            combinations=[Combination.model_validate(item) for item in document["combinations"]],
            measurements=[Measurement.model_validate(item) for item in document["measurements"]],
        )

    @staticmethod
    def _training_rows(
        view: DatasetView, response_ids: Sequence[str]
    ) -> tuple[list[Combination], list[list[float]], dict[str, np.ndarray]]:
        by_combo: dict[str, dict[str, Measurement]] = {}
        for measurement in view.measurements:
            if measurement.value_type is not DataValueType.ACTUAL:
                continue
            by_combo.setdefault(measurement.combination_id, {})[measurement.response_id] = measurement
        combos: list[Combination] = []
        values: list[list[float]] = []
        targets: dict[str, list[float]] = {rid: [] for rid in response_ids}
        for combo in view.combinations:
            if combo.exclusion_status.value != "included":
                continue
            found = by_combo.get(combo.combination_id, {})
            if any(rid not in found for rid in response_ids):
                continue
            effective = [found[rid].effective_value for rid in response_ids]
            if any(value is None for value in effective):
                continue
            combos.append(combo)
            values.append([float(v) for v in effective])
            for rid, value in zip(response_ids, effective):
                targets[rid].append(float(value))
        matrix = {rid: np.asarray(values, dtype=float) for rid, values in targets.items()}
        return combos, values, matrix

    # ------------------------------------------------------------------
    # feature encoding
    # ------------------------------------------------------------------
    def _feature_layout(
        self, factors: list[Factor], preprocessing: PreprocessingConfig
    ) -> tuple[list[FeatureSchemaEntry], list[str], list[tuple[str, Factor]]]:
        schema: list[FeatureSchemaEntry] = []
        columns: list[str] = []
        origins: list[tuple[str, Factor]] = []
        for factor in factors:
            factor_columns: list[str] = []
            if factor.factor_type is FactorType.CATEGORICAL:
                for level in factor.levels:
                    column = f"{factor.name}={level.label}"
                    factor_columns.append(column)
                    origins.append((column, factor))
            else:
                factor_columns.append(factor.name)
                origins.append((factor.name, factor))
                if preprocessing.polynomial_degree >= 2:
                    for degree in range(2, preprocessing.polynomial_degree + 1):
                        column = f"{factor.name}^{degree}"
                        factor_columns.append(column)
                        origins.append((column, factor))
            columns.extend(factor_columns)
            schema.append(
                FeatureSchemaEntry(
                    factor_id=factor.factor_id,
                    name=factor.name,
                    display_name=factor.display_name,
                    factor_type=factor.factor_type,
                    unit=factor.unit,
                    levels=factor.levels,
                    range=factor.range,
                    columns=factor_columns,
                )
            )
        if preprocessing.include_interactions:
            factor_by_name = {factor.name: factor for factor in factors}
            for column, first, _ in interaction_columns(schema):
                columns.append(column)
                origins.append((column, factor_by_name[first]))
        return schema, columns, origins

    @staticmethod
    def _raw_row(combo: Combination, schema: list[FeatureSchemaEntry]) -> dict[str, float]:
        row: dict[str, float] = {}
        for entry in schema:
            value = combo.factor_values.get(entry.factor_id)
            if entry.factor_type is FactorType.CATEGORICAL:
                for level in entry.levels:
                    column = f"{entry.name}={level.label}"
                    if value == level.level_id:
                        row[column] = 1.0
                for column in entry.columns:
                    row.setdefault(column, 0.0)
            else:
                number = float(value) if isinstance(value, (int, float)) else 0.0
                row[entry.name] = number
                for column in entry.columns:
                    if column.startswith(f"{entry.name}^"):
                        degree = int(column.rsplit("^", 1)[1])
                        row[column] = number**degree
        for column, first, second in interaction_columns(schema):
            row[column] = row.get(first, 0.0) * row.get(second, 0.0)
        return row

    @staticmethod
    def _fit_stats(matrix: np.ndarray, columns: list[str]) -> list[FeatureStat]:
        stats: list[FeatureStat] = []
        for index, column in enumerate(columns):
            values = matrix[:, index]
            mean = float(np.mean(values)) if len(values) else 0.0
            std = float(np.std(values)) if len(values) else 1.0
            stats.append(
                FeatureStat(
                    column=column,
                    mean=mean,
                    std=std if std > 1e-12 else 1.0,
                    min_value=float(np.min(values)) if len(values) else None,
                    max_value=float(np.max(values)) if len(values) else None,
                )
            )
        return stats

    @staticmethod
    def _standardize(matrix: np.ndarray, stats: list[FeatureStat]) -> np.ndarray:
        scaled = matrix.copy()
        for index, stat in enumerate(stats):
            scaled[:, index] = (matrix[:, index] - stat.mean) / (stat.std or 1.0)
        return scaled

    # ------------------------------------------------------------------
    # fit
    # ------------------------------------------------------------------
    def fit_model(self, project_id: str, payload: FitModelRequest) -> ModelVersion:
        self.data.get_project(project_id)
        view = self._view(project_id, payload.snapshot_id)
        response_by_id = {r.response_id: r for r in view.responses}
        missing = [rid for rid in payload.response_ids if rid not in response_by_id]
        if missing:
            raise ValidationError(f"unknown response_ids: {missing}")
        responses = [response_by_id[rid] for rid in payload.response_ids]
        if not view.factors:
            raise ValidationError("project has no factors to fit")

        combos, _, targets = self._training_rows(view, payload.response_ids)
        if len(combos) < 4:
            raise InsufficientDataError(
                "at least 4 complete ACTUAL rows are required to fit a model",
                details=[],
            )
        preprocessing = PreprocessingConfig(
            encoder=payload.preprocessing.encoder,
            missing_policy=payload.preprocessing.missing_policy,
            standardize=payload.preprocessing.standardize,
            polynomial_degree=payload.preprocessing.polynomial_degree,
            include_interactions=payload.preprocessing.include_interactions,
            random_seed=payload.preprocessing.random_seed,
        )
        schema, columns, origins = self._feature_layout(view.factors, preprocessing)
        if len(combos) < len(columns) + 2:
            raise InsufficientDataError(
                f"{len(combos)} complete rows are not enough for {len(columns)} features"
            )

        raw = np.asarray(
            [[self._raw_row(combo, schema)[column] for column in columns] for combo in combos],
            dtype=float,
        )
        stats = self._fit_stats(raw, columns)
        design = self._standardize(raw, stats)
        design = np.column_stack([np.ones(len(design)), design])

        rng = np.random.default_rng(payload.preprocessing.random_seed)
        indices = np.arange(len(combos))
        rng.shuffle(indices)
        test_count = max(1, int(round(len(combos) * payload.test_size)))
        test_idx = indices[:test_count]
        train_idx = indices[test_count:]
        if len(train_idx) < 2:
            raise InsufficientDataError("not enough rows remain after the test split")

        coefficients: list[CoefficientTerm] = []
        intercepts: dict[str, float] = {}
        response_metrics: dict[str, ResponseMetrics] = {}
        for response in responses:
            y = targets[response.response_id]
            beta, *_ = np.linalg.lstsq(design[train_idx], y[train_idx], rcond=None)
            intercepts[response.response_id] = float(beta[0])
            for column, value in zip(columns, beta[1:]):
                coefficients.append(
                    CoefficientTerm(
                        term=column,
                        response_id=response.response_id,
                        coefficient=float(value),
                    )
                )
            predictions = design[test_idx] @ beta
            response_metrics[response.response_id] = self._metrics(
                y[test_idx], predictions, len(train_idx), len(test_idx), response.response_id
            )

        fold_scores: list[FoldScore] = []
        cv_folds = payload.cv_folds
        cv_r2: list[float] = []
        cv_rmse: list[float] = []
        if cv_folds and cv_folds >= 2 and len(combos) >= cv_folds * 2:
            split = np.array_split(indices, cv_folds)
            for fold_index, fold in enumerate(split):
                mask = np.ones(len(combos), dtype=bool)
                mask[fold] = False
                fold_r2: list[float] = []
                fold_rmse: list[float] = []
                for response in responses:
                    y = targets[response.response_id]
                    beta, *_ = np.linalg.lstsq(design[mask], y[mask], rcond=None)
                    pred = design[fold] @ beta
                    score = self._metrics(y[fold], pred, int(mask.sum()), len(fold), response.response_id)
                    if score.r2 is not None:
                        fold_r2.append(score.r2)
                    fold_rmse.append(score.rmse)
                mean_r2 = float(np.mean(fold_r2)) if fold_r2 else None
                mean_rmse = float(np.mean(fold_rmse)) if fold_rmse else 0.0
                if mean_r2 is not None:
                    cv_r2.append(mean_r2)
                cv_rmse.append(mean_rmse)
                fold_scores.append(
                    FoldScore(
                        fold=fold_index,
                        train_size=int(mask.sum()),
                        test_size=len(fold),
                        r2=mean_r2,
                        rmse=mean_rmse,
                    )
                )

        r2_values = [m.r2 for m in response_metrics.values() if m.r2 is not None]
        now = utcnow()
        metrics = EvaluationMetrics(
            response_metrics=response_metrics,
            r2_macro=float(np.mean(r2_values)) if r2_values else None,
            rmse_macro=float(np.mean([m.rmse for m in response_metrics.values()])),
            cv_folds=cv_folds if fold_scores else None,
            cv_r2_mean=float(np.mean(cv_r2)) if cv_r2 else None,
            cv_rmse_mean=float(np.mean(cv_rmse)) if cv_rmse else None,
            fold_scores=fold_scores,
            evaluated_at=now,
            snapshot_id=payload.snapshot_id,
        )

        snapshot_id = payload.snapshot_id
        if snapshot_id is None:
            snapshot = self.data.create_snapshot(
                project_id,
                SnapshotCreateRequest(label=f"fit {now.isoformat(timespec='seconds')}"),
            )
            snapshot_id = snapshot.snapshot_id

        if payload.parent_model_version_id:
            parent = self.store.models.get(payload.parent_model_version_id)
            if parent is None:
                raise not_found("model_version", payload.parent_model_version_id)
            if parent.project_id != project_id:
                raise ValidationError("parent model belongs to another project")

        version_label = self._next_version_label(project_id)
        model_id = new_id("mdl")
        model = ModelVersion(
            model_version_id=model_id,
            project_id=project_id,
            version_label=version_label,
            status=ModelLifecycleStatus.CANDIDATE,
            parent_model_version_id=payload.parent_model_version_id,
            snapshot_id=snapshot_id,
            algorithm=payload.algorithm,
            hyperparameters=payload.hyperparameters,
            feature_schema=schema,
            response_schema=[self._response_entry(response) for response in responses],
            preprocessing_config=preprocessing,
            # The 1차/2차 comparison (REV.01 §2) is produced by the integrated engine;
            # this reference mock keeps the requested degree and records no comparison.
            degree_comparison=None,
            feature_stats=stats,
            coefficients=ModelCoefficients(
                intercept=intercepts, terms=coefficients, computed_at=now
            ),
            evaluation_metrics=metrics,
            artifact_path=None,
            trained_at=now,
            created_at=now,
            updated_at=now,
        )
        artifact_path = self._persist_artifact(model, origins)
        model = model.model_copy(update={"artifact_path": artifact_path})
        with self.store.lock:
            self.store.models[model_id] = model
        return model

    @staticmethod
    def _response_entry(response: Response) -> ResponseSchemaEntry:
        return ResponseSchemaEntry(
            response_id=response.response_id,
            name=response.name,
            display_name=response.display_name,
            unit=response.unit,
            constraint_type=response.constraint_type,
            min_value=response.min_value,
            max_value=response.max_value,
            group_id=response.group_id,
        )

    @staticmethod
    def _metrics(
        y_true: np.ndarray, y_pred: np.ndarray, n_train: int, n_test: int, response_id: str
    ) -> ResponseMetrics:
        y_true = np.asarray(y_true, dtype=float)
        y_pred = np.asarray(y_pred, dtype=float)
        residual = y_true - y_pred
        rmse = float(np.sqrt(np.mean(residual**2))) if len(residual) else 0.0
        mae = float(np.mean(np.abs(residual))) if len(residual) else 0.0
        ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2)) if len(y_true) else 0.0
        ss_res = float(np.sum(residual**2)) if len(residual) else 0.0
        r2 = None if ss_tot <= 1e-12 else 1.0 - ss_res / ss_tot
        nonzero = np.abs(y_true) > 1e-12
        mape = (
            float(np.mean(np.abs(residual[nonzero] / y_true[nonzero])) * 100.0)
            if np.any(nonzero)
            else None
        )
        return ResponseMetrics(
            response_id=response_id,
            r2=r2,
            rmse=rmse,
            mae=mae,
            mape=mape,
            n_train=n_train,
            n_test=n_test,
        )

    def _next_version_label(self, project_id: str) -> str:
        numbers = []
        for model in self.store.models.values():
            if model.project_id == project_id and model.version_label.startswith("v"):
                try:
                    numbers.append(int(model.version_label[1:]))
                except ValueError:
                    continue
        return f"v{max(numbers, default=0) + 1}"

    # ------------------------------------------------------------------
    # prediction
    # ------------------------------------------------------------------
    def _get_model(self, model_version_id: str) -> ModelVersion:
        model = self.store.models.get(model_version_id)
        if model is None:
            raise not_found("model_version", model_version_id)
        return model

    def _encode(self, model: ModelVersion, factor_values: dict[str, Any]) -> Encoded:
        row: dict[str, float] = {}
        warnings: list[str] = []
        ood: set[str] = set()
        max_distance = 0.0
        stats_by_column = {stat.column: stat for stat in model.feature_stats}
        stats: list[FeatureStat] = []
        columns: list[str] = []
        for entry in model.feature_schema:
            if entry.factor_id not in factor_values:
                raise ValidationError(f"missing factor value for {entry.name}")
            value = factor_values[entry.factor_id]
            if entry.factor_type is FactorType.CATEGORICAL:
                level_ids = {level.level_id for level in entry.levels}
                if not isinstance(value, str) or value not in level_ids:
                    raise OutOfDomainError(
                        f"{entry.name}={value!r} is not a known level of this model"
                    )
                for level in entry.levels:
                    column = f"{entry.name}={level.label}"
                    row[column] = 1.0 if value == level.level_id else 0.0
                    columns.append(column)
                    stats.append(stats_by_column[column])
            else:
                try:
                    number = float(value)
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"{entry.name} must be numeric") from exc
                if entry.range is not None:
                    span = entry.range.max - entry.range.min
                    if number < entry.range.min or number > entry.range.max:
                        distance = (
                            max(entry.range.min - number, number - entry.range.max) / span
                            if span > 0
                            else 0.0
                        )
                        max_distance = max(max_distance, distance)
                        ood.add(entry.factor_id)
                        warnings.append(
                            f"{entry.name}={number} is outside [{entry.range.min}, {entry.range.max}]"
                        )
                for column in entry.columns:
                    if column.startswith(f"{entry.name}^"):
                        degree = int(column.rsplit("^", 1)[1])
                        row[column] = number**degree
                    else:
                        row[column] = number
                    columns.append(column)
                    stats.append(stats_by_column[column])
        if model.preprocessing_config.include_interactions:
            for column, first, second in interaction_columns(model.feature_schema):
                row[column] = row[first] * row[second]
                columns.append(column)
                stats.append(stats_by_column[column])

        raw = np.asarray([[row[column] for column in columns]], dtype=float)
        scaled = self._standardize(raw, stats)
        return Encoded(
            matrix=np.column_stack([np.ones(1), scaled]),
            warnings=warnings,
            out_of_domain_factors=ood,
            max_relative_distance=max_distance,
        )

    def _predict_values(
        self, model: ModelVersion, factor_values: dict[str, Any], response_ids: Sequence[str] | None
    ) -> tuple[dict[str, float], OutOfDomainWarning | None, list[ConstraintViolation]]:
        if model.status not in PREDICTABLE_STATUSES:
            raise ModelNotActiveError(f"model status {model.status.value} cannot predict")
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        wanted = set(response_ids) if response_ids else {e.response_id for e in model.response_schema}
        unknown = wanted - {e.response_id for e in model.response_schema}
        if unknown:
            raise ValidationError(f"model does not predict responses: {sorted(unknown)}")
        encoded = self._encode(model, factor_values)
        by_response: dict[str, float] = {}
        for response in model.response_schema:
            if response.response_id not in wanted:
                continue
            intercept = model.coefficients.intercept.get(response.response_id, 0.0)
            total = intercept
            for term in model.coefficients.terms:
                if term.response_id != response.response_id:
                    continue
                index = self._term_index(model, term.term)
                total += term.coefficient * float(encoded.matrix[0, index])
            by_response[response.response_id] = float(total)

        violations: list[ConstraintViolation] = []
        response_by_id = {e.response_id: e for e in model.response_schema}
        for rid, value in by_response.items():
            entry = response_by_id[rid]
            if entry.min_value is not None and value < entry.min_value - SUM_TOLERANCE:
                violations.append(
                    ConstraintViolation(
                        response_id=rid,
                        constraint_type=entry.constraint_type,
                        message=f"{entry.display_name}={value:.4f} is below {entry.min_value}",
                        value=value,
                        min_value=entry.min_value,
                        max_value=entry.max_value,
                        group_id=entry.group_id,
                    )
                )
            if entry.max_value is not None and value > entry.max_value + SUM_TOLERANCE:
                violations.append(
                    ConstraintViolation(
                        response_id=rid,
                        constraint_type=entry.constraint_type,
                        message=f"{entry.display_name}={value:.4f} is above {entry.max_value}",
                        value=value,
                        min_value=entry.min_value,
                        max_value=entry.max_value,
                        group_id=entry.group_id,
                    )
                )
        groups: dict[str, list[ResponseSchemaEntry]] = {}
        for entry in model.response_schema:
            if entry.constraint_type is ConstraintType.SUM_100_GROUP and entry.group_id:
                groups.setdefault(entry.group_id, []).append(entry)
        for group_id, entries in groups.items():
            predicted = [by_response[e.response_id] for e in entries if e.response_id in by_response]
            if len(predicted) != len(entries):
                continue
            total = sum(predicted)
            if abs(total - 100.0) > SUM_TOLERANCE:
                violations.append(
                    ConstraintViolation(
                        response_id=entries[0].response_id,
                        constraint_type=ConstraintType.SUM_100_GROUP,
                        message=f"group {group_id!r} sums to {total:.4f}, not 100",
                        value=total,
                        min_value=0.0,
                        max_value=100.0,
                        group_id=group_id,
                    )
                )

        warning = None
        if encoded.out_of_domain_factors or encoded.max_relative_distance > 0:
            warning = OutOfDomainWarning(
                is_out_of_domain=True,
                factor_ids=sorted(encoded.out_of_domain_factors),
                max_relative_distance=encoded.max_relative_distance,
                message="; ".join(encoded.warnings) or "input is outside the fitted design region",
            )
        return by_response, warning, violations

    @staticmethod
    def _term_index(model: ModelVersion, term: str) -> int:
        columns: list[str] = []
        for entry in model.feature_schema:
            columns.extend(entry.columns)
        if model.preprocessing_config.include_interactions:
            columns.extend(column for column, _, _ in interaction_columns(model.feature_schema))
        try:
            return columns.index(term) + 1  # +1 for the intercept column
        except ValueError as exc:  # pragma: no cover - contract guarantees alignment
            raise ArtifactUnavailableError(f"coefficient term {term!r} is not in the schema") from exc

    def predict(self, model_version_id: str, payload: PredictRequest) -> PredictionRecord:
        model = self._get_model(model_version_id)
        if payload.combination_id is not None:
            combination = self.store.combinations.get(payload.combination_id)
            if combination is None:
                raise not_found("combination", payload.combination_id)
            if combination.project_id != model.project_id:
                raise ValidationError("combination belongs to another project")
            factor_values = dict(combination.factor_values)
        else:
            factor_values = dict(payload.factor_values or {})
        values, warning, violations = self._predict_values(
            model, factor_values, payload.response_ids
        )
        record = PredictionRecord(
            prediction_id=new_id("prd"),
            project_id=model.project_id,
            model_version_id=model.model_version_id,
            snapshot_id=model.snapshot_id,
            combination_id=payload.combination_id,
            input_values=factor_values,
            predicted_values=values,
            out_of_domain_warning=warning,
            constraint_violation=violations,
            predicted_at=utcnow(),
        )
        with self.store.lock:
            self.store.predictions[record.prediction_id] = record
        return record

    def get_prediction(self, prediction_id: str) -> PredictionRecord:
        record = self.store.predictions.get(prediction_id)
        if record is None:
            raise not_found("prediction", prediction_id)
        return record

    def batch_predict(
        self, model_version_id: str, payload: BatchPredictRequest
    ) -> BatchPredictionResult:
        batch_id = payload.batch_id or f"batch_{new_id('prd')[-12:]}"
        records: list[PredictionRecord] = []
        for item in payload.items:
            record = self.predict(model_version_id, item)
            record = record.model_copy(update={"batch_id": batch_id})
            with self.store.lock:
                self.store.predictions[record.prediction_id] = record
            records.append(record)
        return BatchPredictionResult(
            batch_id=batch_id,
            records=records,
            out_of_domain_count=sum(
                1 for r in records if r.out_of_domain_warning and r.out_of_domain_warning.is_out_of_domain
            ),
            constraint_violation_count=sum(1 for r in records if r.constraint_violation),
            predicted_at=utcnow(),
        )

    # ------------------------------------------------------------------
    # evaluation
    # ------------------------------------------------------------------
    def evaluate_model(
        self, model_version_id: str, payload: EvaluateModelRequest
    ) -> EvaluationReport:
        model = self._get_model(model_version_id)
        view = self._view(model.project_id, payload.snapshot_id or model.snapshot_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        combos, _, targets = self._training_rows(view, response_ids)
        if not combos:
            raise InsufficientDataError("no complete ACTUAL rows to evaluate")
        response_metrics: dict[str, ResponseMetrics] = {}
        out_of_domain = 0
        violations = 0
        predicted_by_response: dict[str, list[float]] = {rid: [] for rid in response_ids}
        for combo in combos:
            values, warning, violated = self._predict_values(model, combo.factor_values, None)
            if warning is not None and warning.is_out_of_domain:
                out_of_domain += 1
            if violated:
                violations += 1
            for rid in response_ids:
                predicted_by_response[rid].append(values[rid])
        for response_id in response_ids:
            actual = targets[response_id]
            response_metrics[response_id] = self._metrics(
                np.asarray(actual),
                np.asarray(predicted_by_response[response_id]),
                len(combos),
                len(combos),
                response_id,
            )
        r2_values = [m.r2 for m in response_metrics.values() if m.r2 is not None]
        metrics = EvaluationMetrics(
            response_metrics=response_metrics,
            r2_macro=float(np.mean(r2_values)) if r2_values else None,
            rmse_macro=float(np.mean([m.rmse for m in response_metrics.values()])),
            cv_folds=None,
            evaluated_at=utcnow(),
            snapshot_id=payload.snapshot_id or model.snapshot_id,
        )
        return EvaluationReport(
            model_version_id=model.model_version_id,
            snapshot_id=payload.snapshot_id or model.snapshot_id,
            metrics=metrics,
            out_of_domain_rate=out_of_domain / len(combos) if combos else 0.0,
            constraint_violation_rate=violations / len(combos) if combos else 0.0,
            generated_at=utcnow(),
        )

    def get_coefficients(self, model_version_id: str) -> ModelCoefficients:
        model = self._get_model(model_version_id)
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        return model.coefficients

    def get_feature_importance(
        self, model_version_id: str, method: ImportanceMethod = ImportanceMethod.COEFFICIENT
    ) -> FeatureImportanceReport:
        model = self._get_model(model_version_id)
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        if method is ImportanceMethod.IMPURITY:
            raise ValidationError(
                "impurity importance requires a tree-based model and is not available in R1.0"
            )
        totals: dict[str, float] = {}
        signs: dict[str, set[int]] = {}
        interaction_owner = {
            column: first for column, first, _ in interaction_columns(model.feature_schema)
        }
        for entry in model.feature_schema:
            for term in model.coefficients.terms:
                if term.term not in entry.columns and interaction_owner.get(term.term) != entry.name:
                    continue
                totals[entry.factor_id] = totals.get(entry.factor_id, 0.0) + abs(term.coefficient)
                signs.setdefault(entry.factor_id, set()).add(1 if term.coefficient >= 0 else -1)
        entries = []
        for rank, (factor_id, importance) in enumerate(
            sorted(totals.items(), key=lambda item: item[1], reverse=True), start=1
        ):
            name = next(e.name for e in model.feature_schema if e.factor_id == factor_id)
            direction = "n/a"
            if method is ImportanceMethod.COEFFICIENT and signs.get(factor_id):
                dirs = signs[factor_id]
                direction = "positive" if dirs == {1} else "negative" if dirs == {-1} else "mixed"
            entries.append(
                FeatureImportanceEntry(
                    rank=rank,
                    feature_name=name,
                    factor_id=factor_id,
                    importance=importance,
                    direction=direction,
                )
            )
        return FeatureImportanceReport(
            model_version_id=model.model_version_id,
            method=method,
            entries=entries,
            generated_at=utcnow(),
            note="absolute standardized coefficient magnitude, summed per factor",
        )

    def validate_prediction(self, prediction_id: str) -> PredictionValidationResult:
        record = self.get_prediction(prediction_id)
        model = self._get_model(record.model_version_id)
        _, warning, violations = self._predict_values(
            model, record.input_values, list(record.predicted_values.keys())
        )
        return PredictionValidationResult(
            prediction_id=record.prediction_id,
            model_version_id=record.model_version_id,
            is_out_of_domain=bool(warning and warning.is_out_of_domain),
            out_of_domain_warning=warning,
            constraint_violation=violations,
            within_specification=not violations and not (warning and warning.is_out_of_domain),
            checked_at=utcnow(),
        )

    # ------------------------------------------------------------------
    # model registry / artifacts
    # ------------------------------------------------------------------
    def get_model(self, model_version_id: str) -> ModelVersion:
        return self._get_model(model_version_id)

    def list_models(
        self,
        project_id: str,
        *,
        status: ModelLifecycleStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ModelVersion]:
        self.data.get_project(project_id)
        models = [m for m in self.store.models.values() if m.project_id == project_id]
        if status is not None:
            models = [m for m in models if m.status is status]
        models.sort(key=lambda m: (m.created_at, m.model_version_id), reverse=True)
        total = len(models)
        return Page(items=models[offset : offset + limit], total=total, limit=limit, offset=offset)

    def _artifact_payload(self, model: ModelVersion) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "serializer_version": ARTIFACT_SERIALIZER_VERSION,
            "model": model.model_dump(mode="json"),
            "columns": [column for entry in model.feature_schema for column in entry.columns],
            "stats": [stat.model_dump(mode="json") for stat in model.feature_stats],
        }

    def _persist_artifact(self, model: ModelVersion, origins: list[tuple[str, Factor]]) -> str:
        payload = self._artifact_payload(model)
        payload["origins"] = {column: factor.factor_id for column, factor in origins}
        target = self.artifact_dir / model.project_id / f"{model.model_version_id}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(target)

    def serialize_model(self, model_version_id: str) -> ModelArtifact:
        model = self._get_model(model_version_id)
        payload = self._artifact_payload(model)
        checksum = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        return ModelArtifact(
            model_version_id=model.model_version_id,
            serializer_version=ARTIFACT_SERIALIZER_VERSION,
            created_at=utcnow(),
            checksum=checksum,
            payload=payload,
        )

    def deserialize_model(self, payload: ModelDeserializeRequest) -> ModelVersion:
        artifact = payload.artifact
        if artifact.serializer_version != ARTIFACT_SERIALIZER_VERSION:
            raise ValidationError(
                f"unsupported serializer version {artifact.serializer_version!r}"
            )
        expected = hashlib.sha256(
            json.dumps(artifact.payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if expected != artifact.checksum:
            raise ValidationError("artifact checksum does not match its payload")
        try:
            original = ModelVersion.model_validate(artifact.payload["model"])
        except Exception as exc:  # noqa: BLE001
            raise ValidationError("artifact payload does not contain a valid model") from exc
        if original.project_id != payload.project_id:
            raise ValidationError("artifact belongs to another project")
        now = utcnow()
        model_id = new_id("mdl")
        model = original.model_copy(
            update={
                "model_version_id": model_id,
                "version_label": payload.version_label or self._next_version_label(payload.project_id),
                "status": ModelLifecycleStatus.CANDIDATE,
                "parent_model_version_id": original.model_version_id,
                "promotion_decision": None,
                "artifact_path": None,
                "created_at": now,
                "updated_at": now,
            }
        )
        artifact_path = self._persist_artifact(model, [])
        model = model.model_copy(update={"artifact_path": artifact_path})
        with self.store.lock:
            self.store.models[model_id] = model
        return model

    # -- helper used by the adaptive mock -------------------------------
    def _dataset_pairs(self, model: ModelVersion) -> list[tuple[Combination, dict[str, float]]]:
        view = self._view(model.project_id, model.snapshot_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        combos, _, targets = self._training_rows(view, response_ids)
        pairs = []
        for index, combo in enumerate(combos):
            pairs.append((combo, {rid: targets[rid][index] for rid in response_ids}))
        return pairs
