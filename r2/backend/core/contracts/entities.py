"""R2 B0.1 frozen contract — entities.

These entities are the *only* shape in which part, price, BOM, cost and update
records cross the API boundary. They encode the boundaries of Gate A:

* a **spec** belongs to a part definition and to a BOM line reference — it is not
  a price;
* a **price observation** is an immutable confirmed fact (a revision supersedes,
  it never overwrites);
* a **quote** is a derived estimate that always carries its basis and its
  evidence, and can be "needs review" instead of a number;
* a **BOM line** is a product-model composition (part + spec + quantity), not a
  statistical model;
* a **material cost** is derived, never stored as a source of truth, and an
  incomplete cost may not present a total.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .enums import (
    Completeness,
    IssueCode,
    ObservationState,
    PartStatus,
    PriceBasis,
    PriceKind,
    PriceMode,
    PriceSource,
    PricingAlgorithm,
    PricingModelStatus,
    ProductStatus,
    RecordOrigin,
    SpecValueType,
    UpdateKind,
    UpdateStatus,
)

CURRENCY_PATTERN = r"^[A-Z]{3}$"
UNIT_PATTERN = r"^[A-Za-z0-9%가-힣/·.\-]{1,12}$"
SPEC_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
PART_CODE_PATTERN = r"^[A-Z]{2,4}-[0-9]{3,5}$"
MODEL_CODE_PATTERN = r"^[A-Z]{1,4}-[0-9]{3,5}$"

CurrencyCode = Annotated[str, StringConstraints(pattern=CURRENCY_PATTERN, strip_whitespace=True)]
UnitCode = Annotated[str, StringConstraints(pattern=UNIT_PATTERN, strip_whitespace=True)]
SpecKey = Annotated[str, StringConstraints(pattern=SPEC_KEY_PATTERN)]
PartCode = Annotated[str, StringConstraints(pattern=PART_CODE_PATTERN)]
ModelCode = Annotated[str, StringConstraints(pattern=MODEL_CODE_PATTERN)]

#: A specification value as stored in JSON: numbers as float/int, categorical or
#: text values as strings. ``None`` is never a stored value — a missing spec is
#: an absent key, which is what makes duplicate detection deterministic.
SpecValue = str | float | int

_CONF = ConfigDict(extra="forbid")


def _finite(value: float | int, field: str) -> float | int:
    if isinstance(value, bool) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{field} must be a finite number")
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SpecDefinition(_Strict):
    """One part-specific specification column (WO-R2-B01-0001 §1).

    The set of definitions is data, never product code: no part category is
    hard-coded anywhere in the R2 tree.
    """

    key: SpecKey
    label: str = Field(min_length=1, max_length=40)
    value_type: SpecValueType
    unit: UnitCode | None = None
    required: bool = True
    options: tuple[str, ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    sort_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check_type_coherence(self) -> "SpecDefinition":
        if self.value_type is SpecValueType.CATEGORY:
            if not self.options:
                raise ValueError(f"category spec '{self.key}' needs options")
            if len(set(self.options)) != len(self.options):
                raise ValueError(f"category spec '{self.key}' has duplicate options")
        elif self.options:
            raise ValueError(f"only category specs may declare options ('{self.key}')")
        if self.value_type in (SpecValueType.NUMBER, SpecValueType.INTEGER):
            if self.min_value is not None and self.max_value is not None:
                if self.min_value > self.max_value:
                    raise ValueError(f"spec '{self.key}' has min_value > max_value")
        elif self.min_value is not None or self.max_value is not None:
            raise ValueError(f"only numeric specs may declare a range ('{self.key}')")
        if self.value_type is SpecValueType.INTEGER and self.unit is not None:
            raise ValueError(f"integer spec '{self.key}' cannot carry a unit")
        return self


class Part(_Strict):
    """A managed part and its dynamic specification schema (Part Database)."""

    part_id: str = Field(min_length=1, max_length=40)
    code: PartCode
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=40)
    spec_definitions: tuple[SpecDefinition, ...] = Field(min_length=1)
    default_currency: CurrencyCode
    default_price_unit: UnitCode
    status: PartStatus = PartStatus.ACTIVE
    origin: RecordOrigin = RecordOrigin.USER
    revision: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _check_specs(self) -> "Part":
        keys = [spec.key for spec in self.spec_definitions]
        if len(set(keys)) != len(keys):
            raise ValueError(f"part '{self.part_id}' has duplicate spec keys")
        orders = [spec.sort_order for spec in self.spec_definitions]
        if len(set(orders)) != len(orders):
            raise ValueError(f"part '{self.part_id}' has duplicate spec sort_order")
        if self.updated_at < self.created_at:
            raise ValueError(f"part '{self.part_id}' updated_at precedes created_at")
        return self

    @property
    def spec_keys(self) -> tuple[str, ...]:
        return tuple(spec.key for spec in self.spec_definitions)


class PriceObservation(_Strict):
    """One confirmed unit-price fact for one part+specification (immutable).

    A new price for the same spec does not overwrite this row: it is recorded as
    a new revision whose ``supersedes`` points at the previous one
    (WO-R2-B01-0001 §2), so price history is reproducible (AC-09).
    """

    observation_id: str = Field(min_length=1, max_length=40)
    part_id: str = Field(min_length=1, max_length=40)
    spec_values: dict[SpecKey, SpecValue] = Field(min_length=1)
    unit_price: float = Field(gt=0)
    currency: CurrencyCode
    price_unit: UnitCode
    effective_from: date
    source: PriceSource
    source_ref: str | None = Field(default=None, max_length=120)
    note: str = Field(default="", max_length=500)
    recorded_at: datetime
    revision_no: int = Field(default=1, ge=1)
    supersedes: str | None = None
    superseded_by: str | None = None
    state: ObservationState = ObservationState.ACTIVE
    origin: RecordOrigin = RecordOrigin.USER

    @model_validator(mode="after")
    def _check_observation(self) -> "PriceObservation":
        _finite(self.unit_price, "unit_price")
        if self.unit_price <= 0:
            raise ValueError("unit_price must be > 0")
        if self.revision_no == 1 and self.supersedes is not None:
            raise ValueError("the first revision cannot supersede anything")
        if self.revision_no > 1 and self.supersedes is None:
            raise ValueError("a later revision must point at the observation it supersedes")
        if self.supersedes == self.observation_id:
            raise ValueError("an observation cannot supersede itself")
        for key, value in self.spec_values.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                _finite(value, f"spec_values[{key}]")
            elif isinstance(value, str) and not value.strip():
                raise ValueError(f"spec_values[{key}] must not be blank")
        return self


class ModelMetrics(_Strict):
    """Internal accuracy evidence of one part's price model (not user-facing)."""

    n_observations: int = Field(ge=0)
    n_features: int = Field(ge=0)
    rmse: float | None = Field(default=None, ge=0)
    mae: float | None = Field(default=None, ge=0)
    r2: float | None = None
    holdout_n: int = Field(default=0, ge=0)
    baseline_rmse: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_metrics(self) -> "ModelMetrics":
        if self.n_observations > 0 and self.n_features == 0:
            raise ValueError("a trained model needs at least one feature")
        if self.holdout_n > self.n_observations:
            raise ValueError("holdout_n cannot exceed n_observations")
        for name in ("rmse", "mae", "baseline_rmse"):
            value = getattr(self, name)
            if value is not None:
                _finite(value, name)
        return self


