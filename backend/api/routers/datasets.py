"""Dataset import/export, validation and immutable snapshots."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from backend.api.deps import DataEngineDep
from backend.core.contracts.dto import (
    DatasetExportRequest,
    DatasetExportResult,
    DatasetImportRequest,
    DatasetImportResult,
    DatasetValidationReport,
    Page,
    SnapshotCreateRequest,
    SnapshotRestoreRequest,
    SnapshotRestoreResult,
)
from backend.core.contracts.entities import DatasetSnapshot
from backend.core.contracts.errors import PayloadTooLargeError
from backend.core.contracts.ids import ID_PATTERN

router = APIRouter(tags=["datasets"])

ProjectId = Annotated[str, Path(pattern=ID_PATTERN, description="Project identifier")]
SnapshotId = Annotated[str, Path(pattern=ID_PATTERN, description="Snapshot identifier")]

MAX_BASE64_CHARS = 28 * 1024 * 1024


@router.post(
    "/projects/{project_id}/dataset/import",
    response_model=DatasetImportResult,
    operation_id="dataset_import",
)
def import_dataset(
    project_id: ProjectId, payload: DatasetImportRequest, data: DataEngineDep
) -> DatasetImportResult:
    if len(payload.data_base64) > MAX_BASE64_CHARS:
        raise PayloadTooLargeError("import payload exceeds 20 MiB decoded")
    return data.import_dataset(project_id, payload)


@router.post(
    "/projects/{project_id}/dataset/export",
    response_model=DatasetExportResult,
    operation_id="dataset_export",
)
def export_dataset(
    project_id: ProjectId, payload: DatasetExportRequest, data: DataEngineDep
) -> DatasetExportResult:
    return data.export_dataset(project_id, payload)


@router.get(
    "/projects/{project_id}/dataset/validate",
    response_model=DatasetValidationReport,
    operation_id="dataset_validate",
)
def validate_dataset(
    project_id: ProjectId,
    data: DataEngineDep,
    snapshot_id: str | None = Query(default=None, pattern=ID_PATTERN),
) -> DatasetValidationReport:
    return data.validate_dataset(project_id, snapshot_id=snapshot_id)


@router.post(
    "/projects/{project_id}/snapshots",
    response_model=DatasetSnapshot,
    status_code=status.HTTP_201_CREATED,
    operation_id="snapshots_create",
)
def create_snapshot(
    project_id: ProjectId, payload: SnapshotCreateRequest, data: DataEngineDep
) -> DatasetSnapshot:
    return data.create_snapshot(project_id, payload)


@router.get(
    "/projects/{project_id}/snapshots",
    response_model=Page[DatasetSnapshot],
    operation_id="snapshots_list",
)
def list_snapshots(
    project_id: ProjectId,
    data: DataEngineDep,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Page[DatasetSnapshot]:
    return data.list_snapshots(project_id, limit=limit, offset=offset)


@router.get(
    "/snapshots/{snapshot_id}",
    response_model=DatasetSnapshot,
    operation_id="snapshots_get",
)
def get_snapshot(snapshot_id: SnapshotId, data: DataEngineDep) -> DatasetSnapshot:
    return data.get_snapshot(snapshot_id)


@router.post(
    "/snapshots/{snapshot_id}/restore",
    response_model=SnapshotRestoreResult,
    operation_id="snapshots_restore",
)
def restore_snapshot(
    snapshot_id: SnapshotId, payload: SnapshotRestoreRequest, data: DataEngineDep
) -> SnapshotRestoreResult:
    return data.restore_snapshot(snapshot_id, payload)
