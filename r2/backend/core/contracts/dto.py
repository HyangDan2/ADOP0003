"""R2 B0.1 frozen contract — requests and responses (wire DTOs).

The request shapes are what the four screens are allowed to send; anything that
would need a statistical setting (algorithm, CV, degree, learning rate) is
deliberately absent (WO-R2-B01-0003 §4).
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import Field, model_validator

from .entities import (
    AttentionRow,
    BomLineCost,
    BomLineDelta,
    CostComposition,
    CostSnapshot,
    CurrencyCode,
    ImportRowError,
    KpiSet,
    MaterialCost,
    ModelMetrics,
    ObservationState,
    Part,
    PartChangeRow,
    PriceBasis,
    PriceObservation,
    PriceQuote,
    PricingModel,
    ProductCostDelta,
    ProductModel,
    SpecDefinition,
    SpecKey,
    SpecValue,
    TrendPoint,
    UnitCode,
    UpdateEvent,
    UpdateKind,
    UpdateStatus,
    _Strict,
    PartCode,
)

QUERY_SORTS = ("name", "updated_at", "latest_price", "observation_count")


class PageMeta(_Strict):
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class PageQuery(_Strict):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


# ---------------------------------------------------------------------------
# meta
# ---------------------------------------------------------------------------


class DatasetInfo(_Strict):
    """Which dataset the running instance serves. Sample data is always labelled."""

    origin: str
    parts: int = Field(ge=0)
    price_observations: int = Field(ge=0)
    product_models: int = Field(ge=0)
    scenarios: int = Field(ge=0)
    generated_at: datetime | None = None


class HealthResponse(_Strict):
    status: str
    product_version: str
    schema_version: str
    contract_version: str
    dataset: DatasetInfo


class MetaInfo(_Strict):
    product_generation: str
    product_version: str
    schema_version: str
    contract_version: str
    api_prefix: str
    menus: tuple[str, ...]
    dataset: DatasetInfo
    capabilities: tuple[str, ...]
    limits: dict[str, int]


# ---------------------------------------------------------------------------
# 대시보드
# ---------------------------------------------------------------------------


class DashboardResponse(_Strict):
    summary: KpiSet
    product_costs: tuple["ProductCostBarOut", ...]
    cost_composition: CostComposition | None = None
    price_change_top_parts: tuple[PartChangeRow, ...] = ()
    attention_parts: tuple[AttentionRow, ...] = ()
    observation_trend: tuple[TrendPoint, ...] = ()
    generated_at: datetime


class ProductCostBarOut(_Strict):
    product_model_id: str
    name: str
    currency: CurrencyCode
    total_material_cost: float | None = Field(default=None, ge=0)
    previous_total: float | None = Field(default=None, ge=0)
    delta_pct: float | None = None
    completeness: str


# ---------------------------------------------------------------------------
# 부품 DB
# ---------------------------------------------------------------------------


class PartListItem(_Strict):
    part_id: str
    code: str
    name: str
    category: str
    spec_count: int = Field(ge=0)
    observation_count: int = Field(ge=0)
    latest_price: float | None = Field(default=None, gt=0)
    currency: CurrencyCode | None = None
    latest_effective_from: date | None = None
    model_status: str = "none"
    last_known_issue: str | None = None
    updated_at: datetime


class PartListResponse(_Strict):
    items: tuple[PartListItem, ...]
    page: PageMeta
    categories: tuple[str, ...] = ()


class SpecPriceRow(_Strict):
    observation_id: str
    spec_values: dict[SpecKey, SpecValue]
    unit_price: float = Field(gt=0)
    currency: CurrencyCode
    price_unit: UnitCode
    effective_from: date
    recorded_at: datetime
    revision_no: int = Field(ge=1)
    source: str
    state: ObservationState
    #: PO policy 3 — keep the 적용일 visible and mark an old or not-yet-effective price
    #: instead of inventing an expiry date.
    in_effect: bool = True
    age_days: int | None = Field(default=None, ge=0)
    stale: bool = False


class SpecPriceTable(_Strict):
    part_id: str
    currency: CurrencyCode
    price_unit: UnitCode
    spec_definitions: tuple[SpecDefinition, ...]
    rows: tuple[SpecPriceRow, ...]
    distinct_spec_count: int = Field(ge=0)


class PriceTrendPoint(_Strict):
    effective_from: date
    unit_price: float = Field(gt=0)
    observation_id: str


class PriceTrendSeries(_Strict):
    part_id: str
    currency: CurrencyCode
    price_unit: UnitCode
    points: tuple[PriceTrendPoint, ...] = ()
    model_status: str = "none"
    model_rmse: float | None = Field(default=None, ge=0)
    model_observation_count: int = Field(default=0, ge=0)


class PricingModelSummary(_Strict):
    """Diagnostics-only projection. The normal screens never ask for it."""

    model_id: str
    trained_at: datetime
    metrics: ModelMetrics
    feature_keys: tuple[str, ...]


class PartDetailResponse(_Strict):
    part: Part
    observation_count: int = Field(ge=0)
    latest_price: float | None = Field(default=None, gt=0)
    latest_effective_from: date | None = None
    latest_quote: PriceQuote | None = None
    diagnostics: PricingModelSummary | None = None


class PartCreateRequest(_Strict):
    code: PartCode
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=40)
    spec_definitions: tuple[SpecDefinition, ...] = Field(min_length=1)
    default_currency: CurrencyCode
    default_price_unit: UnitCode

    @model_validator(mode="after")
    def _assign_omitted_sort_order(self) -> "PartCreateRequest":
        """Give omitted spec ``sort_order`` values distinct defaults.

        The contract declares ``sort_order`` with default 0, but a part requires
        unique orders. Callers that omit it for several definitions get the next
        free order by list position; explicitly supplied orders are kept as sent.
        """
        used = {
            spec.sort_order
            for spec in self.spec_definitions
            if "sort_order" in spec.model_fields_set
        }
        next_order = 0
        resolved: list[SpecDefinition] = []
        for spec in self.spec_definitions:
            if "sort_order" in spec.model_fields_set:
                resolved.append(spec)
                continue
            while next_order in used:
                next_order += 1
            resolved.append(spec.model_copy(update={"sort_order": next_order}))
            used.add(next_order)
            next_order += 1
        self.spec_definitions = tuple(resolved)
        return self


class PriceInputRow(_Strict):
    part_id: str | None = None
    part_code: str | None = None
    spec_values: dict[SpecKey, SpecValue] = Field(min_length=1)
    unit_price: float = Field(gt=0)
    currency: CurrencyCode | None = None
    price_unit: UnitCode | None = None
    effective_from: date
    source: str = "manual"
    source_ref: str | None = Field(default=None, max_length=120)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _need_identity(self) -> "PriceInputRow":
        if not self.part_id and not self.part_code:
            raise ValueError("each price row needs part_id or part_code")
        return self


class RegisterPriceRequest(_Strict):
    """Register one confirmed price. The same spec's older price is superseded."""

    spec_values: dict[SpecKey, SpecValue] = Field(min_length=1)
    unit_price: float = Field(gt=0)
    currency: CurrencyCode | None = None
    price_unit: UnitCode | None = None
    effective_from: date
    source: str = "manual"
    source_ref: str | None = Field(default=None, max_length=120)
    note: str = Field(default="", max_length=500)


