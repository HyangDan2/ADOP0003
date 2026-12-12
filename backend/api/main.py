"""FastAPI application factory for the ADOP0003 (AMRE) contract lock.

Run locally (closed network):

    uvicorn backend.api.main:create_app --factory --host 127.0.0.1 --port 8000

The API is wired to the in-memory mock engines so that WO-0004 can develop against
a live contract before WO-0001~0003 land. Replace ``app.state.data`` /
``app.state.regression`` / ``app.state.adaptive`` with the real engines; no route
change is required.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.core.contracts.errors import (
    AMREError,
    ErrorCode,
    ErrorDetail,
    ErrorResponse,
    error_response,
)
from backend.core.contracts.version import (
    API_PREFIX,
    CONTRACT_VERSION,
    OPENAPI_VERSION,
    SCHEMA_VERSION,
    SERVICE_DESCRIPTION,
    SERVICE_NAME,
    SERVICE_TITLE,
)

from .mock.adaptive_engine import MockAdaptiveEngine
from .mock.data_engine import InMemoryDataEngine
from .mock.regression_engine import MockRegressionEngine
from .mock.seed import seed_store
from .mock.store import Store
from .routers import adaptive, datasets, design, meta, models, projects, schema

COMMON_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "Malformed request"},
    404: {"model": ErrorResponse, "description": "Resource not found"},
    409: {"model": ErrorResponse, "description": "Conflict or invalid state transition"},
    413: {"model": ErrorResponse, "description": "Payload too large"},
    422: {"model": ErrorResponse, "description": "Contract or constraint violation"},
}

TAGS_METADATA = [
    {"name": "meta", "description": "계약 버전과 서비스 상태"},
    {"name": "projects", "description": "AO0003 프로젝트"},
    {"name": "schema", "description": "인자(X)와 응답(Y) 정의 — WO-0001"},
    {"name": "design", "description": "배합 설계와 측정값 — WO-0001"},
    {"name": "datasets", "description": "가져오기/내보내기, 검증, 스냅샷 — WO-0001"},
    {"name": "regression", "description": "모델 적합·예측·평가 — WO-0002"},
    {"name": "adaptive", "description": "업데이트 작업·승격·롤백 — WO-0003"},
]


def _seed_enabled(explicit: bool | None) -> bool:
    if explicit is not None:
        return explicit
    value = os.environ.get("AMRE_SEED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def create_app(seed: bool | None = None) -> FastAPI:
    app = FastAPI(
        title=SERVICE_TITLE,
        description=SERVICE_DESCRIPTION,
        version=SCHEMA_VERSION,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        openapi_tags=TAGS_METADATA,
        responses=COMMON_RESPONSES,
    )
    app.openapi_version = OPENAPI_VERSION
    app.servers = [{"url": "/", "description": "same-origin (closed network only)"}]

    store = Store()
    if _seed_enabled(seed):
        seed_store(store)
    data_engine = InMemoryDataEngine(store)
    regression_engine = MockRegressionEngine(store, data_engine)
    adaptive_engine = MockAdaptiveEngine(store, data_engine, regression_engine)
    app.state.store = store
    app.state.data = data_engine
    app.state.regression = regression_engine
    app.state.adaptive = adaptive_engine

    origins = [
        origin.strip()
        for origin in os.environ.get(
            "AMRE_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Contract-Version", "X-Request-ID"],
    )

    @app.middleware("http")
    async def contract_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Contract-Version"] = CONTRACT_VERSION
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(AMREError)
    async def amre_error_handler(request: Request, exc: AMREError) -> JSONResponse:
        body = exc.to_response(getattr(request.state, "request_id", None))
        return JSONResponse(status_code=exc.http_status, content=body.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in error.get("loc", ()) if part != "body"),
                reason=str(error.get("msg", "invalid value")),
            )
            for error in exc.errors()
        ]
        body = error_response(
            ErrorCode.VALIDATION_ERROR,
            "request does not satisfy the frozen contract",
            details=details,
            request_id=getattr(request.state, "request_id", None),
        )
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    @app.exception_handler(PydanticValidationError)
    async def pydantic_error_handler(
        request: Request, exc: PydanticValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                field=".".join(str(part) for part in error.get("loc", ())),
                reason=str(error.get("msg", "invalid value")),
            )
            for error in exc.errors()
        ]
        body = error_response(
            ErrorCode.VALIDATION_ERROR,
            "value does not satisfy the frozen contract",
            details=details,
            request_id=getattr(request.state, "request_id", None),
        )
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = ErrorCode.NOT_FOUND if exc.status_code == 404 else ErrorCode.VALIDATION_ERROR
        body = error_response(
            code,
            str(exc.detail),
            request_id=getattr(request.state, "request_id", None),
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        body = error_response(
            ErrorCode.INTERNAL_ERROR,
            "internal error",
            request_id=getattr(request.state, "request_id", None),
        )
        return JSONResponse(status_code=500, content=body.model_dump(mode="json"))

    for router in (
        meta.router,
        projects.router,
        schema.router,
        design.router,
        datasets.router,
        models.router,
        adaptive.router,
    ):
        app.include_router(router, prefix=API_PREFIX, responses=COMMON_RESPONSES)

    return app
