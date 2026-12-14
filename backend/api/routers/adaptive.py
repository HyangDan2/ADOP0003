"""Adaptive engine endpoints (WO-0003 surface).

R1.1 runtime additions (WO-R11-0003) are wired here, not in the engines:

* ``POST /projects/{id}/update-jobs`` goes through the durable ``idempotency_key``
  coordinator, so a replay returns the job that already exists (and answers
  ``X-Idempotent-Replay: true``) instead of starting a second run,
* every lifecycle move mirrors the authoritative WO-0003 status into the model
  registry (:mod:`backend.api.lifecycle_sync`), so one truth survives a restart.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response, status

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

log = logging.getLogger(__name__)

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
ModelId = Annotated[str, Path(pattern=ID_PATTERN, description="Model version identifier")]
JobId = Annotated[str, Path(pattern=ID_PATTERN, description="Update job identifier")]
ResponseId = Annotated[str, Path(pattern=ID_PATTERN, description="Response identifier")]


def _mirror(request: Request, model_version_id: str, *, project_id: str | None = None) -> None:
    """Reflect a lifecycle move into the registry; never fail the request for it.

    The startup reconciliation repairs a missed mirror, so a full disk or a locked
    registry must not turn a successful promotion into a 500.
    """

    sync = getattr(request.app.state, "lifecycle_sync", None)
    if sync is None:
        return
    try:
        sync.after_transition(model_version_id, project_id=project_id)
    except Exception:  # noqa: BLE001 - the next startup reconciles it
        log.warning(
            "lifecycle mirror failed for %s; the startup reconciliation will repair it",
            model_version_id,
            exc_info=True,
        )


@router.post(
    "/projects/{project_id}/update-jobs",
    response_model=UpdateJob,
    status_code=status.HTTP_201_CREATED,
    operation_id="adaptive_request_update",
)
def request_update(
    project_id: ProjectId,
    payload: UpdateRequest,
    adaptive: AdaptiveEngineDep,
    request: Request,
    response: Response,
) -> UpdateJob:
    coordinator = getattr(request.app.state, "idempotency", None)
    if coordinator is None:
        return adaptive.request_update(project_id, payload)
    job, created = coordinator.request_update(project_id, payload)
    if not created:
        response.headers["X-Idempotent-Replay"] = "true"
    return job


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
def train_candidate(job_id: JobId, adaptive: AdaptiveEngineDep, request: Request) -> UpdateJob:
    job = adaptive.train_candidate(job_id)
    # ``auto_promote`` activates inside the job, so the mirror runs after training for
    # the candidate the job produced (and for its project's single-ACTIVE rule).
    if job.candidate_model_id is not None:
        _mirror(request, job.candidate_model_id, project_id=job.project_id)
    return job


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
def validate_candidate(
    model_version_id: ModelId, adaptive: AdaptiveEngineDep, request: Request
) -> ModelVersion:
    model = adaptive.validate_candidate(model_version_id)
    _mirror(request, model_version_id)
    return model


@router.post(
    "/models/{model_version_id}/promote",
    response_model=ModelVersion,
    operation_id="adaptive_promote_model",
)
def promote_model(
    model_version_id: ModelId,
    payload: PromoteModelRequest,
    adaptive: AdaptiveEngineDep,
    request: Request,
) -> ModelVersion:
    model = adaptive.promote_model(model_version_id, payload)
    _mirror(request, model_version_id, project_id=model.project_id)
    return model


@router.post(
    "/models/{model_version_id}/reject",
    response_model=ModelVersion,
    operation_id="adaptive_reject_model",
)
def reject_model(
    model_version_id: ModelId,
    payload: RejectModelRequest,
    adaptive: AdaptiveEngineDep,
    request: Request,
) -> ModelVersion:
    model = adaptive.reject_model(model_version_id, payload)
    _mirror(request, model_version_id)
    return model


@router.post(
    "/projects/{project_id}/models/rollback",
    response_model=RollbackResult,
    operation_id="adaptive_rollback_model",
)
def rollback_model(
    project_id: ProjectId,
    payload: RollbackModelRequest,
    adaptive: AdaptiveEngineDep,
    request: Request,
) -> RollbackResult:
    result = adaptive.rollback_model(project_id, payload)
    _mirror(request, result.active_model_version_id, project_id=project_id)
    return result
