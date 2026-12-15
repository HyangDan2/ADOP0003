"""R2 B0.1 frozen contract — enums.

Only values that the four screens and the pricing/cost rules actually need are
enumerated. Statistical algorithm choice and lifecycle/promotion states from
R1.x are *not* part of the user-facing contract (WO-R2-B01-0003 §4).
"""

from __future__ import annotations

from enum import StrEnum


class SpecValueType(StrEnum):
    """Type of one part specification column (WO-R2-B01-0001 §1)."""

    NUMBER = "number"
    INTEGER = "integer"
    TEXT = "text"
    CATEGORY = "category"


class PartStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class RecordOrigin(StrEnum):
    """Where a record came from. Sample (synthetic) data is always labelled."""

    USER = "user"
    SAMPLE = "sample"


class PriceSource(StrEnum):
    """Provenance of a confirmed unit price (데이터 출처)."""

    MANUAL = "manual"
    ERP = "erp"
    CONTRACT = "contract"
    IMPORT = "import"
    SAMPLE = "sample"


class ObservationState(StrEnum):
    """A confirmed price observation is never deleted; it is voided or revised."""

    ACTIVE = "active"
    VOID = "void"


class PriceBasis(StrEnum):
    """How a unit price used in a cost calculation was obtained (WO-R2-B01-0002 §2).

    Priority order is CONFIRMED > ESTIMATED_MODEL > ESTIMATED_SIMILAR >
    NEEDS_REVIEW. ``CONTRACT_FIXED`` is a BOM-line override: a unit price the user
    fixed for that composition, so it outranks the engine for that line only.
    """

    CONFIRMED = "confirmed"
    CONTRACT_FIXED = "contract_fixed"
    ESTIMATED_MODEL = "estimated_model"
    ESTIMATED_SIMILAR = "estimated_similar"
    NEEDS_REVIEW = "needs_review"


class PriceKind(StrEnum):
    """확정가 / 추정가 / 고정 단가 / 없음 — what a number *is*, not how it was found.

    ``basis`` says which rule produced a price; ``kind`` says whether the user may
    read it as a measured fact, an estimate, or a contract figure typed into this
    BOM line (WO-R2-B01-0002 §2 "실제 가격과 추정 가격을 명확하게 구분한다").
    """

    CONFIRMED = "confirmed"
    ESTIMATED = "estimated"
    FIXED = "fixed"
    NONE = "none"


class PricingAlgorithm(StrEnum):
    """Internal only. Never exposed as a user choice (WO-R2-B01-0003 §4)."""

    LINEAR = "linear"
    RIDGE = "ridge"


class PricingModelStatus(StrEnum):
    ACTIVE = "active"
    CANDIDATE = "candidate"
    ARCHIVED = "archived"


class ProductStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class PriceMode(StrEnum):
    """BOM line price source: engine-driven or a fixed negotiated price."""

    AUTO = "auto"
    FIXED = "fixed"


class Completeness(StrEnum):
    """Whether a product material cost is a complete number or blocked."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class IssueCode(StrEnum):
    """Why a BOM line or a whole cost cannot be priced.

    These codes are the contract's guard against fabricating prices
    (WO-R2-B01-0002 §2, AC-14).
    """

    NO_CONFIRMED_PRICE = "no_confirmed_price"
    INSUFFICIENT_DATA = "insufficient_data"
    OUT_OF_DOMAIN = "out_of_domain"
    UNKNOWN_PART = "unknown_part"
    UNKNOWN_SPEC_KEY = "unknown_spec_key"
    SPEC_MISMATCH = "spec_mismatch"
    UNIT_MISMATCH = "unit_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    INVALID_QUANTITY = "invalid_quantity"
    MODEL_UNAVAILABLE = "model_unavailable"
    FIXED_SOURCE_REQUIRED = "fixed_source_required"
    SIMILAR_NEEDS_APPROVAL = "similar_needs_approval"


class UpdateKind(StrEnum):
    """What produced an entry in 갱신 이력."""

    PRICE_REGISTER = "price_register"
    PRICE_REVISE = "price_revise"
    PRICE_BULK = "price_bulk"
    PRICE_IMPORT = "price_import"
    PRICE_VOID = "price_void"
    PRICING_REFRESH = "pricing_refresh"
    BOM_CHANGE = "bom_change"
    RESTORE = "restore"
    SAMPLE_LOAD = "sample_load"


class UpdateStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class AttentionReason(StrEnum):
    """Why a part is on the dashboard's '갱신이 필요한 부품' list."""

    NEEDS_REVIEW = "needs_review"
    STALE_PRICE = "stale_price"
    NO_MODEL = "no_model"
    UNPRICED_SPECS = "unpriced_specs"


class TrendGranularity(StrEnum):
    DAY = "day"
    WEEK = "week"