class RegisterPriceResponse(_Strict):
    observation: PriceObservation
    superseded: PriceObservation | None = None
    quote_after: PriceQuote | None = None
    affected: tuple[ProductCostDelta, ...] = ()
    update: UpdateEvent


class BulkPriceRequest(_Strict):
    """Add/update many prices at once (일괄 가격 입력, Excel/CSV 가져오기 결과 포함)."""

    rows: tuple[PriceInputRow, ...] = Field(min_length=1, max_length=5000)
    dry_run: bool = False
    skip_duplicates: bool = True
    source: str = "manual"


class BulkPriceResponse(_Strict):
    batch_id: str
    dry_run: bool
    rows_read: int = Field(ge=0)
    applied: int = Field(ge=0)
    revised: int = Field(ge=0)
    skipped_duplicates: int = Field(ge=0)
    rejected: int = Field(ge=0)
    errors: tuple[ImportRowError, ...] = ()
    affected: tuple[ProductCostDelta, ...] = ()
    update: UpdateEvent | None = None


class ImportRequest(_Strict):
    """Excel/CSV upload. Column mapping is inferred, never demanded from the user."""

    format: str = Field(pattern=r"^(csv|xlsx)$")
    data_base64: str = Field(min_length=1)
    dry_run: bool = False
    sheet: str | None = None


