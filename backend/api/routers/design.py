"""Design (combination) and measurement endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from backend.api.deps import DataEngineDep
from backend.core.contracts.dto import (
    CombinationBulkResult,
    CombinationBulkUpdate,
    CombinationGenerateRequest,
    CombinationGenerateResult,
    CombinationQuery,
    CombinationUpdate,
    MeasurementBulkCreate,
    MeasurementBulkResult,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    Page,
)
from backend.core.contracts.entities import Combination, Measurement
from backend.core.contracts.enums import DataValueType, ExclusionStatus
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(tags=["design"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
CombinationId = Annotated[str, Path(pattern=ID_PATTERN, description="Combination identifier")]
MeasurementId = Annotated[str, Path(pattern=ID_PATTERN, description="Measurement identifier")]


@router.post(
    "/projects/{project_id}/combinations/generate",
    response_model=CombinationGenerateResult,
    status_code=status.HTTP_201_CREATED,
    operation_id="combinations_generate",
)
def generate_combinations(
    project_id: ProjectId, payload: CombinationGenerateRequest, data: DataEngineDep
) -> CombinationGenerateResult:
    return data.generate_combinations(project_id, payload)


@router.get(
    "/projects/{project_id}/combinations",
    response_model=Page[Combination],
    operation_id="combinations_query",
)
def query_combinations(
    project_id: ProjectId,
    data: DataEngineDep,
    exclusion_status: ExclusionStatus | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Page[Combination]:
    query = CombinationQuery(
        exclusion_status=exclusion_status, search=search, limit=limit, offset=offset
    )
    return data.query_combinations(project_id, query)


@router.get(
    "/combinations/{combination_id}",
    response_model=Combination,
    operation_id="combinations_get",
)
def get_combination(combination_id: CombinationId, data: DataEngineDep) -> Combination:
    return data.get_combination(combination_id)


@router.patch(
    "/combinations/{combination_id}",
    response_model=Combination,
    operation_id="combinations_update",
)
def update_combination(
    combination_id: CombinationId, payload: CombinationUpdate, data: DataEngineDep
) -> Combination:
    return data.update_combination(combination_id, payload)


@router.post(
    "/combinations/bulk-update",
    response_model=CombinationBulkResult,
    operation_id="combinations_bulk_update",
)
def bulk_update_combinations(
    payload: CombinationBulkUpdate, data: DataEngineDep
) -> CombinationBulkResult:
    return data.bulk_update_combinations(payload)


@router.delete(
    "/combinations/{combination_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="combinations_delete",
)
def delete_combination(combination_id: CombinationId, data: DataEngineDep) -> Response:
    data.delete_combination(combination_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/projects/{project_id}/measurements",
    response_model=Page[Measurement],
    operation_id="measurements_query",
)
def query_measurements(
    project_id: ProjectId,
    data: DataEngineDep,
    response_id: str | None = Query(default=None, pattern=ID_PATTERN),
    value_type: DataValueType | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> Page[Measurement]:
    query = MeasurementQuery(
        response_id=response_id, value_type=value_type, limit=limit, offset=offset
    )
    return data.query_measurements(project_id, query)


@router.post(
    "/combinations/{combination_id}/measurements",
    response_model=Measurement,
    status_code=status.HTTP_201_CREATED,
    operation_id="measurements_create",
)
def create_measurement(
    combination_id: CombinationId, payload: MeasurementCreate, data: DataEngineDep
) -> Measurement:
    return data.register_measurement(combination_id, payload)


@router.post(
    "/projects/{project_id}/measurements/bulk",
    response_model=MeasurementBulkResult,
    status_code=status.HTTP_201_CREATED,
    operation_id="measurements_bulk_create",
)
def bulk_create_measurements(
    project_id: ProjectId, payload: MeasurementBulkCreate, data: DataEngineDep
) -> MeasurementBulkResult:
    return data.register_measurements(project_id, payload)


@router.patch(
    "/measurements/{measurement_id}",
    response_model=Measurement,
    operation_id="measurements_update",
)
def update_measurement(
    measurement_id: MeasurementId, payload: MeasurementUpdate, data: DataEngineDep
) -> Measurement:
    return data.update_measurement(measurement_id, payload)


@router.delete(
    "/measurements/{measurement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="measurements_delete",
)
def delete_measurement(measurement_id: MeasurementId, data: DataEngineDep) -> Response:
    data.delete_measurement(measurement_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
