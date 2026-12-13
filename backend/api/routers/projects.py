"""Project CRUD and detail."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from backend.api import lifecycle
from backend.api.deps import AdaptiveEngineDep, DataEngineDep
from backend.core.contracts.dto import (
    Page,
    ProjectCreate,
    ProjectDetail,
    ProjectSummary,
    ProjectUpdate,
)
from backend.core.contracts.entities import Project
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(prefix="/projects", tags=["projects"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]


@router.post(
    "",
    response_model=Project,
    status_code=status.HTTP_201_CREATED,
    operation_id="projects_create",
)
def create_project(payload: ProjectCreate, data: DataEngineDep) -> Project:
    return data.create_project(payload)


@router.get("", response_model=Page[ProjectSummary], operation_id="projects_list")
def list_projects(
    data: DataEngineDep,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    include_archived: bool = Query(default=False),
) -> Page[ProjectSummary]:
    return data.list_projects(limit=limit, offset=offset, include_archived=include_archived)


@router.get("/{project_id}", response_model=Project, operation_id="projects_get")
def get_project(project_id: ProjectId, data: DataEngineDep) -> Project:
    return data.get_project(project_id)


@router.get(
    "/{project_id}/detail", response_model=ProjectDetail, operation_id="projects_get_detail"
)
def get_project_detail(
    project_id: ProjectId, data: DataEngineDep, adaptive: AdaptiveEngineDep
) -> ProjectDetail:
    detail = data.get_project_detail(project_id)
    active_model_version_id = lifecycle.active_model_version_id(adaptive, project_id)
    return detail.model_copy(update={"active_model_version_id": active_model_version_id})


@router.patch("/{project_id}", response_model=Project, operation_id="projects_update")
def update_project(project_id: ProjectId, payload: ProjectUpdate, data: DataEngineDep) -> Project:
    return data.update_project(project_id, payload)


@router.delete(
    "/{project_id}", status_code=status.HTTP_204_NO_CONTENT, operation_id="projects_delete"
)
def delete_project(project_id: ProjectId, data: DataEngineDep) -> Response:
    data.delete_project(project_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