class SpecQuery(_Strict):
    spec_values: dict[SpecKey, SpecValue] = Field(min_length=1)


class EstimateResponse(_Strict):
    quote: PriceQuote
    part_id: str
    part_name: str


# ---------------------------------------------------------------------------
# 제품 모델
# ---------------------------------------------------------------------------


class ProductListItem(_Strict):
    product_model_id: str
    code: str
    name: str
    line_count: int = Field(ge=0)
    completeness: str
    total_material_cost: float | None = Field(default=None, ge=0)
    currency: CurrencyCode
    delta_pct: float | None = None
    updated_at: datetime


class ProductListResponse(_Strict):
    items: tuple[ProductListItem, ...]
    page: PageMeta


class ProductDetailResponse(_Strict):
    product: ProductModel
    cost: MaterialCost
    previous_cost: MaterialCost | None = None
    recent_deltas: tuple[ProductCostDelta, ...] = ()


class BomLineInput(_Strict):
    part_id: str = Field(min_length=1, max_length=40)
    spec_values: dict[SpecKey, SpecValue] = Field(default_factory=dict)
    quantity: float = Field(gt=0)
    quantity_unit: UnitCode
    price_mode: str = Field(default="auto", pattern=r"^(auto|fixed)$")
    fixed_unit_price: float | None = Field(default=None, gt=0)
    fixed_currency: CurrencyCode | None = None
    fixed_source: str | None = Field(default=None, max_length=60)
    note: str = Field(default="", max_length=200)


class BomReplaceRequest(_Strict):
    """Replace a model's BOM. ``revision`` guards against a stale editor."""

    revision: int = Field(ge=0)
    lines: tuple[BomLineInput, ...] = Field(max_length=500)


class BomReplaceResponse(_Strict):
    product: ProductModel
    cost: MaterialCost
    previous_cost: MaterialCost | None = None
    update: UpdateEvent


class ProductCreateRequest(_Strict):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    currency: CurrencyCode
    lines: tuple[BomLineInput, ...] = Field(default=(), max_length=500)


# ---------------------------------------------------------------------------
# 갱신 이력
# ---------------------------------------------------------------------------


class UpdateListItem(_Strict):
    update_id: str
    at: datetime
    kind: UpdateKind
    status: UpdateStatus
    part_count: int = Field(ge=0)
    affected_count: int = Field(ge=0)
    net_delta_amount: float | None = None
    message: str = ""
    restorable: bool


class UpdateListResponse(_Strict):
    items: tuple[UpdateListItem, ...]
    page: PageMeta


class UpdateDetailResponse(_Strict):
    event: UpdateEvent
    before: tuple[CostSnapshot, ...] = ()
    after: tuple[CostSnapshot, ...] = ()
    restorable: bool
    #: 재계산 증빙 — which BOM lines moved, with the evidence on each side.
    line_changes: tuple[BomLineDelta, ...] = ()


class RestoreRequest(_Strict):
    reason: str = Field(default="", max_length=200)


class RestoreResponse(_Strict):
    event: UpdateEvent
    restored_event: UpdateEvent
    affected: tuple[ProductCostDelta, ...] = ()
    skipped: tuple[str, ...] = ()


class RefreshRequest(_Strict):
    """가격 갱신: recount affected models from the current confirmed prices."""

    part_ids: tuple[str, ...] = ()
    dry_run: bool = False


class RefreshResponse(_Strict):
    event: UpdateEvent
    affected: tuple[ProductCostDelta, ...] = ()
    unchanged: tuple[str, ...] = ()


class ErrorResponse(_Strict):
    error: str
    detail: str = ""
    fields: dict[str, str] = Field(default_factory=dict)


DashboardResponse.model_rebuild()
