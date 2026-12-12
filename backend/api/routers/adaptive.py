"""Adaptive engine endpoints (WO-0003 surface)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from backend.api.deps import AdaptiveEngineDep
from backend.core.contracts.dto import (
    CombinationImpactReport,
    CombinationImpactRequest,
    ModelComparisonRequest,
    ModelComparisonResult,
    PromoteModelRequest,
    RejectModelRequest,
    RollbackModelRequest,
    RollbackResult,
    UpdateJobList,
    UpdateRequest,
    WeightDeltaReport,
    WeightDeltaRequest,
)
from backend.core.contracts.entities import ModelVersion, UpdateJob
from backend.core.contracts.enums import ImpactStrategy
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(tags=["adaptive"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
ModelId = Annotated[str, Path(pattern=ID_PATTERN, description="Model version identifier")]
JobId = Annotated[str, Path(pattern=ID_PATTERN, description="Update job identifier")]
ResponseId = Annotated[str, Path(pattern=ID_PATTERN, description="Response identifier")]


@router.post(
    "/projects/{project_id}/update-jobs",
    response_model=UpdateJob,
    status_code=status.HTTP_201_CREATED,
    operation_id="adaptive_request_update",
)
def request_update(
    project_id: ProjectId, payload: UpdateRequest, adaptive: AdaptiveEngineDep
) -> UpdateJob:
    return adaptive.request_update(project_id, payload)


@router.get(
    "/projects/{project_id}/update-jobs",
    response_model=UpdateJobList,
    operation_id="adaptive_update_history",
)
def get_update_history(
    project_id: ProjectId,
    adaptive: AdaptiveEngineDep,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> UpdateJobList:
    return adaptive.get_update_history(project_id, limit=limit, offset=offset)


@router.get(
    "/update-jobs/{job_id}", response_model=UpdateJob, operation_id="adaptive_job_status"
)
def get_job_status(job_id: JobId, adaptive: AdaptiveEngineDep) -> UpdateJob:
    return adaptive.get_job_status(job_id)


@router.post(
    "/update-jobs/{job_id}/train",
    response_model=UpdateJob,
    operation_id="adaptive_train_candidate",
)
def train_candidate(job_id: JobId, adaptive: AdaptiveEngineDep) -> UpdateJob:
    return adaptive.train_candidate(job_id)


@router.post(
    "/models/compare",
    response_model=ModelComparisonResult,
    operation_id="adaptive_compare_models",
)
def compare_models(
    payload: ModelComparisonRequest, adaptive: AdaptiveEngineDep
) -> ModelComparisonResult:
    return adaptive.compare_models(payload)


@router.get(
    "/models/{model_version_id}/weight-delta",
    response_model=WeightDeltaReport,
    operation_id="adaptive_weight_delta",
)
def analyze_weight_delta(
    model_version_id: ModelId,
    adaptive: AdaptiveEngineDep,
    base_model_version_id: str = Query(pattern=ID_PATTERN),
    response_id: str | None = Query(default=None, pattern=ID_PATTERN),
    top_n: int = Query(default=20, ge=1, le=200),
) -> WeightDeltaReport:
    return adaptive.analyze_weight_delta(
        WeightDeltaRequest(
            candidate_model_id=model_version_id,
            base_model_version_id=base_model_version_id,
            response_id=response_id,
            top_n=top_n,
        )
    )


@router.get(
    "/models/{model_version_id}/combination-impact",
    response_model=CombinationImpactReport,
    operation_id="adaptive_combination_impact",
)
def analyze_combination_impact(
    model_version_id: ModelId,
    adaptive: AdaptiveEngineDep,
    response_id: str = Query(pattern=ID_PATTERN, description="Response to analyse"),
    factor_id: str | None = Query(default=None, pattern=ID_PATTERN),
    top_n: int = Query(default=10, ge=1, le=100),
    strategy: ImpactStrategy = Query(default=ImpactStrategy.MAIN_EFFECT),
) -> CombinationImpactReport:
    return adaptive.analyze_combination_impact(
        CombinationImpactRequest(
            model_version_id=model_version_id,
            response_id=response_id,
            factor_id=factor_id,
            top_n=top_n,
            strategy=strategy,
        )
    )


@router.post(
    "/models/{model_version_id}/validate",
    response_model=ModelVersion,
    operation_id="adaptive_validate_candidate",
)
def validate_candidate(model_version_id: ModelId, adaptive: AdaptiveEngineDep) -> ModelVersion:
    return adaptive.validate_candidate(model_version_id)


@router.post(
    "/models/{model_version_id}/promote",
    response_model=ModelVersion,
    operation_id="adaptive_promote_model",
)
def promote_model(
    model_version_id: ModelId, payload: PromoteModelRequest, adaptive: AdaptiveEngineDep
) -> ModelVersion:
    return adaptive.promote_model(model_version_id, payload)


@router.post(
    "/models/{model_version_id}/reject",
    response_model=ModelVersion,
    operation_id="adaptive_reject_model",
)
def reject_model(
    model_version_id: ModelId, payload: RejectModelRequest, adaptive: AdaptiveEngineDep
) -> ModelVersion:
    return adaptive.reject_model(model_version_id, payload)


@router.post(
    "/projects/{project_id}/models/rollback",
    response_model=RollbackResult,
    operation_id="adaptive_rollback_model",
)
def rollback_model(
    project_id: ProjectId, payload: RollbackModelRequest, adaptive: AdaptiveEngineDep
) -> RollbackResult:
    return adaptive.rollback_model(project_id, payload)
