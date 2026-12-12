"""Service metadata and health endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request

from backend.core.contracts.dto import HealthStatus, ServiceMeta
from backend.core.contracts.version import (
    API_VERSION,
    CONTRACT_VERSION,
    OPENAPI_VERSION,
    SCHEMA_VERSION,
    SERVICE_NAME,
)

router = APIRouter(tags=["meta"])


@router.get("/meta", response_model=ServiceMeta, operation_id="meta_get")
def get_meta() -> ServiceMeta:
    return ServiceMeta(
        service=SERVICE_NAME,
        contract_version=CONTRACT_VERSION,
        schema_version=SCHEMA_VERSION,
        api_version=API_VERSION,
        openapi_version=OPENAPI_VERSION,
        server_time=datetime.now(timezone.utc),
        closed_network=True,
    )


@router.get("/health", response_model=HealthStatus, operation_id="health_get")
def get_health(request: Request) -> HealthStatus:
    store = request.app.state.store
    return HealthStatus(
        service=SERVICE_NAME,
        contract_version=CONTRACT_VERSION,
        seeded=bool(store.seeded),
        uptime_seconds=store.uptime_seconds(),
    )
