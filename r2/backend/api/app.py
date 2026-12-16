"""R2 B0.1 — reference API (four screens + contract tests).

Same origin serves the built prototype and ``/api/v2`` so the offline package has
no separate frontend server. Every number the prototype displays comes from these
endpoints; the UI computes no price and no total.

Since Gate B (WO-R2-B01-0001) the state behind these endpoints is a SQLite file:
``create_app`` opens the store for the requested data mode, binds the persistent
engine and hands the same engine object to every route, so 수정 → 가격 갱신 → 복원
each commit as one transaction and survive a process restart. The demo (synthetic)
and operational databases are two files in two directories (``storage/paths.py``);
this module never chooses one implicitly beyond the ``demo`` default.
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..core.contracts.dto import (
    BomReplaceRequest,
    BomReplaceResponse,
    BulkPriceRequest,
    BulkPriceResponse,
    DashboardResponse,
    EstimateResponse,
    HealthResponse,
    ImportRequest,
    MetaInfo,
    PartCreateRequest,
    PartDetailResponse,
    PartListResponse,
    PriceTrendSeries,
    ProductCreateRequest,
    ProductDetailResponse,
    ProductListResponse,
    RefreshRequest,
    RefreshResponse,
    RegisterPriceRequest,
    RegisterPriceResponse,
    RestoreRequest,
    RestoreResponse,
    SpecPriceTable,
    SpecQuery,
    UpdateDetailResponse,
    UpdateListResponse,
)
from ..core.contracts.entities import Part
from ..core.contracts.enums import UpdateKind
from ..core.contracts.version import API_PREFIX, CONTRACT_VERSION, PRODUCT_VERSION, SCHEMA_VERSION
from ..service.engine import ConflictError, NotFoundError
from ..service.transfer import decode_base64, parse_rows, price_workbook, product_workbook
from ..storage.paths import DataMode, StoragePaths
from ..storage.persistent_engine import PersistentCostIntelligenceEngine
from ..storage.store import SqliteStore

FIXTURE = Path(__file__).resolve().parents[1] / "mock" / "fixtures" / "dataset.json"
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
DEMO_RESET_ENV = "R2_DEMO_RESET"


def load_dataset(path: Path | None = None) -> dict[str, Any]:
    target = Path(os.environ.get("R2_DATASET", "")) if os.environ.get("R2_DATASET") else (path or FIXTURE)
    return json.loads(Path(target).read_text(encoding="utf-8"))


def _demo_reset_requested() -> bool:
    return str(os.environ.get(DEMO_RESET_ENV, "")).strip().lower() in {"1", "true", "yes", "on"}


def open_runtime(
    dataset_path: Path | None = None,
    *,
    data_dir: str | Path | None = None,
    data_mode: str | DataMode | None = None,
    storage_paths: StoragePaths | None = None,
    store: SqliteStore | None = None,
    demo_reset: bool | None = None,
) -> tuple[SqliteStore, PersistentCostIntelligenceEngine]:
    """Open the store for one data mode and bind the engine to it.

    ``data_mode``/``data_dir`` (or ``R2_DATA_MODE``/``R2_DATA_DIR``) select the
    physical file; the demo database is seeded with the committed synthetic dataset
    the first time it is opened, the operational database never is. Passing ``store``
    reuses an already opened file (its own mode wins over ``data_mode``).
    ``demo_reset`` (default: the ``R2_DEMO_RESET`` env flag) drops the demo store's
    rows and re-seeds the sample dataset — "샘플 초기화" for the whole demo product, so
    the update history and BOM edits go back to the baseline together.
    """
    opened = store
    if opened is None:
        opened = SqliteStore.open(storage_paths or StoragePaths.resolve(data_dir, data_mode))
    dataset = load_dataset(dataset_path)
    reset = _demo_reset_requested() if demo_reset is None else bool(demo_reset)
    if reset and opened.mode is DataMode.DEMO:
        opened.reset_demo(dataset)
    engine = PersistentCostIntelligenceEngine(opened, dataset)
    return opened, engine


def create_app(
    dataset_path: Path | None = None,
    *,
    serve_ui: bool = True,
    data_dir: str | Path | None = None,
    data_mode: str | DataMode | None = None,
    storage_paths: StoragePaths | None = None,
    store: SqliteStore | None = None,
    demo_reset: bool | None = None,
) -> FastAPI:
    opened_store, engine = open_runtime(
        dataset_path,
        data_dir=data_dir,
        data_mode=data_mode,
        storage_paths=storage_paths,
        store=store,
        demo_reset=demo_reset,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            opened_store.close()

    app = FastAPI(
        title="ADOP0003 R2 B0.1 — Cost Intelligence & Adaptive Pricing Engine",
        version=PRODUCT_VERSION,
        description="부품 사양·단가 데이터베이스, 적응형 단가 예측, 제품 BOM 재료비 산출 (SQLite 영속화).",
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.store = opened_store
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5175", "http://localhost:5175"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(NotFoundError)
    async def _not_found(request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": "not_found", "detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def _conflict(request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": "conflict", "detail": str(exc)})

    @app.exception_handler(ValueError)
    async def _invalid(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"error": "validation_error", "detail": str(exc)})

    # -- meta ---------------------------------------------------------------
    @app.get(f"{API_PREFIX}/meta/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            product_version=PRODUCT_VERSION,
            schema_version=SCHEMA_VERSION,
            contract_version=CONTRACT_VERSION,
            dataset=engine.dataset_info(),
        )

    @app.get(f"{API_PREFIX}/meta", response_model=MetaInfo)
    def meta() -> MetaInfo:
        return engine.meta()

    # -- dashboard ----------------------------------------------------------
    @app.get(f"{API_PREFIX}/dashboard", response_model=DashboardResponse)
    def dashboard(model_id: str | None = Query(default=None)) -> DashboardResponse:
        return engine.dashboard(model_id)

    # -- parts --------------------------------------------------------------
    @app.get(f"{API_PREFIX}/parts", response_model=PartListResponse)
    def list_parts(
        q: str | None = Query(default=None),
        category: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        sort: str = Query(default="name"),
    ) -> PartListResponse:
        return engine.list_parts(q=q, category=category, limit=limit, offset=offset, sort=sort)

    @app.post(f"{API_PREFIX}/parts", response_model=Part, status_code=201)
    def create_part(request: PartCreateRequest) -> Part:
        return engine.create_part(request)

    @app.get(f"{API_PREFIX}/parts/{{ref}}", response_model=PartDetailResponse)
    def part_detail(ref: str) -> PartDetailResponse:
        return engine.part_detail(ref)

    @app.get(f"{API_PREFIX}/parts/{{ref}}/price-table", response_model=SpecPriceTable)
    def price_table(ref: str) -> SpecPriceTable:
        return engine.spec_price_table(ref)

    @app.get(f"{API_PREFIX}/parts/{{ref}}/price-trend", response_model=PriceTrendSeries)
    def price_trend(ref: str) -> PriceTrendSeries:
        return engine.price_trend(ref)

    @app.post(f"{API_PREFIX}/parts/{{ref}}/estimate", response_model=EstimateResponse)
    def estimate(ref: str, request: SpecQuery) -> EstimateResponse:
        return engine.estimate(ref, request.spec_values)

    @app.post(f"{API_PREFIX}/parts/{{ref}}/prices", response_model=RegisterPriceResponse, status_code=201)
    def register_price(ref: str, request: RegisterPriceRequest) -> RegisterPriceResponse:
        return engine.register_price(ref, request)

    @app.post(f"{API_PREFIX}/prices/bulk", response_model=BulkPriceResponse)
    def bulk_prices(request: BulkPriceRequest) -> BulkPriceResponse:
        return engine.bulk_prices(request)

    @app.post(f"{API_PREFIX}/prices/import", response_model=BulkPriceResponse)
    def import_prices(request: ImportRequest) -> BulkPriceResponse:
        rows, errors = parse_rows(decode_base64(request.data_base64), fmt=request.format, parts=engine.parts)
        if not rows:
            return BulkPriceResponse(
                batch_id="BATCH-EMPTY",
                dry_run=request.dry_run,
                rows_read=0,
                applied=0,
                revised=0,
                skipped_duplicates=0,
                rejected=len(errors),
                errors=tuple(errors),
            )
        result = engine.bulk_prices(
            BulkPriceRequest(rows=tuple(rows), dry_run=request.dry_run, source="import"),
            kind=UpdateKind.PRICE_IMPORT,
            extra_rejected=len(errors),
        )
        if errors:
            result = result.model_copy(update={"errors": tuple(errors) + result.errors})
        return result

    @app.get(f"{API_PREFIX}/prices/export")
    def export_prices() -> Response:
        rows = []
        for part in engine.parts.values():
            detail = engine.part_detail(part.part_id)
            if detail.latest_price is None:
                continue
            table = engine.spec_price_table(part.part_id)
            rows.append(
                {
                    "code": part.code,
                    "name": part.name,
                    "category": part.category,
                    "spec": _spec_text(table.rows[0].spec_values) if table.rows else "",
                    "price": detail.latest_price,
                    "currency": part.default_currency,
                    "price_unit": part.default_price_unit,
                    "effective_from": detail.latest_effective_from,
                    "count": detail.observation_count,
                }
            )
        content = price_workbook(rows)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="adop0003-r2-b01-prices.xlsx"'},
        )

    # -- products -----------------------------------------------------------
    @app.get(f"{API_PREFIX}/products", response_model=ProductListResponse)
    def list_products(
        limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)
    ) -> ProductListResponse:
        return engine.list_products(limit=limit, offset=offset)

    @app.post(f"{API_PREFIX}/products", response_model=ProductDetailResponse, status_code=201)
    def create_product(request: ProductCreateRequest) -> ProductDetailResponse:
        return engine.create_product(request)

    @app.get(f"{API_PREFIX}/products/{{ref}}", response_model=ProductDetailResponse)
    def product_detail(ref: str) -> ProductDetailResponse:
        return engine.product_detail(ref)

    @app.put(f"{API_PREFIX}/products/{{ref}}/bom", response_model=BomReplaceResponse)
    def replace_bom(ref: str, request: BomReplaceRequest) -> BomReplaceResponse:
        return engine.replace_bom(ref, request)

    @app.get(f"{API_PREFIX}/products/{{ref}}/export")
    def export_product(ref: str) -> Response:
        detail = engine.product_detail(ref)
        content = product_workbook(detail.product.name, detail.cost)
        filename = f"adop0003-r2-b01-{detail.product.code}.xlsx"
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # -- pricing refresh / scenarios ---------------------------------------
    @app.post(f"{API_PREFIX}/pricing/refresh", response_model=RefreshResponse)
    def refresh(request: RefreshRequest | None = Body(default=None)) -> RefreshResponse:
        payload = request or RefreshRequest()
        return engine.refresh(payload.part_ids, dry_run=payload.dry_run)

    @app.get(f"{API_PREFIX}/scenarios")
    def scenarios() -> dict[str, Any]:
        return {"items": engine.scenarios(), "pending": engine.pending()}

    @app.post(f"{API_PREFIX}/scenarios/{{scenario_id}}/stage")
    def stage_scenario(scenario_id: str) -> dict[str, Any]:
        return engine.stage_scenario(scenario_id)

    @app.delete(f"{API_PREFIX}/scenarios/pending", status_code=204)
    def clear_pending() -> Response:
        engine.clear_pending()
        return Response(status_code=204)

    # -- updates ------------------------------------------------------------
    @app.get(f"{API_PREFIX}/updates", response_model=UpdateListResponse)
    def list_updates(
        limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)
    ) -> UpdateListResponse:
        return engine.list_updates(limit=limit, offset=offset)

    @app.get(f"{API_PREFIX}/updates/{{update_id}}", response_model=UpdateDetailResponse)
    def update_detail(update_id: str) -> UpdateDetailResponse:
        return engine.update_detail(update_id)

    @app.post(f"{API_PREFIX}/updates/{{update_id}}/restore", response_model=RestoreResponse)
    def restore(update_id: str, request: RestoreRequest | None = Body(default=None)) -> RestoreResponse:
        return engine.restore(update_id, (request.reason if request else "") or "")

    # -- UI ----------------------------------------------------------------
    if serve_ui and FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="ui")
    elif serve_ui:  # pragma: no cover - developer convenience before the first build
        @app.get("/")
        def ui_missing() -> dict[str, str]:
            return {
                "status": "ui_not_built",
                "hint": "cd r2/frontend && npm run build (dist is generated, not committed)",
                "api": f"{API_PREFIX}/docs",
            }

    return app


def _spec_text(spec_values: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(spec_values.items()))


app = None  # populated by `uvicorn r2.backend.api.app:create_app --factory`