class PricingModel(_Strict):
    """Per-part learned price relation: Price = f(spec A, spec B, ...).

    One common engine instance, independent per-part model state
    (WO-R2-B01-0002 §1, §3). Algorithm choice is internal.
    """

    model_id: str = Field(min_length=1, max_length=40)
    part_id: str = Field(min_length=1, max_length=40)
    algorithm: PricingAlgorithm
    feature_keys: tuple[SpecKey, ...] = Field(min_length=1)
    coefficients: dict[str, float]
    intercept: float
    metrics: ModelMetrics
    trained_at: datetime
    status: PricingModelStatus = PricingModelStatus.ACTIVE
    training_fingerprint: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _check_model(self) -> "PricingModel":
        if set(self.coefficients) != set(self.feature_keys):
            raise ValueError("coefficients must match feature_keys exactly")
        _finite(self.intercept, "intercept")
        for key, value in self.coefficients.items():
            _finite(value, f"coefficients[{key}]")
        return self


class PriceEvidence(_Strict):
    """Why a unit price is what it is — the 근거 attached to every quote and line.

    Gate B (WO-R2-B01-0002 §2 "제품 단가 근거") requires that a number shown on a
    product can be traced back to the record it came from: which confirmed
    observation (and from what date and source), which learned model, which
    similar specification, or which BOM line typed the price by hand. A block
    carries the same object with ``kind=none`` plus its issues and reason.

    ``stale`` never blocks a price (PO policy 3 keeps the old price, it does not
    expire it) — it only marks how old the 적용일 is so the screen can say so.
    """

    basis: PriceBasis
    kind: PriceKind
    as_of: date | None = None
    #: confirmed: the observation the number came from.
    observation_id: str | None = None
    effective_from: date | None = None
    source: PriceSource | None = None
    source_ref: str | None = Field(default=None, max_length=120)
    revision_no: int | None = Field(default=None, ge=1)
    age_days: int | None = Field(default=None, ge=0)
    stale: bool = False
    #: estimated_model: the learned relation that produced the number.
    model_id: str | None = None
    model_trained_at: datetime | None = None
    training_observations: int | None = Field(default=None, ge=0)
    #: estimated_similar: how far the substitute specification is (synthetic reference only).
    similar_distance: float | None = Field(default=None, ge=0)
    #: fixed: the provenance text of the BOM line's own price.
    provenance: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _check_kind(self) -> "PriceEvidence":
        expected = {
            PriceBasis.CONFIRMED: PriceKind.CONFIRMED,
            PriceBasis.ESTIMATED_MODEL: PriceKind.ESTIMATED,
            PriceBasis.ESTIMATED_SIMILAR: PriceKind.ESTIMATED,
            PriceBasis.CONTRACT_FIXED: PriceKind.FIXED,
            PriceBasis.NEEDS_REVIEW: PriceKind.NONE,
        }[self.basis]
        if self.kind is not expected:
            raise ValueError(f"basis {self.basis} needs kind {expected}, got {self.kind}")
        if self.kind is PriceKind.CONFIRMED:
            if self.observation_id is None or self.effective_from is None:
                raise ValueError("confirmed evidence must cite the observation and its 적용일")
        elif self.kind is PriceKind.ESTIMATED:
            if self.basis is PriceBasis.ESTIMATED_MODEL and self.model_id is None:
                raise ValueError("estimated_model evidence must cite its model")
            if self.basis is PriceBasis.ESTIMATED_SIMILAR and self.similar_distance is None:
                raise ValueError("estimated_similar evidence must state the distance it used")
            if self.observation_id is not None:
                raise ValueError("estimated evidence must not cite a confirmed observation")
        elif self.kind is PriceKind.FIXED:
            if self.observation_id is not None or self.model_id is not None:
                raise ValueError("fixed evidence cites neither observation nor model")
        if self.age_days is not None and self.effective_from is None:
            raise ValueError("age_days needs an 적용일 to count from")
        if self.stale and self.age_days is None:
            raise ValueError("a stale price must state its age")
        return self


