"""Factor and response schema endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Response, status

from backend.api.deps import DataEngineDep
from backend.core.contracts.dto import FactorCreate, FactorUpdate, ResponseCreate, ResponseUpdate
from backend.core.contracts.entities import Factor, Response as ResponseModel
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(tags=["schema"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
FactorId = Annotated[str, Path(pattern=ID_PATTERN, description="Factor identifier")]
ResponseId = Annotated[str, Path(pattern=ID_PATTERN, description="Response identifier")]


@router.get(
    "/projects/{project_id}/factors",
    response_model=list[Factor],
    operation_id="factors_list",
)
def list_factors(project_id: ProjectId, data: DataEngineDep) -> list[Factor]:
    return data.list_factors(project_id)


@router.post(
    "/projects/{project_id}/factors",
    response_model=Factor,
    status_code=status.HTTP_201_CREATED,
    operation_id="factors_create",
)
def create_factor(project_id: ProjectId, payload: FactorCreate, data: DataEngineDep) -> Factor:
    return data.define_factor(project_id, payload)


@router.patch("/factors/{factor_id}", response_model=Factor, operation_id="factors_update")
def update_factor(factor_id: FactorId, payload: FactorUpdate, data: DataEngineDep) -> Factor:
    return data.update_factor(factor_id, payload)


@router.delete(
    "/factors/{factor_id}", status_code=status.HTTP_204_NO_CONTENT, operation_id="factors_delete"
)
def delete_factor(factor_id: FactorId, data: DataEngineDep) -> Response:
    data.delete_factor(factor_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/projects/{project_id}/responses",
    response_model=list[ResponseModel],
    operation_id="responses_list",
)
def list_responses(project_id: ProjectId, data: DataEngineDep) -> list[ResponseModel]:
    return data.list_responses(project_id)


@router.post(
    "/projects/{project_id}/responses",
    response_model=ResponseModel,
    status_code=status.HTTP_201_CREATED,
    operation_id="responses_create",
)
def create_response(
    project_id: ProjectId, payload: ResponseCreate, data: DataEngineDep
) -> ResponseModel:
    return data.define_response(project_id, payload)


@router.patch("/responses/{response_id}", response_model=ResponseModel, operation_id="responses_update")
def update_response(
    response_id: ResponseId, payload: ResponseUpdate, data: DataEngineDep
) -> ResponseModel:
    return data.update_response(response_id, payload)


@router.delete(
    "/responses/{response_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="responses_delete",
)
def delete_response(response_id: ResponseId, data: DataEngineDep) -> Response:
    data.delete_response(response_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
