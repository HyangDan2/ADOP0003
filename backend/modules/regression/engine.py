"""WO-0002 Regression & Prediction Engine (``RegressionEngineProtocol``).

This is the real engine the product path uses instead of the reference mock. It is
offline (NumPy/SciPy only), deterministic given the same data and settings, and reads
the canonical dataset through WO-0001 — it never stores datasets itself.

Pipeline of :meth:`fit_model`:

1. load the dataset (snapshot when given, otherwise live) and build one complete row
   per formulation (repeated measurements averaged, never duplicated as rows);
2. validate responses, algorithm, hyperparameters and the requested degree
   (R1.0: 1 by default, 2 as an explicit selection; 3/4 are not R1.0 features);
3. when degree 2 was requested, run the REV.01 comparison on one grouped split over
   ``combination_id`` — preprocessing fitted on the train split only, both degrees
   scored by the same metric on the same validation formulations — and keep degree 2
   only if it strictly lowers the validation error;
4. fit imputation/scaling and one linear model per response on every usable row;
5. evaluate the selected configuration on the grouped holdout (and grouped CV when
   asked) with train-only preprocessing, and record the split ids in the diagnostics;
6. persist a JSON artifact with checksum and register the ``ModelVersion``.

Prediction replays the recorded preprocessing exactly (``FittedPreprocessor`` is
rebuilt from the model record), reports out-of-domain extrapolation and every
constraint violation, and writes only ``PredictionRecord`` entries — never ACTUAL data.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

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
    ModelComparisonResult,
    ModelComparisonRow,
    Page,
    PredictRequest,
    PredictionValidationResult,
    SnapshotCreateRequest,
)
from backend.core.contracts.entities import (
    CoefficientTerm,
    EvaluationMetrics,
    FoldScore,
    ModelCoefficients,
    ModelVersion,
    OutOfDomainWarning,
    PreprocessingConfig,
    PredictionRecord,
    ResponseMetrics,
    ResponseSchemaEntry,
)
from backend.core.contracts.enums import (
    AlgorithmName,
    FactorType,
    ImportanceMethod,
    MetricName,
    ModelLifecycleStatus,
)
from backend.core.contracts.errors import (
    AMREError,
    ArtifactUnavailableError,
    InsufficientDataError,
    ModelNotActiveError,
    NotFoundError,
    ValidationError,
    not_found,
)
from backend.core.contracts.ids import new_id
from backend.core.contracts.protocols import DataEngineProtocol

from .algorithms import (
    constraint_policy,
    resolve_algorithm,
    resolve_hyperparameters,
)
from .analysis import (
    CoefficientAnalysis,
    FactorImpactReport,
    PredictionExplanation,
    ResidualAnalysis,
    coefficient_analysis,
    explain_prediction,
    factor_impact,
    model_prediction_matrix,
    model_predictions,
    residual_analysis,
)
from .artifacts import ArtifactStore, build_artifact, restore_model
from .constraints import (
    Adjustment,
    apply_sum_100_correction,
    check_constraints,
)
from .dataset import (
    DataEngineDatasetSource,
    DatasetBundle,
    DatasetSource,
    PreparedRows,
    TrainingRow,
    prepare_training_rows,
)
from .degree import (
    DegreeComparisonOutcome,
    compare_degrees,
    default_degree_comparison,
)
from .features import (
    FittedPreprocessor,
    FeatureLayout,
    factor_specs,
)
from .fitting import FitResult, fit_on_rows
from .metrics import macro, metric_set
from .splitting import GroupSplit, group_holdout, group_kfold, split_signature

ENGINE_VERSION = "amre-regression-engine/1.0"
PREDICTABLE_STATUSES = {
    ModelLifecycleStatus.CANDIDATE,
    ModelLifecycleStatus.VALIDATED,
    ModelLifecycleStatus.ACTIVE,
}
SUPPORTED_DEGREES = (1, 2)
MIN_TRAIN_ROWS = 3
DEFAULT_HOLDOUT = 0.2


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ModelRepository(Protocol):
    """Where trained model versions live (in-memory by default)."""

    def save(self, model: ModelVersion) -> None: ...

    def get(self, model_version_id: str) -> ModelVersion | None: ...

    def list_for_project(self, project_id: str) -> list[ModelVersion]: ...


class InMemoryModelRepository:
    """Thread-safe model registry (integration injects a shared implementation)."""

    def __init__(self, models: Iterable[ModelVersion] = ()) -> None:
        self._lock = threading.RLock()
        self._models: dict[str, ModelVersion] = {
            model.model_version_id: model for model in models
        }

    def save(self, model: ModelVersion) -> None:
        with self._lock:
            self._models[model.model_version_id] = model

    def get(self, model_version_id: str) -> ModelVersion | None:
        with self._lock:
            return self._models.get(model_version_id)

    def list_for_project(self, project_id: str) -> list[ModelVersion]:
        with self._lock:
            return [model for model in self._models.values() if model.project_id == project_id]


class RegressionEngine:
    """Production WO-0002 engine."""

    def __init__(
        self,
        data_or_source: DataEngineProtocol | DatasetSource,
        *,
        snapshot_reader=None,
        repository: ModelRepository | None = None,
        artifact_dir: str | Path | None = None,
    ) -> None:
        if hasattr(data_or_source, "load") and not hasattr(data_or_source, "get_project"):
            self.source: DatasetSource = data_or_source  # type: ignore[assignment]
        else:
            self.source = DataEngineDatasetSource(
                data_or_source, snapshot_payload_reader=snapshot_reader
            )
        self.repository: ModelRepository = repository or InMemoryModelRepository()
        if artifact_dir is not None:
            self.artifacts = ArtifactStore(Path(artifact_dir))
        else:
            self.artifacts = ArtifactStore.default()
        self._predictions: dict[str, PredictionRecord] = {}
        self._prediction_adjustments: dict[str, tuple[Adjustment, ...]] = {}
        self._diagnostics: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # training
    # ------------------------------------------------------------------
    def fit_model(self, project_id: str, payload: FitModelRequest) -> ModelVersion:
        algorithm = resolve_algorithm(payload.algorithm)
        requested_degree = int(payload.preprocessing.polynomial_degree)
        if requested_degree not in SUPPORTED_DEGREES:
            raise ValidationError(
                "R1.0 supports polynomial_degree 1 (1차항, default) or 2 "
                "(연속형 인자의 2차항); 3차 이상은 이번 릴리스 범위가 아니다"
            )
        hyperparameters = resolve_hyperparameters(algorithm, payload.hyperparameters)
        config = PreprocessingConfig(
            encoder=payload.preprocessing.encoder,
            missing_policy=payload.preprocessing.missing_policy,
            standardize=payload.preprocessing.standardize,
            polynomial_degree=requested_degree,
            include_interactions=payload.preprocessing.include_interactions,
            random_seed=payload.preprocessing.random_seed,
        )
        bundle = self.source.load(project_id, payload.snapshot_id)
        responses = self._responses(bundle, payload.response_ids)
        response_ids = [response.response_id for response in responses]
        specs = factor_specs(bundle.factors)
        prepared = prepare_training_rows(bundle, response_ids)
        rows = list(prepared.rows)
        if not rows:
            raise InsufficientDataError(
                "no formulation has a complete ACTUAL value for every requested response",
                details=[],
            )
        if len(rows) < MIN_TRAIN_ROWS:
            raise InsufficientDataError(
                f"at least {MIN_TRAIN_ROWS} complete formulations are required; got {len(rows)}"
            )

        seed = int(config.random_seed)
        try:
            base_split = group_holdout(
                [row.combination_id for row in rows], payload.test_size, seed
            )
        except AMREError:
            base_split = None

        warnings: list[str] = []
        comparison = None
        effective_degree = requested_degree
        split = base_split or GroupSplit((), ())
        degree_outcome: DegreeComparisonOutcome | None = None
        if requested_degree == 2:
            degree_outcome = compare_degrees(
                specs=specs,
                rows=rows,
                response_ids=response_ids,
                config=config,
                algorithm=algorithm,
                hyperparameters=hyperparameters,
                metric=MetricName.RMSE,
                test_size=payload.test_size,
                seed=seed,
            )
            comparison = degree_outcome.comparison
            effective_degree = degree_outcome.effective_degree
            split = degree_outcome.split
            warnings.extend(degree_outcome.warnings)
        else:
            comparison = default_degree_comparison(
                reason=(
                    "1차항(기본값) 구성으로 학습을 요청했다. 2차항 채택은 2차를 명시적으로 "
                    "선택했을 때 동일 검증 분할의 오차 비교로만 결정한다"
                )
            )

        final_config = config.model_copy(update={"polynomial_degree": effective_degree})
        layout = FeatureLayout.build(specs, final_config)
        final_fit = fit_on_rows(
            layout,
            rows,
            response_ids,
            algorithm,
            hyperparameters,
            warnings=warnings,
        )

        holdout = self._holdout_evaluation(
            layout=layout,
            rows=list(final_fit.rows),
            response_ids=response_ids,
            split=split,
            algorithm=algorithm,
            hyperparameters=hyperparameters,
            warnings=warnings,
        )
        metrics, metric_sets, holdout_detail = holdout
        folds, cv_r2, cv_rmse, cv_detail = self._cross_validation(
            layout=layout,
            rows=list(final_fit.rows),
            response_ids=response_ids,
            folds=payload.cv_folds,
            algorithm=algorithm,
            hyperparameters=hyperparameters,
            seed=seed,
            warnings=warnings,
        )
        if metrics is not None:
            metrics = metrics.model_copy(
                update={
                    "cv_folds": payload.cv_folds if folds else None,
                    "cv_r2_mean": cv_r2,
                    "cv_rmse_mean": cv_rmse,
                    "fold_scores": folds,
                }
            )

        now = utcnow()
        snapshot_id = payload.snapshot_id
        if snapshot_id is None:
            snapshot_id = self._create_snapshot(project_id, now, warnings)
        if metrics is not None:
            metrics = metrics.model_copy(update={"snapshot_id": snapshot_id})
        if payload.parent_model_version_id:
            parent = self.repository.get(payload.parent_model_version_id)
            if parent is None:
                raise not_found("model_version", payload.parent_model_version_id)
            if parent.project_id != project_id:
                raise ValidationError("parent model belongs to another project")

        terms: list[CoefficientTerm] = []
        intercepts: dict[str, float] = {}
        response_diagnostics: dict[str, Any] = {}
        for response_id, solution in final_fit.solutions.items():
            intercepts[response_id] = float(solution.intercept)
            standard_errors = (
                list(solution.std_errors)
                if solution.std_errors is not None
                else [None] * len(final_fit.preprocessor.columns)
            )
            for column, coefficient, std_error in zip(
                final_fit.preprocessor.columns,
                solution.coefficients,
                standard_errors,
            ):
                terms.append(
                    CoefficientTerm(
                        term=column,
                        response_id=response_id,
                        coefficient=float(coefficient),
                        std_error=None if std_error is None else float(std_error),
                    )
                )
            response_diagnostics[response_id] = {
                "algorithm": algorithm.value,
                "condition_number": _finite(solution.condition_number),
                "rank": solution.rank,
                "columns": len(final_fit.preprocessor.columns),
                "nonzero_terms": int(solution.nonzero_terms),
                "max_vif": max(
                    (value for value in solution.vif.values() if math.isfinite(value)),
                    default=1.0,
                ),
                "complete_collinearity": any(
                    not math.isfinite(value) for value in solution.vif.values()
                ),
            }

        model_id = new_id("mdl")
        diagnostics = self._diagnostics_document(
            project_id=project_id,
            model_id=model_id,
            prepared=prepared,
            rows=rows,
            final_fit=final_fit,
            split=split,
            algorithm=algorithm,
            hyperparameters=hyperparameters,
            requested_degree=requested_degree,
            effective_degree=effective_degree,
            degree_outcome=degree_outcome,
            holdout=holdout_detail,
            cv=cv_detail,
            warnings=warnings,
            response_diagnostics=response_diagnostics,
            snapshot_id=snapshot_id,
        )
        model = ModelVersion(
            model_version_id=model_id,
            project_id=project_id,
            version_label=self._next_version_label(project_id),
            status=ModelLifecycleStatus.CANDIDATE,
            parent_model_version_id=payload.parent_model_version_id,
            snapshot_id=snapshot_id,
            algorithm=algorithm,
            hyperparameters=hyperparameters,
            feature_schema=list(final_fit.layout.entries),
            response_schema=[
                ResponseSchemaEntry(
                    response_id=response.response_id,
                    name=response.name,
                    display_name=response.display_name,
                    unit=response.unit,
                    constraint_type=response.constraint_type,
                    min_value=response.min_value,
                    max_value=response.max_value,
                    group_id=response.group_id,
                )
                for response in responses
            ],
            preprocessing_config=final_config,
            degree_comparison=comparison,
            feature_stats=list(final_fit.preprocessor.stats),
            coefficients=ModelCoefficients(
                intercept=intercepts, terms=terms, computed_at=now
            ),
            evaluation_metrics=metrics,
            artifact_path=None,
            trained_at=now,
            created_at=now,
            updated_at=now,
        )
        artifact = build_artifact(model, diagnostics)
        path = self.artifacts.write(project_id, model_id, artifact.payload)
        model = model.model_copy(update={"artifact_path": path})
        with self._lock:
            self.repository.save(model)
            self._diagnostics[model_id] = diagnostics
        return model

    # -- fit helpers ------------------------------------------------------
    @staticmethod
    def _responses(bundle: DatasetBundle, response_ids: Sequence[str]):
        known = bundle.response_by_id
        missing = [response_id for response_id in response_ids if response_id not in known]
        if missing:
            raise ValidationError(f"unknown response_ids: {missing}")
        if not response_ids:
            raise ValidationError("at least one response_id is required")
        return [known[response_id] for response_id in dict.fromkeys(response_ids)]

    def _create_snapshot(
        self, project_id: str, now: datetime, warnings: list[str]
    ) -> str | None:
        creator = getattr(getattr(self.source, "data", None), "create_snapshot", None)
        if not callable(creator):
            warnings.append(
                "데이터 소스가 스냅샷을 발급하지 않아 model.snapshot_id를 비웠다 "
                "(재현성 메타데이터는 diagnostics에 기록)"
            )
            return None
        try:
            snapshot = creator(
                project_id,
                SnapshotCreateRequest(label=f"fit {now.isoformat(timespec='seconds')}"),
            )
        except AMREError as error:
            warnings.append(f"학습 스냅샷을 만들지 못했다: {getattr(error, 'message', error)}")
            return None
        return snapshot.snapshot_id

    def _holdout_evaluation(
        self,
        *,
        layout: FeatureLayout,
        rows: Sequence[TrainingRow],
        response_ids: Sequence[str],
        split: GroupSplit,
        algorithm: AlgorithmName,
        hyperparameters: Mapping[str, Any],
        warnings: list[str],
    ) -> tuple[EvaluationMetrics | None, dict[str, Any], dict[str, Any]]:
        train_rows = [row for row in rows if row.combination_id in set(split.train_ids)]
        validation_rows = [
            row for row in rows if row.combination_id in set(split.validation_ids)
        ]
        detail: dict[str, Any] = {
            "basis": "grouped holdout by combination_id",
            "preprocessing": "fitted on train formulations only, applied to validation",
            "train_rows": len(train_rows),
            "validation_rows": len(validation_rows),
            "train_formulations": len({row.combination_id for row in train_rows}),
            "validation_formulations": len({row.combination_id for row in validation_rows}),
            "metric": "rmse (macro over responses)",
        }
        if not train_rows or not validation_rows:
            detail["status"] = "unavailable"
            warnings.append("홀드아웃 검증 분할을 구성할 수 없어 검증 지표를 비웠다")
            return None, {}, detail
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
            detail["status"] = "unavailable"
            detail["reason"] = getattr(error, "message", str(error))
            warnings.append(f"홀드아웃 검증을 계산할 수 없다: {detail['reason']}")
            return None, {}, detail

        response_metrics: dict[str, ResponseMetrics] = {}
        metric_sets: dict[str, Any] = {}
        for response_id in response_ids:
            actual = [row.values[response_id] for row in validation_rows]
            scores = metric_set(
                response_id,
                actual,
                predictions[response_id],
                n_train=len(fit.rows),
                n_test=len(validation_rows),
                predictors=fit.predictors,
            )
            metric_sets[response_id] = scores
            response_metrics[response_id] = ResponseMetrics(
                response_id=response_id,
                r2=scores.r2,
                rmse=scores.rmse,
                mae=scores.mae,
                mape=scores.mape,
                n_train=len(fit.rows),
                n_test=len(validation_rows),
            )
        r2_values = [item.r2 for item in response_metrics.values() if item.r2 is not None]
        detail["status"] = "ok"
        detail["validation_score"] = macro(metric_sets, MetricName.RMSE)
        detail["adjusted_r2_macro"] = _macro_adjusted(metric_sets)
        metrics = EvaluationMetrics(
            response_metrics=response_metrics,
            r2_macro=float(np.mean(r2_values)) if r2_values else None,
            rmse_macro=macro(metric_sets, MetricName.RMSE),
            evaluated_at=utcnow(),
            snapshot_id=None,
        )
        return metrics, metric_sets, detail

    def _cross_validation(
        self,
        *,
        layout: FeatureLayout,
        rows: Sequence[TrainingRow],
        response_ids: Sequence[str],
        folds: int | None,
        algorithm: AlgorithmName,
        hyperparameters: Mapping[str, Any],
        seed: int,
        warnings: list[str],
    ) -> tuple[list[FoldScore], float | None, float | None, dict[str, Any]]:
        detail: dict[str, Any] = {"folds": None, "status": "not requested"}
        if not folds or folds < 2:
            return [], None, None, detail
        try:
            splits = group_kfold([row.combination_id for row in rows], folds, seed)
        except AMREError as error:
            detail.update({"status": "unavailable", "reason": getattr(error, "message", str(error))})
            warnings.append(f"교차검증을 건너뛰었다: {detail['reason']}")
            return [], None, None, detail
        fold_scores: list[FoldScore] = []
        r2_values: list[float] = []
        rmse_values: list[float] = []
        fold_formulations: list[dict[str, Any]] = []
        for index, split in enumerate(splits):
            train_rows = [row for row in rows if row.combination_id in set(split.train_ids)]
            validation_rows = [
                row for row in rows if row.combination_id in set(split.validation_ids)
            ]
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
                detail.update(
                    {"status": "unavailable", "reason": getattr(error, "message", str(error))}
                )
                warnings.append(f"교차검증 fold {index}를 계산할 수 없다: {detail['reason']}")
                return [], None, None, detail
            fold_metrics: dict[str, Any] = {}
            for response_id in response_ids:
                fold_metrics[response_id] = metric_set(
                    response_id,
                    [row.values[response_id] for row in validation_rows],
                    predictions[response_id],
                    n_train=len(fit.rows),
                    n_test=len(validation_rows),
                    predictors=fit.predictors,
                )
            fold_r2 = [
                scores.r2 for scores in fold_metrics.values() if scores.r2 is not None
            ]
            fold_rmse = macro(fold_metrics, MetricName.RMSE) or 0.0
            if fold_r2:
                r2_values.append(float(np.mean(fold_r2)))
            rmse_values.append(fold_rmse)
            fold_scores.append(
                FoldScore(
                    fold=index,
                    train_size=len(fit.rows),
                    test_size=len(validation_rows),
                    r2=float(np.mean(fold_r2)) if fold_r2 else None,
                    rmse=fold_rmse,
                )
            )
            fold_formulations.append(split_signature(split))
        detail = {
            "status": "ok",
            "folds": len(fold_scores),
            "splits": fold_formulations,
            "cv_rmse_mean": float(np.mean(rmse_values)) if rmse_values else None,
            "cv_r2_mean": float(np.mean(r2_values)) if r2_values else None,
        }
        return (
            fold_scores,
            float(np.mean(r2_values)) if r2_values else None,
            float(np.mean(rmse_values)) if rmse_values else None,
            detail,
        )

    def _diagnostics_document(self, **kwargs: Any) -> dict[str, Any]:
        prepared: PreparedRows = kwargs["prepared"]
        rows: list[TrainingRow] = kwargs["rows"]
        final_fit: FitResult = kwargs["final_fit"]
        split: GroupSplit = kwargs["split"]
        degree_outcome: DegreeComparisonOutcome | None = kwargs["degree_outcome"]
        warnings: list[str] = kwargs["warnings"]
        return {
            "engine": ENGINE_VERSION,
            "snapshot_id": kwargs["snapshot_id"],
            "rows": {
                "complete_formulations": len(rows),
                "excluded_formulations": prepared.excluded_formulations,
                "incomplete_formulations": prepared.incomplete_formulations,
                "duplicate_measurements_averaged": prepared.duplicate_measurements,
                "final_fit_formulations": len(final_fit.rows),
            },
            "split": {
                **split_signature(split),
                "overlap": len(split.overlap),
                "method": "group_by_formulation",
                "formulation_key": "combination_id",
            },
            "degree": {
                "requested": kwargs["requested_degree"],
                "effective": kwargs["effective_degree"],
                "comparison": degree_outcome.as_dict() if degree_outcome else None,
            },
            "preprocessing": {
                "encoder": final_fit.layout.config.encoder.value,
                "missing_policy": str(final_fit.layout.config.missing_policy),
                "standardize": bool(final_fit.layout.config.standardize),
                "polynomial_degree": int(final_fit.layout.config.polynomial_degree),
                "include_interactions": bool(final_fit.layout.config.include_interactions),
                "design_columns": final_fit.preprocessor.columns,
                "dropped_columns": list(final_fit.preprocessor.dropped_columns),
                "feature_count": final_fit.predictors,
            },
            "holdout": kwargs["holdout"],
            "cross_validation": kwargs["cv"],
            "multicollinearity": {
                "condition_number": max(
                    (
                        item["condition_number"] or 0.0
                        for item in kwargs["response_diagnostics"].values()
                    ),
                    default=0.0,
                ),
                "max_vif": max(
                    (item["max_vif"] or 1.0 for item in kwargs["response_diagnostics"].values()),
                    default=1.0,
                ),
                "complete_collinearity": any(
                    item["complete_collinearity"]
                    for item in kwargs["response_diagnostics"].values()
                ),
                "per_response": kwargs["response_diagnostics"],
            },
            "warnings": list(dict.fromkeys(warnings)),
            "reproducibility": {
                "algorithm": kwargs["algorithm"].value,
                "hyperparameters": kwargs["hyperparameters"],
                "random_seed": int(final_fit.layout.config.random_seed),
                "fit_on": "all eligible formulations",
                "evaluation_preprocessing": "train split only",
            },
        }

    # ------------------------------------------------------------------
    # registry
    # ------------------------------------------------------------------
    def get_model(self, model_version_id: str) -> ModelVersion:
        return self._model(model_version_id)

    def list_models(
        self,
        project_id: str,
        *,
        status: ModelLifecycleStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ModelVersion]:
        models = self.repository.list_for_project(project_id)
        if status is not None:
            try:
                wanted = ModelLifecycleStatus(status)
            except ValueError as exc:
                raise ValidationError(f"unknown model status {status!r}") from exc
            models = [model for model in models if model.status is wanted]
        models.sort(key=lambda model: (model.created_at, model.model_version_id), reverse=True)
        total = len(models)
        return Page(
            items=models[offset : offset + limit], total=total, limit=limit, offset=offset
        )

    def get_training_diagnostics(self, model_version_id: str) -> dict[str, Any]:
        self._model(model_version_id)
        document = self._diagnostics.get(model_version_id)
        if document is None:
            raise NotFoundError("training diagnostics are not available in this process")
        return document

    def _model(self, model_version_id: str) -> ModelVersion:
        model = self.repository.get(model_version_id)
        if model is None:
            raise not_found("model_version", model_version_id)
        return model

    def _next_version_label(self, project_id: str) -> str:
        numbers: list[int] = []
        for model in self.repository.list_for_project(project_id):
            label = model.version_label
            if label.startswith("v") and label[1:].isdigit():
                numbers.append(int(label[1:]))
        return f"v{max(numbers, default=0) + 1}"

    # ------------------------------------------------------------------
    # prediction
    # ------------------------------------------------------------------
    def predict(self, model_version_id: str, payload: PredictRequest) -> PredictionRecord:
        model = self._model(model_version_id)
        index = self._combination_index(model.project_id) if payload.combination_id else {}
        record, _adjustments = self._predict_one(model, payload, index)
        return record

    def batch_predict(
        self, model_version_id: str, payload: BatchPredictRequest
    ) -> BatchPredictionResult:
        model = self._model(model_version_id)
        index = self._combination_index(model.project_id)
        batch_id = payload.batch_id or f"batch_{new_id('prd')[-12:]}"
        records: list[PredictionRecord] = []
        for item in payload.items:
            record, _adjustments = self._predict_one(model, item, index, batch_id=batch_id)
            records.append(record)
        return self._batch_result(batch_id, records)

    def predict_all(
        self, model_version_id: str, *, include_excluded: bool = False
    ) -> BatchPredictionResult:
        """Batch prediction for every valid combination of the project design (R04)."""

        model = self._model(model_version_id)
        bundle = self.source.load(model.project_id)
        combinations = [
            combo
            for combo in bundle.combinations
            if include_excluded or combo.exclusion_status.value == "included"
        ]
        batch_id = f"batch_{new_id('prd')[-12:]}"
        records: list[PredictionRecord] = []
        index = bundle.combination_by_id
        for combo in combinations:
            request = PredictRequest(combination_id=combo.combination_id)
            record, _adjustments = self._predict_one(model, request, index, batch_id=batch_id)
            records.append(record)
        return self._batch_result(batch_id, records)

    def predict_unmeasured(self, model_version_id: str) -> BatchPredictionResult:
        """Batch prediction for design combinations with no complete ACTUAL row."""

        model = self._model(model_version_id)
        bundle = self.source.load(model.project_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        prepared = prepare_training_rows(bundle, response_ids)
        measured = {row.combination_id for row in prepared.rows}
        index = bundle.combination_by_id
        batch_id = f"batch_{new_id('prd')[-12:]}"
        records: list[PredictionRecord] = []
        for combo in bundle.included_combinations():
            if combo.combination_id in measured:
                continue
            request = PredictRequest(combination_id=combo.combination_id)
            record, _adjustments = self._predict_one(model, request, index, batch_id=batch_id)
            records.append(record)
        return self._batch_result(batch_id, records)

    def _batch_result(
        self, batch_id: str, records: Sequence[PredictionRecord]
    ) -> BatchPredictionResult:
        return BatchPredictionResult(
            batch_id=batch_id,
            records=list(records),
            out_of_domain_count=sum(
                1
                for record in records
                if record.out_of_domain_warning and record.out_of_domain_warning.is_out_of_domain
            ),
            constraint_violation_count=sum(1 for record in records if record.constraint_violation),
            predicted_at=utcnow(),
        )

    def _combination_index(self, project_id: str) -> dict[str, Any]:
        bundle = self.source.load(project_id)
        return bundle.combination_by_id

    def _predict_one(
        self,
        model: ModelVersion,
        payload: PredictRequest,
        index: Mapping[str, Any],
        *,
        batch_id: str | None = None,
    ) -> tuple[PredictionRecord, tuple[Adjustment, ...]]:
        if payload.combination_id is not None:
            combination = index.get(payload.combination_id)
            if combination is None:
                raise not_found("combination", payload.combination_id)
            if combination.project_id != model.project_id:
                raise ValidationError("combination belongs to another project")
            factor_values = dict(combination.factor_values)
        else:
            factor_values = dict(payload.factor_values or {})
        return self._predict_values(model, factor_values, payload.response_ids, payload, batch_id)

    def _predict_values(
        self,
        model: ModelVersion,
        factor_values: Mapping[str, Any],
        response_ids: Sequence[str] | None,
        payload: PredictRequest | None = None,
        batch_id: str | None = None,
    ) -> tuple[PredictionRecord, tuple[Adjustment, ...]]:
        if model.status not in PREDICTABLE_STATUSES:
            raise ModelNotActiveError(f"model status {model.status.value} cannot predict")
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        preprocessor = FittedPreprocessor.for_prediction(model)
        wanted = (
            list(dict.fromkeys(response_ids))
            if response_ids
            else [entry.response_id for entry in model.response_schema]
        )
        unknown = set(wanted) - {entry.response_id for entry in model.response_schema}
        if unknown:
            raise ValidationError(f"model does not predict responses: {sorted(unknown)}")

        raw_values = model_predictions(model, preprocessor, factor_values)
        delivered = {response_id: raw_values[response_id] for response_id in wanted}
        warnings = self._out_of_domain(model, factor_values, preprocessor)
        adjustments: tuple[Adjustment, ...] = ()
        if constraint_policy(model.hyperparameters) == "proportional":
            adjusted, adjustment_list = apply_sum_100_correction(
                model.response_schema, delivered
            )
            delivered = {
                response_id: adjusted.get(response_id, value)
                for response_id, value in delivered.items()
            }
            adjustments = tuple(adjustment_list)
        violations = check_constraints(model.response_schema, delivered)

        record = PredictionRecord(
            prediction_id=new_id("prd"),
            project_id=model.project_id,
            model_version_id=model.model_version_id,
            snapshot_id=model.snapshot_id,
            combination_id=payload.combination_id if payload else None,
            input_values=dict(factor_values),
            predicted_values={key: float(value) for key, value in delivered.items()},
            out_of_domain_warning=warnings,
            constraint_violation=violations,
            predicted_at=utcnow(),
            batch_id=batch_id,
        )
        with self._lock:
            self._predictions[record.prediction_id] = record
            self._prediction_adjustments[record.prediction_id] = adjustments
        return record, adjustments

    def _out_of_domain(
        self,
        model: ModelVersion,
        factor_values: Mapping[str, Any],
        preprocessor: FittedPreprocessor,
    ) -> OutOfDomainWarning | None:
        stats = {stat.column: stat for stat in model.feature_stats}
        factor_ids: set[str] = set()
        messages: list[str] = []
        max_distance = 0.0
        for entry in model.feature_schema:
            if entry.factor_type is not FactorType.CONTINUOUS:
                continue
            value = factor_values.get(entry.factor_id)
            try:
                number = float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            distance = 0.0
            if entry.range is not None:
                span = entry.range.max - entry.range.min
                if number < entry.range.min or number > entry.range.max:
                    distance = max(
                        entry.range.min - number, number - entry.range.max
                    ) / (span if span > 0 else 1.0)
                    messages.append(
                        f"{entry.name}={number:g} is outside the declared range "
                        f"[{entry.range.min:g}, {entry.range.max:g}]"
                    )
            observed = stats.get(entry.name)
            if observed is not None and observed.min_value is not None and observed.max_value is not None:
                low, high = observed.min_value, observed.max_value
                span = high - low
                if span > 0 and (number < low or number > high):
                    distance = max(
                        distance, max(low - number, number - high) / span
                    )
                    messages.append(
                        f"{entry.name}={number:g} is outside the fitted training range "
                        f"[{low:g}, {high:g}]"
                    )
            if distance > 0:
                factor_ids.add(entry.factor_id)
                max_distance = max(max_distance, distance)
        if not factor_ids:
            return None
        return OutOfDomainWarning(
            is_out_of_domain=True,
            factor_ids=sorted(factor_ids),
            max_relative_distance=float(max_distance),
            message="; ".join(dict.fromkeys(messages)),
        )

    def get_prediction(self, prediction_id: str) -> PredictionRecord:
        with self._lock:
            record = self._predictions.get(prediction_id)
        if record is None:
            raise not_found("prediction", prediction_id)
        return record

    # ------------------------------------------------------------------
    # evaluation
    # ------------------------------------------------------------------
    def evaluate_model(
        self, model_version_id: str, payload: EvaluateModelRequest
    ) -> EvaluationReport:
        model = self._model(model_version_id)
        snapshot_id = payload.snapshot_id or model.snapshot_id
        bundle = self.source.load(model.project_id, snapshot_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        prepared = prepare_training_rows(bundle, response_ids)
        rows = list(prepared.rows)
        if not rows:
            raise InsufficientDataError("no complete ACTUAL rows to evaluate")
        preprocessor = FittedPreprocessor.for_prediction(model)
        predictions = model_prediction_matrix(
            model, preprocessor, [row.factor_values for row in rows]
        )
        response_metrics: dict[str, ResponseMetrics] = {}
        metric_sets: dict[str, Any] = {}
        out_of_domain = 0
        violations = 0
        for row_index, row in enumerate(rows):
            warning = self._out_of_domain(model, row.factor_values, preprocessor)
            if warning is not None:
                out_of_domain += 1
            predicted = {
                response_id: float(predictions[response_id][row_index])
                for response_id in response_ids
            }
            if check_constraints(model.response_schema, predicted):
                violations += 1
        for response_id in response_ids:
            actual = [row.values[response_id] for row in rows]
            scores = metric_set(
                response_id,
                actual,
                predictions[response_id],
                n_train=len(rows),
                n_test=len(rows),
                predictors=len(preprocessor.columns),
            )
            metric_sets[response_id] = scores
            response_metrics[response_id] = ResponseMetrics(
                response_id=response_id,
                r2=scores.r2,
                rmse=scores.rmse,
                mae=scores.mae,
                mape=scores.mape,
                n_train=len(rows),
                n_test=len(rows),
            )
        r2_values = [item.r2 for item in response_metrics.values() if item.r2 is not None]
        metrics = EvaluationMetrics(
            response_metrics=response_metrics,
            r2_macro=float(np.mean(r2_values)) if r2_values else None,
            rmse_macro=macro(metric_sets, MetricName.RMSE),
            cv_folds=None,
            cv_r2_mean=None,
            cv_rmse_mean=None,
            fold_scores=[],
            evaluated_at=utcnow(),
            snapshot_id=snapshot_id,
        )
        return EvaluationReport(
            model_version_id=model.model_version_id,
            snapshot_id=snapshot_id,
            metrics=metrics,
            out_of_domain_rate=out_of_domain / len(rows),
            constraint_violation_rate=violations / len(rows),
            generated_at=utcnow(),
        )

    def get_coefficients(self, model_version_id: str) -> ModelCoefficients:
        model = self._model(model_version_id)
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        return model.coefficients

    # ------------------------------------------------------------------
    # explainability
    # ------------------------------------------------------------------
    def get_feature_importance(
        self, model_version_id: str, method: ImportanceMethod = ImportanceMethod.COEFFICIENT
    ) -> FeatureImportanceReport:
        model = self._model(model_version_id)
        if model.coefficients is None:
            raise ArtifactUnavailableError("model has no coefficients")
        if method is ImportanceMethod.IMPURITY:
            raise ValidationError(
                "impurity importance requires a tree-based model and is not available in R1.0"
            )
        if method is ImportanceMethod.PERMUTATION:
            return self._permutation_importance(model)
        return self._coefficient_importance(model)

    def _coefficient_importance(self, model: ModelVersion) -> FeatureImportanceReport:
        assert model.coefficients is not None
        main_columns: dict[str, list[str]] = {
            entry.factor_id: list(entry.columns) for entry in model.feature_schema
        }
        totals: dict[str, float] = {}
        signs: dict[str, set[int]] = {}
        for entry in model.feature_schema:
            for term in model.coefficients.terms:
                if term.term not in main_columns[entry.factor_id]:
                    continue
                totals[entry.factor_id] = totals.get(entry.factor_id, 0.0) + abs(term.coefficient)
                signs.setdefault(entry.factor_id, set()).add(1 if term.coefficient >= 0 else -1)
        interaction_owner = FittedPreprocessor.for_prediction(model).interaction_owners()
        interaction_totals: dict[str, float] = {}
        interaction_signs: dict[str, set[int]] = {}
        for term in model.coefficients.terms:
            if term.term not in interaction_owner:
                continue
            interaction_totals[term.term] = interaction_totals.get(term.term, 0.0) + abs(
                term.coefficient
            )
            interaction_signs.setdefault(term.term, set()).add(1 if term.coefficient >= 0 else -1)

        entries: list[tuple[str, str, float, str]] = []
        for factor_id, importance in totals.items():
            name = next(entry.name for entry in model.feature_schema if entry.factor_id == factor_id)
            direction = _direction(signs.get(factor_id))
            entries.append((name, factor_id, importance, direction))
        for term_name, importance in interaction_totals.items():
            entries.append(
                (term_name, interaction_owner[term_name], importance, _direction(interaction_signs.get(term_name)))
            )
        entries.sort(key=lambda item: item[2], reverse=True)
        report_entries = [
            FeatureImportanceEntry(
                rank=rank,
                feature_name=name,
                factor_id=factor_id,
                importance=float(importance),
                direction=direction,
            )
            for rank, (name, factor_id, importance, direction) in enumerate(entries, start=1)
        ]
        return FeatureImportanceReport(
            model_version_id=model.model_version_id,
            method=ImportanceMethod.COEFFICIENT,
            entries=report_entries,
            generated_at=utcnow(),
            note=(
                "absolute standardized coefficient magnitude summed over responses; "
                "interaction terms are listed separately under their owning factor"
            ),
        )

    def _permutation_importance(self, model: ModelVersion) -> FeatureImportanceReport:
        bundle = self.source.load(model.project_id, model.snapshot_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        prepared = prepare_training_rows(bundle, response_ids)
        rows = list(prepared.rows)
        if not rows:
            raise InsufficientDataError("permutation importance needs measured rows")
        preprocessor = FittedPreprocessor.for_prediction(model)
        baseline_predictions = model_prediction_matrix(
            model, preprocessor, [row.factor_values for row in rows]
        )
        baseline = _macro_rmse(
            response_ids,
            [[row.values[response_id] for row in rows] for response_id in response_ids],
            baseline_predictions,
        )
        rng = np.random.default_rng(int(model.preprocessing_config.random_seed))
        scores: list[tuple[str, str, float]] = []
        for entry in model.feature_schema:
            permutations = rng.permutation(len(rows))
            shuffled_rows = [dict(row.factor_values) for row in rows]
            source_values = [row.factor_values.get(entry.factor_id) for row in rows]
            for position, row in enumerate(shuffled_rows):
                row[entry.factor_id] = source_values[int(permutations[position])]
            predictions = model_prediction_matrix(model, preprocessor, shuffled_rows)
            permuted = _macro_rmse(
                response_ids,
                [[row.values[response_id] for row in rows] for response_id in response_ids],
                predictions,
            )
            scores.append(
                (entry.name, entry.factor_id, float(max(0.0, permuted - baseline)))
            )
        scores.sort(key=lambda item: item[2], reverse=True)
        ranked = [
            FeatureImportanceEntry(
                rank=rank,
                feature_name=name,
                factor_id=factor_id,
                importance=importance,
                direction="n/a",
            )
            for rank, (name, factor_id, importance) in enumerate(scores, start=1)
        ]
        return FeatureImportanceReport(
            model_version_id=model.model_version_id,
            method=ImportanceMethod.PERMUTATION,
            entries=ranked,
            generated_at=utcnow(),
            note="increase in macro RMSE when the factor's values are permuted across formulations",
        )

    def get_coefficient_analysis(self, model_version_id: str) -> CoefficientAnalysis:
        return coefficient_analysis(self._model(model_version_id))

    def analyze_residuals(
        self, model_version_id: str, snapshot_id: str | None = None
    ) -> ResidualAnalysis:
        model = self._model(model_version_id)
        bundle = self.source.load(model.project_id, snapshot_id or model.snapshot_id)
        response_ids = [entry.response_id for entry in model.response_schema]
        rows = list(prepare_training_rows(bundle, response_ids).rows)
        if not rows:
            raise InsufficientDataError("residual analysis needs measured rows")
        return residual_analysis(
            model, FittedPreprocessor.for_prediction(model), rows, response_ids
        )

    def get_factor_impact(
        self, model_version_id: str, response_id: str
    ) -> FactorImpactReport:
        model = self._model(model_version_id)
        return factor_impact(
            model, FittedPreprocessor.for_prediction(model), response_id
        )

    def explain_prediction(self, prediction_id: str) -> PredictionExplanation:
        record = self.get_prediction(prediction_id)
        model = self._model(record.model_version_id)
        adjustments = self._prediction_adjustments.get(prediction_id, ())
        return explain_prediction(
            model,
            FittedPreprocessor.for_prediction(model),
            record,
            adjustments,
        )

    def compare_models(
        self,
        model_ids: Sequence[str],
        metric: MetricName = MetricName.RMSE,
    ) -> ModelComparisonResult:
        """Rank model versions by their recorded validation metrics (no refit)."""

        if len(model_ids) < 2:
            raise ValidationError("model comparison requires at least two models")
        rows: list[dict[str, Any]] = []
        for model_id in dict.fromkeys(model_ids):
            model = self._model(model_id)
            if model.evaluation_metrics is None:
                raise ValidationError(f"model {model_id} has no recorded validation metrics")
            value = _metric_from_metrics(model.evaluation_metrics, metric)
            if value is None:
                raise ValidationError(
                    f"metric {metric.value} is not available for model {model_id}"
                )
            rows.append(
                {
                    "model_version_id": model.model_version_id,
                    "version_label": model.version_label,
                    "status": model.status.value,
                    "metric_value": float(value),
                }
            )
        higher_is_better = metric is MetricName.R2
        rows.sort(key=lambda row: row["metric_value"], reverse=higher_is_better)
        best = rows[0]["metric_value"]
        comparison_rows = [
            ModelComparisonRow(
                model_version_id=row["model_version_id"],
                version_label=row["version_label"],
                status=row["status"],
                metric_value=row["metric_value"],
                rank=rank,
                delta_to_best=(
                    best - row["metric_value"] if higher_is_better else row["metric_value"] - best
                ),
            )
            for rank, row in enumerate(rows, start=1)
        ]
        return ModelComparisonResult(
            metric=metric,
            snapshot_id=None,
            winner_model_id=comparison_rows[0].model_version_id,
            rows=comparison_rows,
            compared_at=utcnow(),
            note="ranked by the validation metrics recorded on each model version",
        )

    # ------------------------------------------------------------------
    # artifacts
    # ------------------------------------------------------------------
    def serialize_model(self, model_version_id: str) -> ModelArtifact:
        model = self._model(model_version_id)
        return build_artifact(model, self._diagnostics.get(model_version_id, {}))

    def deserialize_model(self, payload) -> ModelVersion:  # type: ignore[no-untyped-def]
        artifact = payload.artifact
        project_id = payload.project_id
        label = payload.version_label
        if label and any(
            model.version_label == label
            for model in self.repository.list_for_project(project_id)
        ):
            raise ValidationError(f"version_label {label!r} already exists in this project")
        restored, diagnostics = restore_model(
            artifact,
            project_id=project_id,
            version_label=label,
            next_version_label=self._next_version_label,
        )
        path = self.artifacts.write(project_id, restored.model_version_id, artifact.payload)
        restored = restored.model_copy(update={"artifact_path": path})
        with self._lock:
            self.repository.save(restored)
            if diagnostics:
                self._diagnostics[restored.model_version_id] = diagnostics
        return restored

    def validate_prediction(self, prediction_id: str) -> PredictionValidationResult:
        record = self.get_prediction(prediction_id)
        model = self._model(record.model_version_id)
        preprocessor = FittedPreprocessor.for_prediction(model)
        warning = self._out_of_domain(model, record.input_values, preprocessor)
        violations = check_constraints(model.response_schema, record.predicted_values)
        return PredictionValidationResult(
            prediction_id=record.prediction_id,
            model_version_id=record.model_version_id,
            is_out_of_domain=bool(warning and warning.is_out_of_domain),
            out_of_domain_warning=warning,
            constraint_violation=violations,
            within_specification=not violations and not (warning and warning.is_out_of_domain),
            checked_at=utcnow(),
        )


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _finite(value: float | None) -> float | None:
    if value is None:
        return None
    return float(value) if math.isfinite(float(value)) else None


def _direction(signs: Iterable[int] | None) -> str:
    values = set(signs or ())
    if not values:
        return "n/a"
    if values == {1}:
        return "positive"
    if values == {-1}:
        return "negative"
    return "mixed"


def _macro_adjusted(metrics: Mapping[str, Any]) -> float | None:
    values = [item.adjusted_r2 for item in metrics.values() if item.adjusted_r2 is not None]
    return float(np.mean(values)) if values else None


def _macro_rmse(
    response_ids: Sequence[str],
    actual: Sequence[Sequence[float]],
    predictions: Mapping[str, np.ndarray],
) -> float:
    values: list[float] = []
    for index, response_id in enumerate(response_ids):
        truth = np.asarray(actual[index], dtype=float)
        residual = truth - predictions[response_id]
        values.append(float(np.sqrt(np.mean(residual**2))))
    return float(np.mean(values))


def _metric_from_metrics(metrics: EvaluationMetrics, metric: MetricName) -> float | None:
    if metric is MetricName.RMSE:
        return metrics.rmse_macro
    if metric is MetricName.R2:
        return metrics.r2_macro
    values: list[float] = []
    for item in metrics.response_metrics.values():
        if metric is MetricName.MAE and item.mae is not None:
            values.append(item.mae)
        elif metric is MetricName.MAPE and item.mape is not None:
            values.append(item.mape)
    return float(np.mean(values)) if values else None


__all__ = [
    "ENGINE_VERSION",
    "ModelRepository",
    "InMemoryModelRepository",
    "RegressionEngine",
]