class PriceQuote(_Strict):
    """A price answer for one part+specification, with its basis attached.

    ``NEEDS_REVIEW`` is a first-class outcome: the engine must not invent a
    number when evidence is missing (WO-R2-B01-0002 §2, AC-14).
    """

    part_id: str = Field(min_length=1, max_length=40)
    spec_values: dict[SpecKey, SpecValue] = Field(min_length=1)
    basis: PriceBasis
    unit_price: float | None = Field(default=None, gt=0)
    currency: CurrencyCode
    price_unit: UnitCode
    source_observation_id: str | None = None
    model_id: str | None = None
    sample_count: int = Field(default=0, ge=0)
    confidence: float | None = Field(default=None, ge=0, le=1)
    issues: tuple[IssueCode, ...] = ()
    notes: tuple[str, ...] = ()
    evidence: PriceEvidence | None = None
    computed_at: datetime

    @model_validator(mode="after")
    def _check_basis_consistency(self) -> "PriceQuote":
        if self.basis is PriceBasis.NEEDS_REVIEW:
            if self.unit_price is not None:
                raise ValueError("a needs_review quote must not carry a unit price")
            if not self.issues:
                raise ValueError("a needs_review quote must state at least one issue")
        else:
            if self.unit_price is None:
                raise ValueError("a priced quote must carry a unit price")
            _finite(self.unit_price, "unit_price")
            if self.basis is PriceBasis.CONFIRMED and self.source_observation_id is None:
                raise ValueError("a confirmed quote must cite its price observation")
            if self.basis is not PriceBasis.CONFIRMED and self.source_observation_id is not None:
                raise ValueError("an estimated quote must not cite a confirmed observation")
            if self.basis is PriceBasis.CONTRACT_FIXED:
                raise ValueError("a quote is never contract_fixed; that basis is a BOM line override")
            if self.basis is PriceBasis.ESTIMATED_MODEL and self.model_id is None:
                raise ValueError("an estimated_model quote must cite its model")
        return self


