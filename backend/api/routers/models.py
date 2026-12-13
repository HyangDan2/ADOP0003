"""Regression engine endpoints (WO-0002 surface)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from backend.api import lifecycle
from backend.api.deps import AdaptiveEngineDep, RegressionEngineDep
from backend.core.contracts.dto import (
    BatchPredictRequest,
    BatchPredictionResult,
    EvaluateModelRequest,
    EvaluationReport,
    FeatureImportanceReport,
    FitModelRequest,
    ModelArtifact,
    ModelDeserializeRequest,
    ModelList,
    Page,
    PredictRequest,
    PredictionValidationResult,
)
from backend.core.contracts.entities import (
    ModelCoefficients,
    ModelVersion,
    PredictionRecord,
)
from backend.core.contracts.enums import ImportanceMethod, ModelLifecycleStatus
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(tags=["regression"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
ModelId = Annotated[str, Path(pattern=ID_PATTERN, description="Model version identifier")]
PredictionId = Annotated[str, Path(pattern=ID_PATTERN, description="Prediction identifier")]


@router.post(
    "/projects/{project_id}/models/fit",
    response_model=ModelVersion,
    status_code=status.HTTP_201_CREATED,
    operation_id="models_fit",
)
def fit_model(
    project_id: ProjectId, payload: FitModelRequest, regression: RegressionEngineDep
) -> ModelVersion:
    return regression.fit_model(project_id, payload)


@router.get(
    "/projects/{project_id}/models",
    response_model=Page[ModelVersion],
    operation_id="models_list",
)
def list_models(
    project_id: ProjectId,
    regression: RegressionEngineDep,
    adaptive: AdaptiveEngineDep,
    status_filter: ModelLifecycleStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Page[ModelVersion]:
    return lifecycle.list_models(
        regression,
        adaptive,
        project_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )


@router.get("/models/{model_version_id}", response_model=ModelVersion, operation_id="models_get")
def get_model(
    model_version_id: ModelId,
    regression: RegressionEngineDep,
    adaptive: AdaptiveEngineDep,
) -> ModelVersion:
    return lifecycle.get_model(regression, adaptive, model_version_id)


@router.post(
    "/models/{model_version_id}/predict",
    response_model=PredictionRecord,
    status_code=status.HTTP_201_CREATED,
    operation_id="models_predict",
)
def predict(
    model_version_id: ModelId, payload: PredictRequest, regression: RegressionEngineDep
) -> PredictionRecord:
    return regression.predict(model_version_id, payload)


@router.post(
    "/models/{model_version_id}/predict/batch",
    response_model=BatchPredictionResult,
    status_code=status.HTTP_201_CREATED,
    operation_id="models_batch_predict",
)
def batch_predict(
    model_version_id: ModelId,
    payload: BatchPredictRequest,
    regression: RegressionEngineDep,
) -> BatchPredictionResult:
    return regression.batch_predict(model_version_id, payload)


@router.post(
    "/models/{model_version_id}/evaluate",
    response_model=EvaluationReport,
    operation_id="models_evaluate",
)
def evaluate_model(
    model_version_id: ModelId, payload: EvaluateModelRequest, regression: RegressionEngineDep
) -> EvaluationReport:
    return regression.evaluate_model(model_version_id, payload)


@router.get(
    "/models/{model_version_id}/coefficients",
    response_model=ModelCoefficients,
    operation_id="models_get_coefficients",
)
def get_coefficients(
    model_version_id: ModelId, regression: RegressionEngineDep
) -> ModelCoefficients:
    return regression.get_coefficients(model_version_id)


@router.get(
    "/models/{model_version_id}/feature-importance",
    response_model=FeatureImportanceReport,
    operation_id="models_get_feature_importance",
)
def get_feature_importance(
    model_version_id: ModelId,
    regression: RegressionEngineDep,
    method: ImportanceMethod = Query(default=ImportanceMethod.COEFFICIENT),
) -> FeatureImportanceReport:
    return regression.get_feature_importance(model_version_id, method)


@router.get(
    "/predictions/{prediction_id}",
    response_model=PredictionRecord,
    operation_id="predictions_get",
)
def get_prediction(
    prediction_id: PredictionId, regression: RegressionEngineDep
) -> PredictionRecord:
    return regression.get_prediction(prediction_id)


@router.post(
    "/predictions/{prediction_id}/validate",
    response_model=PredictionValidationResult,
    operation_id="predictions_validate",
)
def validate_prediction(
    prediction_id: PredictionId, regression: RegressionEngineDep
) -> PredictionValidationResult:
    return regression.validate_prediction(prediction_id)


@router.post(
    "/models/{model_version_id}/serialize",
    response_model=ModelArtifact,
    operation_id="models_serialize",
)
def serialize_model(model_version_id: ModelId, regression: RegressionEngineDep) -> ModelArtifact:
    return regression.serialize_model(model_version_id)


@router.post(
    "/models/deserialize",
    response_model=ModelVersion,
    status_code=status.HTTP_201_CREATED,
    operation_id="models_deserialize",
)
def deserialize_model(
    payload: ModelDeserializeRequest, regression: RegressionEngineDep
) -> ModelVersion:
    return regression.deserialize_model(payload)
