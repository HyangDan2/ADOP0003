"""R2 B0.1 — Gate A reference engine (state, updates, history, dashboard).

This module is the reference service behind the four-screen prototype. It holds
the loaded synthetic dataset in memory, applies price/BOM changes with an undo
record, recalculates only the product models a change can reach, and projects the
dashboard numbers from the same computed state the screens read.

It is *not* the Gate B product engine and has no persistence: Gate A freezes the
contract, Gate B implements the engine (SQLite + verified regression core) behind
it. Everything the screens show is computed here from data, never faked in the UI.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from ..core.contracts.dto import (
    BomLineInput,
    BomReplaceRequest,
    BomReplaceResponse,
    BulkPriceRequest,
    BulkPriceResponse,
    DashboardResponse,
    DatasetInfo,
    EstimateResponse,
    ImportRowError,
    MetaInfo,
    PageMeta,
    PartCreateRequest,
    PartDetailResponse,
    PartListItem,
    PartListResponse,
    PriceInputRow,
    PriceTrendPoint,
    PriceTrendSeries,
    PricingModelSummary,
    ProductCostBarOut,
    ProductCreateRequest,
    ProductDetailResponse,
    ProductListItem,
    ProductListResponse,
    RefreshResponse,
    RegisterPriceRequest,
    RegisterPriceResponse,
    RestoreResponse,
    SpecPriceRow,
    SpecPriceTable,
    UpdateDetailResponse,
    UpdateListItem,
    UpdateListResponse,
)
from ..core.contracts.entities import (
    AttentionRow,
    BomLine,
    BomLineCost,
    BomLineDelta,
    CompositionSlice,
    CostComposition,
    CostSnapshot,
    DashboardSummary,
    KpiSet,
    MaterialCost,
    Part,
    PartChangeRow,
    PriceObservation,
    PricingModel,
    ProductCostDelta,
    ProductModel,
    TrendPoint,
    UpdateEvent,
)
from ..core.contracts.enums import (
    AttentionReason,
    Completeness,
    IssueCode,
    ObservationState,
    PartStatus,
    PriceBasis,
    PriceMode,
    PriceSource,
    ProductStatus,
    RecordOrigin,
    UpdateKind,
    UpdateStatus,
)
from ..core.contracts.version import (
    API_PREFIX,
    CONTRACT_VERSION,
    MAX_PAGE_SIZE,
    PRODUCT_GENERATION,
    PRODUCT_VERSION,
    SCHEMA_VERSION,
)
from .costing import compute_material_cost, material_cost_from_lines
from .policy import STALE_PRICE_DAYS, price_age_days, price_is_stale
from .pricing import (
    TrainedPricer,
    latest_active_observation,
    latest_revision,
    make_quote,
    spec_fingerprint,
    train_pricer,
    utcnow,
    validate_spec,
)

TREND_DAYS = 30
TOP_PRICE_CHANGES = 5
TOP_ATTENTION = 8
MIN_MODEL_OBSERVATIONS = 6


class NotFoundError(LookupError):
    pass


class ConflictError(RuntimeError):
    pass


@dataclass
class UpdateUndo:
    """Everything needed to put the observation/BOM state back as it was."""

    part_ids: list[str] = field(default_factory=list)
    observations_before: list[dict[str, Any]] = field(default_factory=list)
    created_observation_ids: list[str] = field(default_factory=list)
    bom_before: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


class CostIntelligenceEngine:
    def __init__(self, dataset: dict[str, Any]) -> None:
        self.load(dataset)

    # ------------------------------------------------------------------
    # dataset
    # ------------------------------------------------------------------
    def load(self, dataset: dict[str, Any]) -> None:
        self.dataset_meta = {
            "origin": dataset.get("origin", "sample"),
            "dataset_id": dataset.get("dataset_id", "unknown"),
            "generated_at": dataset.get("generated_at"),
            "scenarios": dataset.get("scenarios", []),
        }
        self.parts: dict[str, Part] = {
            part["part_id"]: Part.model_validate(part) for part in dataset["parts"]
        }
        self.observations: list[PriceObservation] = [
            PriceObservation.model_validate(row) for row in dataset["observations"]
        ]
        self.products: dict[str, ProductModel] = {
            product["product_model_id"]: ProductModel.model_validate(product)
            for product in dataset["products"]
        }
        self.bom: dict[str, list[BomLine]] = {product_id: [] for product_id in self.products}
        for row in dataset["bom_lines"]:
            line = BomLine.model_validate(row)
            self.bom.setdefault(line.product_model_id, []).append(line)
        self.updates: list[UpdateEvent] = [
            UpdateEvent.model_validate(row) for row in dataset.get("updates", [])
        ]
        self.snapshots: dict[str, CostSnapshot] = {}
        self.undo: dict[str, UpdateUndo] = {}
        self.pending_rows: list[PriceInputRow] = []
        self.pending_label: str | None = None
        self._pricers: dict[str, TrainedPricer | None] = {}
        self._cost_cache: dict[str, MaterialCost] = {}
        for part_id in self.parts:
            self._pricers[part_id] = self._fit(part_id)
        for product_id in self.products:
            self._cost_cache[product_id] = self._compute_cost(product_id)

    def dataset_info(self) -> DatasetInfo:
        return DatasetInfo(
            origin=self.dataset_meta["origin"],
            parts=len([part for part in self.parts.values() if part.status is PartStatus.ACTIVE]),
            price_observations=len(
                [obs for obs in self.observations if obs.state is ObservationState.ACTIVE]
            ),
            product_models=len(
                [product for product in self.products.values() if product.status is ProductStatus.ACTIVE]
            ),
            scenarios=len(self.dataset_meta.get("scenarios", [])),
            generated_at=_parse_dt(self.dataset_meta.get("generated_at")),
        )

    def meta(self) -> MetaInfo:
        return MetaInfo(
            product_generation=PRODUCT_GENERATION,
            product_version=PRODUCT_VERSION,
            schema_version=SCHEMA_VERSION,
            contract_version=CONTRACT_VERSION,
            api_prefix=API_PREFIX,
            menus=("Dashboard", "부품 DB", "제품 모델", "갱신 이력"),
            dataset=self.dataset_info(),
            capabilities=(
                "dashboard",
                "part_search",
                "spec_price_table",
                "price_estimate",
                "price_register",
                "price_bulk",
                "price_import_csv",
                "price_import_xlsx",
                "price_export_xlsx",
                "product_bom_edit",
                "product_cost_export_xlsx",
                "update_history",
                "update_restore",
                "pricing_refresh",
                "sample_scenarios",
            ),
            limits={"max_page_size": MAX_PAGE_SIZE, "max_bulk_rows": 5000, "max_bom_lines": 500},
        )

    # ------------------------------------------------------------------
    # lookups
    # ------------------------------------------------------------------
    def _observations_of(self, part_id: str) -> list[PriceObservation]:
        return [obs for obs in self.observations if obs.part_id == part_id]

    def _price_in_force(self, part_id: str) -> PriceObservation | None:
        """The newest price that is actually in force today (policy 3).

        A row dated in the future, or one a later revision replaced, is not the
        part's current price even though its 적용일 sorts highest.
        """

        today = utcnow().date()
        by_spec: dict[str, list[PriceObservation]] = {}
        for obs in self._observations_of(part_id):
            if obs.state is ObservationState.ACTIVE:
                by_spec.setdefault(spec_fingerprint(obs.spec_values), []).append(obs)
        in_force = [
            chosen
            for chosen in (
                latest_active_observation(rows, fingerprint, today)
                for fingerprint, rows in by_spec.items()
            )
            if chosen is not None
        ]
        return max(in_force, key=lambda obs: (obs.effective_from, obs.recorded_at), default=None)

    def find_part(self, ref: str) -> Part:
        if ref in self.parts:
            return self.parts[ref]
        for part in self.parts.values():
            if part.code == ref:
                return part
        raise NotFoundError(f"part not found: {ref}")

    def find_product(self, ref: str) -> ProductModel:
        if ref in self.products:
            return self.products[ref]
        for product in self.products.values():
            if product.code == ref:
                return product
        raise NotFoundError(f"product model not found: {ref}")

    def active_products(self) -> list[ProductModel]:
        return [product for product in self.products.values() if product.status is ProductStatus.ACTIVE]

    def _fit(self, part_id: str, *, as_of: date | None = None) -> TrainedPricer | None:
        """Train one part's price relation from that part's own evidence (policy 5).

        The training date is the calculation date, so a price whose 적용일 has not
        arrived yet cannot shape today's estimate (policy 3).
        """

        return train_pricer(
            self.parts[part_id],
            self._observations_of(part_id),
            as_of=as_of or utcnow().date(),
        )

    def _pricer(self, part_id: str) -> TrainedPricer | None:
        if part_id not in self._pricers:
            self._pricers[part_id] = self._fit(part_id)
        return self._pricers[part_id]

    def _retrain(self, part_ids: Iterable[str]) -> None:
        for part_id in set(part_ids):
            if part_id in self.parts:
                self._pricers[part_id] = self._fit(part_id)

    def _compute_cost(self, product_id: str, *, as_of: date | None = None) -> MaterialCost:
        product = self.products[product_id]
        if as_of is None:
            pricers = {part_id: self._pricer(part_id) for part_id in self.parts}
        else:
            # reproduce a calculation of that day: the relations as of that date
            pricers = {part_id: self._fit(part_id, as_of=as_of) for part_id in self.parts}
        return compute_material_cost(
            product,
            self.bom.get(product_id, []),
            self.parts,
            {part_id: self._observations_of(part_id) for part_id in self.parts},
            pricers,
            as_of=as_of,
        )

    def cost_as_of(self, product_id: str, as_of: date) -> MaterialCost:
        """Material cost as it stands on ``as_of`` (policy 3 reproduction)."""

        return self._compute_cost(product_id, as_of=as_of)

    def cost(self, product_id: str) -> MaterialCost:
        if product_id not in self._cost_cache:
            self._cost_cache[product_id] = self._compute_cost(product_id)
        return self._cost_cache[product_id]

    def products_using(self, part_ids: Iterable[str]) -> list[str]:
        wanted = set(part_ids)
        return sorted(
            product_id
            for product_id, lines in self.bom.items()
            if any(line.part_id in wanted for line in lines)
            and self.products[product_id].status is ProductStatus.ACTIVE
        )

    # ------------------------------------------------------------------
    # 부품 DB
    # ------------------------------------------------------------------
    def list_parts(
        self,
        *,
        q: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
        sort: str = "name",
    ) -> PartListResponse:
        items: list[PartListItem] = []
        needle = (q or "").strip().lower()
        for part in self.parts.values():
            if part.status is not PartStatus.ACTIVE:
                continue
            if category and part.category != category:
                continue
            if needle and needle not in part.name.lower() and needle not in part.code.lower():
                continue
            observations = [
                obs
                for obs in self._observations_of(part.part_id)
                if obs.state is ObservationState.ACTIVE
            ]
            latest = self._price_in_force(part.part_id)
            pricer = self._pricer(part.part_id)
            items.append(
                PartListItem(
                    part_id=part.part_id,
                    code=part.code,
                    name=part.name,
                    category=part.category,
                    spec_count=len(part.spec_definitions),
                    observation_count=len(observations),
                    latest_price=latest.unit_price if latest else None,
                    currency=latest.currency if latest else part.default_currency,
                    latest_effective_from=latest.effective_from if latest else None,
                    model_status="active" if pricer else "none",
                    last_known_issue=self._part_issue(part, observations, pricer),
                    updated_at=part.updated_at,
                )
            )
        if sort == "latest_price":
            items.sort(key=lambda item: (item.latest_price is None, item.latest_price or 0), reverse=True)
        elif sort == "observation_count":
            items.sort(key=lambda item: item.observation_count, reverse=True)
        elif sort == "updated_at":
            items.sort(key=lambda item: item.updated_at, reverse=True)
        else:
            items.sort(key=lambda item: (item.category, item.name, item.code))
        total = len(items)
        return PartListResponse(
            items=tuple(items[offset : offset + limit]),
            page=PageMeta(total=total, limit=limit, offset=offset),
            categories=tuple(sorted({part.category for part in self.parts.values()})),
        )

    def _part_issue(
        self, part: Part, observations: list[PriceObservation], pricer: TrainedPricer | None
    ) -> str | None:
        if not observations:
            return IssueCode.NO_CONFIRMED_PRICE.value
        for product_id in self.products_using([part.part_id]):
            product = self.products[product_id]
            for line in self.bom[product_id]:
                if line.part_id != part.part_id or line.price_mode is PriceMode.FIXED:
                    continue
                quote = make_quote(
                    part,
                    observations,
                    line.spec_values,
                    pricer=pricer,
                    currency=product.currency,
                    price_unit=line.quantity_unit,
                )
                if quote.basis is PriceBasis.NEEDS_REVIEW:
                    return quote.issues[0].value if quote.issues else IssueCode.INSUFFICIENT_DATA.value
        if pricer is None and len(observations) < MIN_MODEL_OBSERVATIONS:
            return IssueCode.INSUFFICIENT_DATA.value
        return None

    def part_detail(self, ref: str) -> PartDetailResponse:
        part = self.find_part(ref)
        observations = self._observations_of(part.part_id)
        active = [obs for obs in observations if obs.state is ObservationState.ACTIVE]
        latest = self._price_in_force(part.part_id)
        quote = None
        if latest is not None:
            quote = make_quote(
                part, observations, latest.spec_values, pricer=self._pricer(part.part_id)
            )
        pricer = self._pricer(part.part_id)
        return PartDetailResponse(
            part=part,
            observation_count=len(active),
            latest_price=latest.unit_price if latest else None,
            latest_effective_from=latest.effective_from if latest else None,
            latest_quote=quote,
            diagnostics=(
                PricingModelSummary(
                    model_id=pricer.model.model_id,
                    trained_at=pricer.model.trained_at,
                    metrics=pricer.model.metrics,
                    feature_keys=pricer.model.feature_keys,
                )
                if pricer
                else None
            ),
        )

    def spec_price_table(self, ref: str) -> SpecPriceTable:
        part = self.find_part(ref)
        latest_by_fp: dict[str, PriceObservation] = {}
        for obs in sorted(
            (
                obs
                for obs in self._observations_of(part.part_id)
                if obs.state is ObservationState.ACTIVE
            ),
            key=lambda obs: (obs.effective_from, obs.recorded_at),
        ):
            latest_by_fp[spec_fingerprint(obs.spec_values)] = obs
        rows = sorted(latest_by_fp.values(), key=lambda obs: obs.effective_from, reverse=True)
        today = utcnow().date()
        return SpecPriceTable(
            part_id=part.part_id,
            currency=part.default_currency,
            price_unit=part.default_price_unit,
            spec_definitions=part.spec_definitions,
            rows=tuple(
                SpecPriceRow(
                    observation_id=obs.observation_id,
                    spec_values=obs.spec_values,
                    unit_price=obs.unit_price,
                    currency=obs.currency,
                    price_unit=obs.price_unit,
                    effective_from=obs.effective_from,
                    recorded_at=obs.recorded_at,
                    revision_no=obs.revision_no,
                    source=obs.source.value,
                    state=obs.state,
                    in_effect=obs.effective_from <= today,
                    age_days=price_age_days(obs.effective_from, today),
                    stale=price_is_stale(price_age_days(obs.effective_from, today)),
                )
                for obs in rows
            ),
            distinct_spec_count=len(rows),
        )

    def price_trend(self, ref: str) -> PriceTrendSeries:
        part = self.find_part(ref)
        observations = sorted(
            (
                obs
                for obs in self._observations_of(part.part_id)
                if obs.state is ObservationState.ACTIVE
            ),
            key=lambda obs: (obs.effective_from, obs.recorded_at),
        )
        pricer = self._pricer(part.part_id)
        return PriceTrendSeries(
            part_id=part.part_id,
            currency=part.default_currency,
            price_unit=part.default_price_unit,
            points=tuple(
                PriceTrendPoint(
                    effective_from=obs.effective_from,
                    unit_price=obs.unit_price,
                    observation_id=obs.observation_id,
                )
                for obs in observations
            ),
            model_status="active" if pricer else "none",
            model_rmse=pricer.model.metrics.rmse if pricer else None,
            model_observation_count=pricer.model.metrics.n_observations if pricer else 0,
        )

    def estimate(self, ref: str, spec_values: dict[str, Any]) -> EstimateResponse:
        part = self.find_part(ref)
        quote = make_quote(
            part, self._observations_of(part.part_id), spec_values, pricer=self._pricer(part.part_id)
        )
        return EstimateResponse(quote=quote, part_id=part.part_id, part_name=part.name)

    def create_part(self, request: PartCreateRequest) -> Part:
        if any(part.code == request.code for part in self.parts.values()):
            raise ConflictError(f"part code already exists: {request.code}")
        part_id = f"P-{len(self.parts) + 1:04d}"
        now = utcnow()
        part = Part(
            part_id=part_id,
            code=request.code,
            name=request.name,
            category=request.category,
            spec_definitions=request.spec_definitions,
            default_currency=request.default_currency,
            default_price_unit=request.default_price_unit,
            created_at=now,
            updated_at=now,
        )
        self.parts[part_id] = part
        self._pricers[part_id] = None
        return part

    # ------------------------------------------------------------------
    # price writes
    # ------------------------------------------------------------------
    def _next_observation_id(self) -> str:
        return f"PO-{uuid.uuid4().hex[:12].upper()}"

    def _build_observation(
        self,
        part: Part,
        spec_values: dict[str, Any],
        unit_price: float,
        currency: str | None,
        price_unit: str | None,
        effective_from: date,
        source: str,
        source_ref: str | None,
        note: str,
        origin: RecordOrigin,
    ) -> tuple[PriceObservation, PriceObservation | None]:
        spec = validate_spec(part, spec_values)
        currency = currency or part.default_currency
        price_unit = price_unit or part.default_price_unit
        if currency != part.default_currency:
            raise ValueError(
                f"통화 {currency}는 이 부품의 기준 통화 {part.default_currency}와 다릅니다(환산 규칙 없음)."
            )
        if price_unit != part.default_price_unit:
            raise ValueError(
                f"단위 {price_unit}는 이 부품의 기준 단위 {part.default_price_unit}와 다릅니다(환산 규칙 없음)."
            )
        fingerprint = spec_fingerprint(spec)
        previous = latest_revision(self._observations_of(part.part_id), fingerprint)
        try:
            source_enum = PriceSource(source)
        except ValueError:
            source_enum = PriceSource.MANUAL
        observation = PriceObservation(
            observation_id=self._next_observation_id(),
            part_id=part.part_id,
            spec_values=spec,
            unit_price=round(unit_price, 4),
            currency=currency,
            price_unit=price_unit,
            effective_from=effective_from,
            source=source_enum,
            source_ref=source_ref,
            note=note,
            recorded_at=utcnow(),
            revision_no=(previous.revision_no + 1) if previous else 1,
            supersedes=previous.observation_id if previous else None,
            state=ObservationState.ACTIVE,
            origin=origin,
        )
        return observation, previous

    def register_price(self, ref: str, request: RegisterPriceRequest) -> RegisterPriceResponse:
        part = self.find_part(ref)
        before = {product_id: self.cost(product_id) for product_id in self.products_using([part.part_id])}
        observation, previous = self._build_observation(
            part,
            request.spec_values,
            request.unit_price,
            request.currency,
            request.price_unit,
            request.effective_from,
            request.source,
            request.source_ref,
            request.note,
            RecordOrigin.USER,
        )
        undo = UpdateUndo(
            part_ids=[part.part_id],
            observations_before=[previous.model_dump(mode="json")] if previous is not None else [],
            created_observation_ids=[observation.observation_id],
        )
        self._apply_observation(observation, previous)
        superseded = None
        if previous is not None:
            superseded = next(
                (
                    existing
                    for existing in self.observations
                    if existing.observation_id == previous.observation_id
                ),
                None,
            )
        affected, event = self._recalculate(
            before,
            kind=UpdateKind.PRICE_REVISE if previous is not None else UpdateKind.PRICE_REGISTER,
            message=f"{part.name} 가격 {'갱신' if previous else '등록'} · {len(before)}개 모델 확인",
            part_ids=[part.part_id],
            undo=undo,
        )
        quote_after = make_quote(
            part,
            self._observations_of(part.part_id),
            observation.spec_values,
            pricer=self._pricer(part.part_id),
        )
        return RegisterPriceResponse(
            observation=observation,
            superseded=superseded,
            quote_after=quote_after,
            affected=affected,
            update=event,
        )

    def _apply_observation(
        self, observation: PriceObservation, previous: PriceObservation | None
    ) -> None:
        if previous is not None:
            index = next(
                (
                    idx
                    for idx, existing in enumerate(self.observations)
                    if existing.observation_id == previous.observation_id
                ),
                None,
            )
            if index is not None:
                self.observations[index] = previous.model_copy(
                    update={"superseded_by": observation.observation_id}
                )
        self.observations.append(observation)
        self._retrain([observation.part_id])
        self._cost_cache.clear()  # every cached cost is re-derived from the observations

    def _rows_to_observations(
        self, rows: Iterable[PriceInputRow], *, source: str, origin: RecordOrigin
    ) -> tuple[list[tuple[PriceObservation, PriceObservation | None]], list[ImportRowError], int]:
        prepared: list[tuple[PriceObservation, PriceObservation | None]] = []
        errors: list[ImportRowError] = []
        duplicates = 0
        for index, row in enumerate(rows, start=1):
            try:
                part = self.find_part(row.part_id or row.part_code or "")
            except NotFoundError:
                errors.append(
                    ImportRowError(
                        row=index,
                        column="part_code",
                        code=IssueCode.UNKNOWN_PART.value,
                        message=f"부품을 찾을 수 없습니다: {row.part_id or row.part_code}",
                    )
                )
                continue
            try:
                observation, previous = self._build_observation(
                    part,
                    row.spec_values,
                    row.unit_price,
                    row.currency,
                    row.price_unit,
                    row.effective_from,
                    row.source or source,
                    row.source_ref,
                    row.note,
                    origin,
                )
            except ValueError as error:
                errors.append(
                    ImportRowError(
                        row=index,
                        column="spec_values",
                        code=IssueCode.SPEC_MISMATCH.value,
                        message=str(error),
                    )
                )
                continue
            if (
                previous is not None
                and abs(previous.unit_price - observation.unit_price) < 1e-9
                and previous.effective_from == observation.effective_from
            ):
                duplicates += 1
                continue
            prepared.append((observation, previous))
        return prepared, errors, duplicates

    def bulk_prices(
        self,
        request: BulkPriceRequest,
        *,
        kind: UpdateKind = UpdateKind.PRICE_BULK,
        extra_rejected: int = 0,
    ) -> BulkPriceResponse:
        prepared, errors, duplicates = self._rows_to_observations(
            request.rows, source=request.source, origin=RecordOrigin.USER
        )
        rejected = len(errors) + extra_rejected
        batch_id = f"BATCH-{uuid.uuid4().hex[:10].upper()}"
        if request.dry_run:
            return BulkPriceResponse(
                batch_id=batch_id,
                dry_run=True,
                rows_read=len(request.rows),
                applied=0,
                revised=0,
                skipped_duplicates=duplicates,
                rejected=rejected,
                errors=tuple(errors),
            )
        if not prepared:
            return BulkPriceResponse(
                batch_id=batch_id,
                dry_run=False,
                rows_read=len(request.rows),
                applied=0,
                revised=0,
                skipped_duplicates=duplicates,
                rejected=rejected,
                errors=tuple(errors),
            )
        part_ids = {observation.part_id for observation, _ in prepared}
        before = {product_id: self.cost(product_id) for product_id in self.products_using(part_ids)}
        undo = UpdateUndo()
        for observation, previous in prepared:
            if observation.part_id not in undo.part_ids:
                undo.part_ids.append(observation.part_id)
            if previous is not None:
                undo.observations_before.append(previous.model_dump(mode="json"))
            undo.created_observation_ids.append(observation.observation_id)
            self._apply_observation(observation, previous)
        affected, event = self._recalculate(
            before,
            kind=kind,
            message=f"가격 {len(prepared)}건 반영 (오류 {rejected}건, 중복 {duplicates}건)",
            part_ids=undo.part_ids,
            undo=undo,
            batch_id=batch_id,
        )
        revised = sum(1 for _, previous in prepared if previous is not None)
        return BulkPriceResponse(
            batch_id=batch_id,
            dry_run=False,
            rows_read=len(request.rows),
            applied=len(prepared),
            revised=revised,
            skipped_duplicates=duplicates,
            rejected=rejected,
            errors=tuple(errors),
            affected=affected,
            update=event,
        )

    # ------------------------------------------------------------------
    # scenarios (샘플 신규 가격 실적 추가 → 가격 갱신)
    # ------------------------------------------------------------------
    def scenarios(self) -> list[dict[str, Any]]:
        return [
            {
                "scenario_id": scenario["scenario_id"],
                "name": scenario["name"],
                "description": scenario.get("description", ""),
                "rows": len(scenario.get("rows", [])),
            }
            for scenario in self.dataset_meta.get("scenarios", [])
        ]

    def stage_scenario(self, scenario_id: str) -> dict[str, Any]:
        scenario = next(
            (row for row in self.dataset_meta.get("scenarios", []) if row["scenario_id"] == scenario_id),
            None,
        )
        if scenario is None:
            raise NotFoundError(f"scenario not found: {scenario_id}")
        rows = [PriceInputRow.model_validate(row) for row in scenario["rows"]]
        _, errors, duplicates = self._rows_to_observations(rows, source="sample", origin=RecordOrigin.SAMPLE)
        self.pending_rows = rows
        self.pending_label = scenario["name"]
        return {
            "scenario_id": scenario_id,
            "name": scenario["name"],
            "description": scenario.get("description", ""),
            "staged": len(rows) - len(errors),
            "skipped_duplicates": duplicates,
            "rejected": len(errors),
            "errors": [error.model_dump(mode="json") for error in errors],
            "pending": True,
        }

    def clear_pending(self) -> None:
        self.pending_rows = []
        self.pending_label = None

    def pending(self) -> dict[str, Any]:
        return {
            "pending": bool(self.pending_rows),
            "label": self.pending_label,
            "rows": len(self.pending_rows),
        }

    # ------------------------------------------------------------------
    # 가격 갱신
    # ------------------------------------------------------------------
    def refresh(self, part_ids: Iterable[str] = (), *, dry_run: bool = False) -> RefreshResponse:
        if self.pending_rows and not dry_run:
            rows = self.pending_rows
            label = self.pending_label or "샘플 가격 실적"
            self.pending_rows = []
            self.pending_label = None
            bulk = self.bulk_prices(
                BulkPriceRequest(rows=tuple(rows), dry_run=False, source="sample"),
                kind=UpdateKind.PRICE_BULK,
            )
            assert bulk.update is not None
            event = bulk.update.model_copy(
                update={"message": f"{label} 반영 · {len(bulk.affected)}개 모델 재계산"}
            )
            self.updates[-1] = event
            return RefreshResponse(event=event, affected=bulk.affected)

        targets = list(part_ids) or [part.part_id for part in self.parts.values()]
        product_ids = self.products_using(targets)
        before = {product_id: self.cost(product_id) for product_id in product_ids}
        self._retrain(targets)
        if dry_run:
            affected: tuple[ProductCostDelta, ...] = ()
            return RefreshResponse(
                event=UpdateEvent(
                    update_id=self._next_update_id(),
                    at=utcnow(),
                    kind=UpdateKind.PRICING_REFRESH,
                    status=UpdateStatus.SUCCEEDED,
                    message="미리보기(저장 없음)",
                ),
                affected=affected,
            )
        affected, event = self._recalculate(
            before,
            kind=UpdateKind.PRICING_REFRESH,
            message="가격 갱신 실행",
            part_ids=targets,
        )
        return RefreshResponse(
            event=event,
            affected=affected,
            unchanged=tuple(sorted(set(product_ids) - {delta.product_model_id for delta in affected})),
        )

    # ------------------------------------------------------------------
    # recompute + history
    # ------------------------------------------------------------------
    def _next_update_id(self) -> str:
        stamp = utcnow().strftime("%Y%m%d")
        count = sum(1 for event in self.updates if event.update_id.startswith(f"UPD-{stamp}"))
        return f"UPD-{stamp}-{count + 1:03d}"

    def _recalculate(
        self,
        before_costs: dict[str, MaterialCost],
        *,
        kind: UpdateKind,
        message: str,
        part_ids: Iterable[str],
        undo: UpdateUndo | None = None,
        batch_id: str | None = None,
        restored_from: str | None = None,
    ) -> tuple[tuple[ProductCostDelta, ...], UpdateEvent]:
        deltas: list[ProductCostDelta] = []
        before_ids: list[str] = []
        after_ids: list[str] = []
        for product_id, before in before_costs.items():
            product = self.products[product_id]
            after = self._compute_cost(product_id)
            self._cost_cache[product_id] = after
            if not _cost_changed(before, after):
                continue
            before_snapshot = _snapshot(before, kind=kind, prefix="B")
            after_snapshot = _snapshot(after, kind=kind, prefix="A")
            self.snapshots[before_snapshot.snapshot_id] = before_snapshot
            self.snapshots[after_snapshot.snapshot_id] = after_snapshot
            before_ids.append(before_snapshot.snapshot_id)
            after_ids.append(after_snapshot.snapshot_id)
            deltas.append(_delta(product, before, after))
        event = UpdateEvent(
            update_id=self._next_update_id(),
            at=utcnow(),
            kind=kind,
            status=UpdateStatus.SUCCEEDED,
            message=message,
            batch_id=batch_id,
            part_ids=tuple(sorted(set(part_ids))),
            affected=tuple(deltas),
            before_snapshot_ids=tuple(before_ids),
            after_snapshot_ids=tuple(after_ids),
            restored_from=restored_from,
        )
        self.updates.append(event)
        if undo is not None:
            self.undo[event.update_id] = undo
        return tuple(deltas), event

    def list_updates(self, *, limit: int = 50, offset: int = 0) -> UpdateListResponse:
        items = []
        for event in sorted(self.updates, key=lambda item: (item.at, item.update_id), reverse=True):
            deltas = [delta for delta in event.affected if delta.delta_amount is not None]
            net = round(sum(delta.delta_amount or 0.0 for delta in deltas), 2) if deltas else None
            items.append(
                UpdateListItem(
                    update_id=event.update_id,
                    at=event.at,
                    kind=event.kind,
                    status=event.status,
                    part_count=len(event.part_ids),
                    affected_count=len(event.affected),
                    net_delta_amount=net,
                    message=event.message,
                    restorable=event.status is UpdateStatus.SUCCEEDED and event.update_id in self.undo,
                )
            )
        return UpdateListResponse(
            items=tuple(items[offset : offset + limit]),
            page=PageMeta(total=len(items), limit=limit, offset=offset),
        )

    def update_detail(self, update_id: str) -> UpdateDetailResponse:
        event = next((item for item in self.updates if item.update_id == update_id), None)
        if event is None:
            raise NotFoundError(f"update not found: {update_id}")
        before = tuple(
            self.snapshots[snapshot_id]
            for snapshot_id in event.before_snapshot_ids
            if snapshot_id in self.snapshots
        )
        after = tuple(
            self.snapshots[snapshot_id]
            for snapshot_id in event.after_snapshot_ids
            if snapshot_id in self.snapshots
        )
        return UpdateDetailResponse(
            event=event,
            before=before,
            after=after,
            restorable=event.status is UpdateStatus.SUCCEEDED and update_id in self.undo,
            line_changes=tuple(
                delta
                for snapshot in after
                for delta in _line_deltas(
                    next(
                        (item for item in before if item.product_model_id == snapshot.product_model_id),
                        snapshot,
                    ),
                    snapshot,
                )
            ),
        )

    def restore(self, update_id: str, reason: str = "") -> RestoreResponse:
        event = next((item for item in self.updates if item.update_id == update_id), None)
        if event is None:
            raise NotFoundError(f"update not found: {update_id}")
        undo = self.undo.get(update_id)
        if undo is None:
            raise ConflictError("이 갱신은 복원 정보가 없습니다.")
        if event.status is not UpdateStatus.SUCCEEDED:
            raise ConflictError("이미 복원되었거나 실패한 갱신입니다.")

        before_costs = {product_id: self.cost(product_id) for product_id in self.products_using(undo.part_ids)}
        created = set(undo.created_observation_ids)
        self.observations = [
            obs for obs in self.observations if obs.observation_id not in created
        ]
        for dump in undo.observations_before:
            previous = PriceObservation.model_validate(dump)
            index = next(
                (
                    idx
                    for idx, existing in enumerate(self.observations)
                    if existing.observation_id == previous.observation_id
                ),
                None,
            )
            if index is None:
                self.observations.append(previous)
            else:
                self.observations[index] = previous
        for product_id, dumps in undo.bom_before.items():
            self.bom[product_id] = [BomLine.model_validate(dump) for dump in dumps]
            product = self.products[product_id]
            self.products[product_id] = product.model_copy(
                update={"revision": product.revision + 1, "updated_at": utcnow()}
            )
        self._retrain(undo.part_ids)
        for product_id in before_costs:
            self._cost_cache.pop(product_id, None)
        affected, restore_event = self._recalculate(
            before_costs,
            kind=UpdateKind.RESTORE,
            message=f"{update_id} 이전 상태 복원" + (f" — {reason}" if reason else ""),
            part_ids=undo.part_ids,
            restored_from=update_id,
        )
        rolled_back = event.model_copy(update={"status": UpdateStatus.ROLLED_BACK})
        self.updates[self.updates.index(event)] = rolled_back
        return RestoreResponse(
            event=restore_event,
            restored_event=rolled_back,
            affected=affected,
        )

    # ------------------------------------------------------------------
    # 제품 모델
    # ------------------------------------------------------------------
    def list_products(self, *, limit: int = 50, offset: int = 0) -> ProductListResponse:
        items: list[ProductListItem] = []
        for product in self.active_products():
            cost = self.cost(product.product_model_id)
            items.append(
                ProductListItem(
                    product_model_id=product.product_model_id,
                    code=product.code,
                    name=product.name,
                    line_count=len(cost.lines),
                    completeness=cost.completeness.value,
                    total_material_cost=cost.total_material_cost,
                    currency=cost.currency,
                    delta_pct=self._last_delta_pct(product.product_model_id),
                    updated_at=product.updated_at,
                )
            )
        items.sort(
            key=lambda item: (item.total_material_cost is None, -(item.total_material_cost or 0))
        )
        return ProductListResponse(
            items=tuple(items[offset : offset + limit]),
            page=PageMeta(total=len(items), limit=limit, offset=offset),
        )

    def _last_delta_pct(self, product_id: str) -> float | None:
        for event in sorted(self.updates, key=lambda item: item.at, reverse=True):
            for delta in event.affected:
                if delta.product_model_id == product_id and delta.delta_pct is not None:
                    return delta.delta_pct
        return None

    def _previous_cost(self, product_id: str) -> MaterialCost | None:
        for event in sorted(self.updates, key=lambda item: item.at, reverse=True):
            if product_id in {delta.product_model_id for delta in event.affected}:
                for snapshot_id in event.before_snapshot_ids:
                    snapshot = self.snapshots.get(snapshot_id)
                    if snapshot is not None and snapshot.product_model_id == product_id:
                        return material_cost_from_lines(
                            product_model_id=snapshot.product_model_id,
                            product_name=self.products[snapshot.product_model_id].name
                            if snapshot.product_model_id in self.products
                            else snapshot.product_model_id,
                            currency=snapshot.currency,
                            lines=snapshot.lines,
                            computed_at=snapshot.computed_at,
                        )
        return None

    def product_detail(self, ref: str) -> ProductDetailResponse:
        product = self.find_product(ref)
        cost = self.cost(product.product_model_id)
        return ProductDetailResponse(
            product=product,
            cost=cost,
            previous_cost=self._previous_cost(product.product_model_id),
            recent_deltas=tuple(
                delta
                for event in sorted(self.updates, key=lambda item: item.at, reverse=True)
                for delta in event.affected
                if delta.product_model_id == product.product_model_id
            )[:5],
        )

    def my_bom(self, product_id: str) -> list[BomLine]:
        return sorted(self.bom.get(product_id, []), key=lambda line: (line.sort_order, line.bom_line_id))

    def _validate_line_input(self, product: ProductModel, line: BomLineInput) -> None:
        part = self.parts.get(line.part_id)
        if part is None:
            raise ValueError(f"부품을 찾을 수 없습니다: {line.part_id}")
        if line.spec_values:
            validate_spec(part, line.spec_values)
        elif any(spec.required for spec in part.spec_definitions):
            raise ValueError(f"{part.name}: 사양 값을 입력해야 합니다.")
        if line.price_mode == "fixed":
            if line.fixed_unit_price is None or line.fixed_currency is None:
                raise ValueError(f"{part.name}: 고정 단가에는 금액과 통화가 필요합니다.")
            if line.fixed_source is not None:
                text = line.fixed_source.strip()
                if not text:
                    raise ValueError(f"{part.name}: 고정 단가 출처를 비워 둘 수 없습니다.")
                if len(text) > 60:
                    raise ValueError(f"{part.name}: 고정 단가 출처는 60자 이내로 입력하세요.")
            if line.quantity_unit != part.default_price_unit:
                raise ValueError(
                    f"{part.name}: 수량 단위 {line.quantity_unit}가 부품 단가 단위 "
                    f"{part.default_price_unit}와 다릅니다(환산하지 않습니다)."
                )
        elif line.fixed_unit_price is not None:
            raise ValueError(f"{part.name}: 자동 단가 라인에는 고정 단가를 넣을 수 없습니다.")
        elif line.fixed_source is not None:
            raise ValueError(f"{part.name}: 자동 단가 라인에는 고정 단가 출처를 넣을 수 없습니다.")

    def _lines_from_inputs(self, product_id: str, inputs: Iterable[BomLineInput]) -> list[BomLine]:
        lines: list[BomLine] = []
        for order, line in enumerate(inputs):
            lines.append(
                BomLine(
                    bom_line_id=f"{product_id}-L{order + 1:02d}",
                    product_model_id=product_id,
                    part_id=line.part_id,
                    spec_values=line.spec_values,
                    quantity=line.quantity,
                    quantity_unit=line.quantity_unit,
                    price_mode=PriceMode.FIXED if line.price_mode == "fixed" else PriceMode.AUTO,
                    fixed_unit_price=line.fixed_unit_price,
                    fixed_currency=line.fixed_currency,
                    fixed_source=line.fixed_source,
                    note=line.note,
                    sort_order=order,
                )
            )
        return lines

    def replace_bom(self, ref: str, request: BomReplaceRequest) -> BomReplaceResponse:
        product = self.find_product(ref)
        if request.revision != product.revision:
            raise ConflictError(
                f"다른 곳에서 먼저 수정되었습니다(현재 revision {product.revision}). 새로 고침 후 다시 시도하세요."
            )
        for line in request.lines:
            self._validate_line_input(product, line)
        before = self.cost(product.product_model_id)
        undo = UpdateUndo(
            part_ids=sorted({line.part_id for line in self.bom.get(product.product_model_id, [])} | {line.part_id for line in request.lines}),
            bom_before={
                product.product_model_id: [
                    line.model_dump(mode="json") for line in self.bom.get(product.product_model_id, [])
                ]
            },
        )
        self.bom[product.product_model_id] = self._lines_from_inputs(product.product_model_id, request.lines)
        updated = product.model_copy(update={"revision": product.revision + 1, "updated_at": utcnow()})
        self.products[product.product_model_id] = updated
        self._cost_cache.pop(product.product_model_id, None)
        affected, event = self._recalculate(
            {product.product_model_id: before},
            kind=UpdateKind.BOM_CHANGE,
            message=f"{product.name} BOM 변경 ({len(request.lines)}개 라인)",
            part_ids=undo.part_ids,
            undo=undo,
        )
        return BomReplaceResponse(
            product=updated,
            cost=self.cost(product.product_model_id),
            previous_cost=before,
            update=event,
        )

    def create_product(self, request: ProductCreateRequest) -> ProductDetailResponse:
        if any(product.code == request.code for product in self.products.values()):
            raise ConflictError(f"model code already exists: {request.code}")
        product_id = f"M-{len(self.products) + 1:03d}"
        now = utcnow()
        product = ProductModel(
            product_model_id=product_id,
            code=request.code,
            name=request.name,
            description=request.description,
            currency=request.currency,
            created_at=now,
            updated_at=now,
        )
        for line in request.lines:
            self._validate_line_input(product, line)
        self.products[product_id] = product
        self.bom[product_id] = self._lines_from_inputs(product_id, request.lines)
        cost = self._compute_cost(product_id)
        self._cost_cache[product_id] = cost
        return ProductDetailResponse(product=product, cost=cost)

    # ------------------------------------------------------------------
    # 대시보드
    # ------------------------------------------------------------------
    def dashboard(self, model_id: str | None = None) -> DashboardResponse:
        generated_at = utcnow()
        products = self.active_products()
        costs = {product.product_model_id: self.cost(product.product_model_id) for product in products}

        bars: list[ProductCostBarOut] = []
        for product in products:
            cost = costs[product.product_model_id]
            previous = self._previous_cost(product.product_model_id)
            delta_pct = None
            if (
                previous is not None
                and previous.total_material_cost
                and cost.total_material_cost is not None
            ):
                delta_pct = round(
                    (cost.total_material_cost - previous.total_material_cost)
                    / previous.total_material_cost
                    * 100,
                    2,
                )
            bars.append(
                ProductCostBarOut(
                    product_model_id=product.product_model_id,
                    name=product.name,
                    currency=cost.currency,
                    total_material_cost=cost.total_material_cost,
                    previous_total=previous.total_material_cost if previous else None,
                    delta_pct=delta_pct,
                    completeness=cost.completeness.value,
                )
            )
        bars.sort(key=lambda bar: (bar.total_material_cost is None, -(bar.total_material_cost or 0)))

        selected = None
        if model_id:
            selected = self.find_product(model_id)
        else:
            complete = [bar for bar in bars if bar.total_material_cost is not None]
            if complete:
                selected = self.products[complete[0].product_model_id]
            elif products:
                selected = products[0]
        composition = None
        if selected is not None:
            cost = costs[selected.product_model_id]
            if cost.completeness is Completeness.COMPLETE and cost.shares:
                composition = CostComposition(
                    product_model_id=selected.product_model_id,
                    product_name=selected.name,
                    total_material_cost=cost.total_material_cost or 0.0,
                    slices=tuple(
                        CompositionSlice(
                            part_name=share.part_name,
                            category=share.category,
                            line_cost=share.line_cost,
                            share=share.share,
                        )
                        for share in sorted(cost.shares, key=lambda item: item.line_cost, reverse=True)
                    ),
                )

        recent_events = sorted(self.updates, key=lambda item: item.at, reverse=True)
        recent_pct = None
        for event in recent_events:
            deltas = [delta for delta in event.affected if delta.delta_amount is not None]
            if not deltas:
                continue
            before_total = sum(
                delta.before_total or 0.0 for delta in event.affected if delta.before_total is not None
            )
            after_total = sum(
                delta.after_total or 0.0 for delta in event.affected if delta.after_total is not None
            )
            if before_total > 0:
                recent_pct = round((after_total - before_total) / before_total * 100, 2)
                break

        active_obs = [obs for obs in self.observations if obs.state is ObservationState.ACTIVE]
        attention = self._attention()
        week_ago = generated_at - timedelta(days=7)
        kpis = KpiSet(
            managed_parts=len([part for part in self.parts.values() if part.status is PartStatus.ACTIVE]),
            product_models=len(products),
            price_observations=len(active_obs),
            new_price_observations_7d=len([obs for obs in active_obs if obs.recorded_at >= week_ago]),
            recent_cost_change_pct=recent_pct,
            incomplete_models=len(
                [cost for cost in costs.values() if cost.completeness is Completeness.INCOMPLETE]
            ),
            attention_parts=len(attention),
        )

        return DashboardResponse(
            summary=kpis,
            product_costs=tuple(bars),
            cost_composition=composition,
            price_change_top_parts=tuple(self._price_changes()),
            attention_parts=tuple(attention[:TOP_ATTENTION]),
            observation_trend=tuple(self._trend(active_obs, generated_at)),
            generated_at=generated_at,
        )

    def _price_changes(self) -> list[PartChangeRow]:
        """Largest real price moves: same specification, latest two revisions.

        Comparing two *different* specifications would produce meaningless
        percentages, so only a spec that has more than one confirmed price enters
        this list.
        """
        rows: list[PartChangeRow] = []
        for part in self.parts.values():
            by_spec: dict[str, list[PriceObservation]] = {}
            for obs in self._observations_of(part.part_id):
                if obs.state is not ObservationState.ACTIVE:
                    continue
                by_spec.setdefault(spec_fingerprint(obs.spec_values), []).append(obs)
            best: PartChangeRow | None = None
            for observations in by_spec.values():
                if len(observations) < 2:
                    continue
                ordered = sorted(observations, key=lambda obs: (obs.effective_from, obs.recorded_at))
                previous, latest = ordered[-2], ordered[-1]
                if previous.unit_price <= 0:
                    continue
                change = round((latest.unit_price - previous.unit_price) / previous.unit_price * 100, 2)
                if abs(change) < 0.01:
                    continue
                if best is None or abs(change) > abs(best.change_pct):
                    best = PartChangeRow(
                        part_id=part.part_id,
                        name=part.name,
                        previous_price=previous.unit_price,
                        latest_price=latest.unit_price,
                        change_pct=change,
                        currency=latest.currency,
                        effective_from=latest.effective_from,
                    )
            if best is not None:
                rows.append(best)
        rows.sort(key=lambda row: abs(row.change_pct), reverse=True)
        return rows[:TOP_PRICE_CHANGES]

    def _attention(self) -> list[AttentionRow]:
        today = utcnow().date()
        rows: list[AttentionRow] = []
        seen: set[str] = set()
        for product in self.active_products():
            cost = self.cost(product.product_model_id)
            for line in cost.lines:
                if line.price_basis is not PriceBasis.NEEDS_REVIEW or line.part_id in seen:
                    continue
                part = self.parts.get(line.part_id)
                if part is None:
                    continue
                seen.add(line.part_id)
                reason = (
                    AttentionReason.NO_MODEL
                    if len(
                        [
                            obs
                            for obs in self._observations_of(part.part_id)
                            if obs.state is ObservationState.ACTIVE
                        ]
                    )
                    < MIN_MODEL_OBSERVATIONS
                    else AttentionReason.NEEDS_REVIEW
                )
                rows.append(
                    AttentionRow(
                        part_id=part.part_id,
                        name=part.name,
                        reason=reason,
                        detail=f"{product.name} · {', '.join(issue.value for issue in line.issues)}",
                    )
                )
        for part in self.parts.values():
            if part.part_id in seen:
                continue
            observations = [
                obs
                for obs in self._observations_of(part.part_id)
                if obs.state is ObservationState.ACTIVE
            ]
            if not observations:
                continue
            latest = max(observations, key=lambda obs: obs.effective_from)
            if (today - latest.effective_from).days >= STALE_PRICE_DAYS and self.products_using([part.part_id]):
                seen.add(part.part_id)
                rows.append(
                    AttentionRow(
                        part_id=part.part_id,
                        name=part.name,
                        reason=AttentionReason.STALE_PRICE,
                        detail=f"최근 확정 가격이 {(today - latest.effective_from).days}일 전입니다",
                    )
                )
        return rows

    def _trend(self, observations: list[PriceObservation], now: datetime) -> list[TrendPoint]:
        start = (now - timedelta(days=TREND_DAYS - 1)).date()
        counts: dict[date, int] = {}
        for obs in observations:
            day = obs.recorded_at.date()
            if day >= start:
                counts[day] = counts.get(day, 0) + 1
        return [
            TrendPoint(date=start + timedelta(days=offset), observations=counts.get(start + timedelta(days=offset), 0))
            for offset in range(TREND_DAYS)
        ]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _snapshot(cost: MaterialCost, *, kind: UpdateKind, prefix: str) -> CostSnapshot:
    return CostSnapshot(
        snapshot_id=f"SNP-{prefix}-{uuid.uuid4().hex[:10].upper()}",
        product_model_id=cost.product_model_id,
        computed_at=cost.computed_at,
        trigger=kind,
        completeness=cost.completeness,
        total_material_cost=cost.total_material_cost,
        currency=cost.currency,
        lines=cost.lines,
    )


def _line_deltas(before: CostSnapshot, after: CostSnapshot) -> list[BomLineDelta]:
    """Which BOM lines of one model moved between two snapshots (재계산 증빙)."""

    previous = {line.bom_line_id: line for line in before.lines}
    deltas: list[BomLineDelta] = []
    for line in after.lines:
        old = previous.get(line.bom_line_id)
        if old is None:
            continue
        if not _line_changed(old, line):
            continue
        deltas.append(
            BomLineDelta(
                product_model_id=after.product_model_id,
                bom_line_id=line.bom_line_id,
                part_id=line.part_id,
                part_name=line.part_name,
                before_basis=old.price_basis,
                after_basis=line.price_basis,
                before_unit_price=old.unit_price,
                after_unit_price=line.unit_price,
                delta_unit_price=(
                    round(line.unit_price - old.unit_price, 4)
                    if line.unit_price is not None and old.unit_price is not None
                    else None
                ),
                before_line_cost=old.line_cost,
                after_line_cost=line.line_cost,
                delta_line_cost=(
                    round(line.line_cost - old.line_cost, 2)
                    if line.line_cost is not None and old.line_cost is not None
                    else None
                ),
                after_observation_id=line.source_observation_id,
                after_model_id=line.model_id,
            )
        )
    return deltas


def _line_changed(before: BomLineCost, after: BomLineCost) -> bool:
    if before.price_basis is not after.price_basis:
        return True
    if before.issues != after.issues:
        return True
    if (before.unit_price is None) != (after.unit_price is None):
        return True
    if before.unit_price is not None and after.unit_price is not None:
        if abs(before.unit_price - after.unit_price) > 1e-6:
            return True
    if (before.line_cost is None) != (after.line_cost is None):
        return True
    if before.line_cost is not None and after.line_cost is not None:
        if abs(before.line_cost - after.line_cost) > 0.005:
            return True
    if before.source_observation_id != after.source_observation_id:
        return True
    return before.model_id != after.model_id


def _cost_changed(before: MaterialCost, after: MaterialCost) -> bool:
    if before.completeness is not after.completeness:
        return True
    if (before.total_material_cost or 0) != (after.total_material_cost or 0):
        if abs((before.total_material_cost or 0) - (after.total_material_cost or 0)) > 0.005:
            return True
    by_line_before = {line.bom_line_id: line for line in before.lines}
    for line in after.lines:
        old = by_line_before.get(line.bom_line_id)
        if old is None:
            return True
        if (old.unit_price or 0) != (line.unit_price or 0):
            if abs((old.unit_price or 0) - (line.unit_price or 0)) > 1e-6:
                return True
        if old.price_basis is not line.price_basis:
            return True
        if old.issues != line.issues:
            return True
    return len(before.lines) != len(after.lines)


def _delta(product: ProductModel, before: MaterialCost, after: MaterialCost) -> ProductCostDelta:
    complete = after.completeness is Completeness.COMPLETE
    if complete and after.total_material_cost is not None and before.total_material_cost is not None:
        amount = round(after.total_material_cost - before.total_material_cost, 2)
        pct = (
            round(amount / before.total_material_cost * 100, 4)
            if before.total_material_cost > 0
            else None
        )
        return ProductCostDelta(
            product_model_id=product.product_model_id,
            product_name=product.name,
            before_total=before.total_material_cost,
            after_total=after.total_material_cost,
            delta_amount=amount,
            delta_pct=pct,
            completeness=Completeness.COMPLETE,
            currency=after.currency,
        )
    return ProductCostDelta(
        product_model_id=product.product_model_id,
        product_name=product.name,
        before_total=before.total_material_cost,
        after_total=after.total_material_cost,
        delta_amount=None,
        delta_pct=None,
        completeness=after.completeness,
        currency=after.currency,
    )