class ProductModel(_Strict):
    """A product model: the thing whose material cost is calculated."""

    product_model_id: str = Field(min_length=1, max_length=40)
    code: ModelCode
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    currency: CurrencyCode
    status: ProductStatus = ProductStatus.ACTIVE
    origin: RecordOrigin = RecordOrigin.USER
    revision: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _check_model(self) -> "ProductModel":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        return self


class BomLine(_Strict):
    """One applied part in a product model: part + spec + quantity.

    A statistical model and a BOM are distinct entities (CO-0005 §0): nothing
    here references a pricing model directly; pricing is resolved per line.
    """

    bom_line_id: str = Field(min_length=1, max_length=40)
    product_model_id: str = Field(min_length=1, max_length=40)
    part_id: str = Field(min_length=1, max_length=40)
    spec_values: dict[SpecKey, SpecValue]
    quantity: float = Field(gt=0)
    quantity_unit: UnitCode
    price_mode: PriceMode = PriceMode.AUTO
    fixed_unit_price: float | None = Field(default=None, gt=0)
    fixed_currency: CurrencyCode | None = None
    #: PO policy 4 — a fixed price is applied only where its provenance is stated.
    fixed_source: str | None = Field(default=None, max_length=60)
    note: str = Field(default="", max_length=200)
    sort_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check_line(self) -> "BomLine":
        _finite(self.quantity, "quantity")
        if self.price_mode is PriceMode.FIXED:
            if self.fixed_unit_price is None or self.fixed_currency is None:
                raise ValueError("a fixed-price line needs fixed_unit_price and fixed_currency")
        elif self.fixed_unit_price is not None or self.fixed_currency is not None:
            raise ValueError("an auto-price line must not carry a fixed price")
        if self.price_mode is not PriceMode.FIXED and self.fixed_source is not None:
            raise ValueError("an auto-price line must not carry a fixed price source")
        for key, value in self.spec_values.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                _finite(value, f"spec_values[{key}]")
        return self


class BomLineCost(_Strict):
    """Calculated material cost of one BOM line, with its price basis."""

    bom_line_id: str = Field(min_length=1, max_length=40)
    part_id: str = Field(min_length=1, max_length=40)
    part_name: str = Field(min_length=1, max_length=80)
    category: str = Field(default="", max_length=40)
    spec_values: dict[SpecKey, SpecValue]
    quantity: float = Field(gt=0)
    quantity_unit: UnitCode
    unit_price: float | None = Field(default=None, gt=0)
    price_basis: PriceBasis
    currency: CurrencyCode
    line_cost: float | None = Field(default=None, ge=0)
    model_id: str | None = None
    source_observation_id: str | None = None
    issues: tuple[IssueCode, ...] = ()
    evidence: PriceEvidence | None = None
    #: Human-readable reason a line could not be priced (PO policy 1/2/4/6).
    reason: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _check_line_cost(self) -> "BomLineCost":
        if self.price_basis is PriceBasis.NEEDS_REVIEW:
            if self.unit_price is not None or self.line_cost is not None:
                raise ValueError("an unpriced line must not carry price or cost")
            if not self.issues:
                raise ValueError("an unpriced line must state at least one issue")
        else:
            if self.unit_price is None or self.line_cost is None:
                raise ValueError("a priced line must carry unit_price and line_cost")
            if self.issues:
                raise ValueError("a priced line must not carry blocking issues")
            if self.price_basis is PriceBasis.CONTRACT_FIXED:
                if self.model_id is not None or self.source_observation_id is not None:
                    raise ValueError("a contract_fixed line cites neither model nor observation")
        return self


class CostShare(_Strict):
    """Share of one BOM line inside the model's own material cost total.

    The denominator is fixed and named: ``MATERIAL_COST_SUM``. No business
    Cost Ratio is assumed (WO-R2-B01-0002 §5).
    """

    bom_line_id: str = Field(min_length=1, max_length=40)
    part_name: str = Field(min_length=1, max_length=80)
    category: str = Field(default="", max_length=40)
    line_cost: float = Field(gt=0)
    share: float = Field(gt=0, le=1)


class MaterialCost(_Strict):
    """Derived material cost of one product model at one instant."""

    product_model_id: str = Field(min_length=1, max_length=40)
    product_name: str = Field(min_length=1, max_length=80)
    currency: CurrencyCode
    completeness: Completeness
    lines: tuple[BomLineCost, ...]
    total_material_cost: float | None = Field(default=None, ge=0)
    shares: tuple[CostShare, ...] = ()
    share_denominator: str = Field(default="MATERIAL_COST_SUM", max_length=40)
    basis_counts: dict[PriceBasis, int] = Field(default_factory=dict)
    computed_at: datetime

    @model_validator(mode="after")
    def _check_total(self) -> "MaterialCost":
        priced = [line for line in self.lines if line.line_cost is not None]
        unpriced = [line for line in self.lines if line.line_cost is None]
        if self.completeness is Completeness.COMPLETE:
            if unpriced:
                raise ValueError("a complete cost cannot contain unpriced lines")
            if not priced:
                raise ValueError("a complete cost needs at least one priced line")
            total = round(sum(line.line_cost or 0.0 for line in priced), 2)
            if self.total_material_cost is None:
                raise ValueError("a complete cost must carry a total")
            if abs(self.total_material_cost - total) > 0.011:
                raise ValueError(
                    f"total_material_cost {self.total_material_cost} != sum of lines {total}"
                )
            if len(self.shares) != len(priced):
                raise ValueError("a complete cost needs one share per priced line")
            share_sum = sum(share.share for share in self.shares)
            if abs(share_sum - 1.0) > 1e-4:
                raise ValueError(f"shares must sum to 1, got {share_sum}")
        else:
            if self.total_material_cost is not None:
                raise ValueError("an incomplete cost must not present a total")
            if self.shares:
                raise ValueError("an incomplete cost must not present shares")
        if self.basis_counts and sum(self.basis_counts.values()) != len(self.lines):
            raise ValueError("basis_counts must cover every line when provided")
        return self


class CostSnapshot(_Strict):
    """A restorable record of one product model's cost at one instant."""

    snapshot_id: str = Field(min_length=1, max_length=40)
    product_model_id: str = Field(min_length=1, max_length=40)
    computed_at: datetime
    trigger: UpdateKind
    completeness: Completeness
    total_material_cost: float | None = Field(default=None, ge=0)
    currency: CurrencyCode
    lines: tuple[BomLineCost, ...]
    note: str = Field(default="", max_length=200)


class ProductCostDelta(_Strict):
    """Before/after material cost of one affected product model."""

    product_model_id: str = Field(min_length=1, max_length=40)
    product_name: str = Field(min_length=1, max_length=80)
    before_total: float | None = Field(default=None, ge=0)
    after_total: float | None = Field(default=None, ge=0)
    delta_amount: float | None = None
    delta_pct: float | None = None
    completeness: Completeness
    currency: CurrencyCode

    @model_validator(mode="after")
    def _check_delta(self) -> "ProductCostDelta":
        if self.completeness is Completeness.COMPLETE:
            if self.after_total is None:
                raise ValueError("a complete delta needs the after total")
            if self.before_total is not None:
                amount = round(self.after_total - self.before_total, 2)
                if self.delta_amount is None or abs(self.delta_amount - amount) > 0.011:
                    raise ValueError(f"delta_amount must equal after - before ({amount})")
                if self.before_total > 0:
                    pct = round(amount / self.before_total * 100, 4)
                    if self.delta_pct is None or abs(self.delta_pct - pct) > 1e-3:
                        raise ValueError(f"delta_pct must equal {pct}")
                elif self.delta_pct is not None:
                    raise ValueError("delta_pct is undefined when before_total is 0")
            else:
                # the model had no complete total before this change
                if self.delta_amount is not None or self.delta_pct is not None:
                    raise ValueError("no numeric change is defined without a before total")
        else:
            if self.after_total is not None:
                raise ValueError("an incomplete delta must not present an after total")
            if self.delta_amount is not None or self.delta_pct is not None:
                raise ValueError("an incomplete delta must not present a numeric change")
        return self


class BomLineDelta(_Strict):
    """One BOM line whose price or cost moved in a recalculation (재계산 증빙).

    A product-level delta says *how much* a model moved; this says *which line*
    moved it and with which evidence on each side, so the 갱신 이력 screen can
    explain a change without recomputing anything (boundary rule B-15).
    """

    product_model_id: str = Field(min_length=1, max_length=40)
    bom_line_id: str = Field(min_length=1, max_length=40)
    part_id: str = Field(min_length=1, max_length=40)
    part_name: str = Field(min_length=1, max_length=80)
    before_basis: PriceBasis
    after_basis: PriceBasis
    before_unit_price: float | None = Field(default=None, gt=0)
    after_unit_price: float | None = Field(default=None, gt=0)
    delta_unit_price: float | None = None
    before_line_cost: float | None = Field(default=None, ge=0)
    after_line_cost: float | None = Field(default=None, ge=0)
    delta_line_cost: float | None = None
    after_observation_id: str | None = None
    after_model_id: str | None = None

    @model_validator(mode="after")
    def _check_line_delta(self) -> "BomLineDelta":
        if self.after_basis is PriceBasis.NEEDS_REVIEW:
            if self.after_unit_price is not None or self.after_line_cost is not None:
                raise ValueError("an unpriced after-state must not carry a price")
            if self.delta_unit_price is not None or self.delta_line_cost is not None:
                raise ValueError("an unpriced after-state has no numeric change")
            return self
        if self.after_unit_price is None or self.after_line_cost is None:
            raise ValueError("a priced after-state must carry its price and cost")
        if self.before_unit_price is not None:
            delta = round(self.after_unit_price - self.before_unit_price, 4)
            if self.delta_unit_price is None or abs(self.delta_unit_price - delta) > 1e-6:
                raise ValueError(f"delta_unit_price must equal {delta}")
        elif self.delta_unit_price is not None:
            raise ValueError("no unit price change is defined without a before price")
        if self.before_line_cost is not None:
            delta = round(self.after_line_cost - self.before_line_cost, 2)
            if self.delta_line_cost is None or abs(self.delta_line_cost - delta) > 0.011:
                raise ValueError(f"delta_line_cost must equal {delta}")
        elif self.delta_line_cost is not None:
            raise ValueError("no line cost change is defined without a before cost")
        return self


class UpdateEvent(_Strict):
    """One entry of 갱신 이력: what changed, which models it moved, how to undo."""

    update_id: str = Field(min_length=1, max_length=40)
    at: datetime
    kind: UpdateKind
    status: UpdateStatus
    message: str = Field(default="", max_length=300)
    batch_id: str | None = None
    part_ids: tuple[str, ...] = ()
    affected: tuple[ProductCostDelta, ...] = ()
    before_snapshot_ids: tuple[str, ...] = ()
    after_snapshot_ids: tuple[str, ...] = ()
    restored_from: str | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _check_event(self) -> "UpdateEvent":
        if self.status is UpdateStatus.FAILED and not self.error:
            raise ValueError("a failed update must state its error")
        if self.status is not UpdateStatus.FAILED and self.error:
            raise ValueError("only a failed update may carry an error")
        if self.kind is UpdateKind.RESTORE and self.restored_from is None:
            raise ValueError("a restore event must reference the update it restores")
        if len(self.before_snapshot_ids) != len(self.affected):
            raise ValueError("before_snapshot_ids must match affected products")
        if len(self.after_snapshot_ids) != len(self.affected):
            raise ValueError("after_snapshot_ids must match affected products")
        return self


class ImportRowError(_Strict):
    row: int = Field(ge=1)
    column: str | None = None
    code: str = Field(min_length=1, max_length=40)
    message: str = Field(min_length=1, max_length=300)


# ---------------------------------------------------------------------------
# Dashboard projections (all numbers come from the same API, never from the UI)
# ---------------------------------------------------------------------------


class KpiSet(_Strict):
    managed_parts: int = Field(ge=0)
    product_models: int = Field(ge=0)
    price_observations: int = Field(ge=0)
    new_price_observations_7d: int = Field(ge=0)
    recent_cost_change_pct: float | None = None
    incomplete_models: int = Field(ge=0)
    attention_parts: int = Field(ge=0)


class ProductCostBar(_Strict):
    product_model_id: str
    name: str
    currency: CurrencyCode
    total_material_cost: float | None = Field(default=None, ge=0)
    previous_total: float | None = Field(default=None, ge=0)
    delta_pct: float | None = None
    completeness: Completeness


class CompositionSlice(_Strict):
    part_name: str
    category: str = ""
    line_cost: float = Field(gt=0)
    share: float = Field(gt=0, le=1)


class CostComposition(_Strict):
    product_model_id: str
    product_name: str
    total_material_cost: float = Field(gt=0)
    denominator: str = "MATERIAL_COST_SUM"
    slices: tuple[CompositionSlice, ...]


class PartChangeRow(_Strict):
    part_id: str
    name: str
    previous_price: float = Field(gt=0)
    latest_price: float = Field(gt=0)
    change_pct: float
    currency: CurrencyCode
    effective_from: date


class AttentionRow(_Strict):
    part_id: str
    name: str
    reason: str
    detail: str = ""


class TrendPoint(_Strict):
    date: date
    observations: int = Field(ge=0)


class DashboardSummary(_Strict):
    generated_at: datetime
    kpis: KpiSet
    product_costs: tuple[ProductCostBar, ...]
    cost_composition: CostComposition | None = None
    price_change_top_parts: tuple[PartChangeRow, ...] = ()
    attention_parts: tuple[AttentionRow, ...] = ()
    observation_trend: tuple[TrendPoint, ...] = ()
