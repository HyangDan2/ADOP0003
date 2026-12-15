"""R2 B0.1 Gate A — contract invariants.

Each test pins one boundary of the frozen contract, so a later implementation
cannot quietly widen it (e.g. present a partial total as complete, or emit a
price without evidence).
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from r2.backend.core.contracts.dto import BomLineInput, PriceInputRow
from r2.backend.core.contracts.entities import (
    BomLine,
    BomLineCost,
    CostShare,
    MaterialCost,
    Part,
    PriceQuote,
    ProductCostDelta,
    SpecDefinition,
    UpdateEvent,
)
from r2.backend.core.contracts.enums import (
    Completeness,
    IssueCode,
    PriceBasis,
    PriceMode,
    PriceSource,
    ProductStatus,
    RecordOrigin,
    SpecValueType,
    UpdateKind,
    UpdateStatus,
)

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def _spec(**overrides) -> SpecDefinition:
    payload = {
        "key": "size_mm",
        "label": "크기",
        "value_type": SpecValueType.NUMBER,
        "unit": "mm",
        "min_value": 1.0,
        "max_value": 10.0,
        "sort_order": 0,
    }
    payload.update(overrides)
    return SpecDefinition(**payload)


def _part(**overrides) -> Part:
    payload = {
        "part_id": "P-0001",
        "code": "LED-0001",
        "name": "LED A01",
        "category": "LED",
        "spec_definitions": (_spec(),),
        "default_currency": "KRW",
        "default_price_unit": "EA",
        "origin": RecordOrigin.SAMPLE,
        "created_at": NOW,
        "updated_at": NOW,
    }
    payload.update(overrides)
    return Part(**payload)


def _line_cost(basis=PriceBasis.CONFIRMED, price=100.0, quantity=2.0, cost=200.0, issues=()):
    return BomLineCost(
        bom_line_id="L1",
        part_id="P-0001",
        part_name="LED A01",
        spec_values={"size_mm": 5.0},
        quantity=quantity,
        quantity_unit="EA",
        unit_price=price,
        price_basis=basis,
        currency="KRW",
        line_cost=cost,
        issues=issues,
    )


# ---------------------------------------------------------------------------
# schema boundaries
# ---------------------------------------------------------------------------


def test_category_spec_needs_options():
    with pytest.raises(ValidationError):
        _spec(key="grade", value_type=SpecValueType.CATEGORY, options=(), unit=None,
              min_value=None, max_value=None)


def test_numeric_spec_rejects_options_and_category_only_options():
    with pytest.raises(ValidationError):
        _spec(options=("A", "B"))
    ok = _spec(key="grade", label="등급", value_type=SpecValueType.CATEGORY, unit=None,
               min_value=None, max_value=None, options=("A", "B"))
    assert ok.options == ("A", "B")


def test_part_rejects_duplicate_spec_keys():
    with pytest.raises(ValidationError):
        _part(spec_definitions=(_spec(), _spec(label="크기2", sort_order=1)))


def test_part_rejects_bad_currency():
    with pytest.raises(ValidationError):
        _part(default_currency="krw")


# ---------------------------------------------------------------------------
# price observation is a fact with a positive price
# ---------------------------------------------------------------------------


def test_observation_rejects_non_positive_price():
    from r2.backend.core.contracts.entities import PriceObservation

    base = dict(
        observation_id="PO-1",
        part_id="P-0001",
        spec_values={"size_mm": 5.0},
        currency="KRW",
        price_unit="EA",
        effective_from=date(2026, 12, 1),
        source=PriceSource.MANUAL,
        recorded_at=NOW,
    )
    with pytest.raises(ValidationError):
        PriceObservation(unit_price=0, **base)
    with pytest.raises(ValidationError):
        PriceObservation(unit_price=-1, **base)


def test_revision_chain_must_reference_previous():
    from r2.backend.core.contracts.entities import PriceObservation

    with pytest.raises(ValidationError):
        PriceObservation(
            observation_id="PO-2",
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            unit_price=10,
            currency="KRW",
            price_unit="EA",
            effective_from=date(2026, 12, 1),
            source=PriceSource.MANUAL,
            recorded_at=NOW,
            revision_no=2,
        )


# ---------------------------------------------------------------------------
# quote: no price without evidence
# ---------------------------------------------------------------------------


def test_needs_review_quote_cannot_carry_a_price():
    with pytest.raises(ValidationError):
        PriceQuote(
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            basis=PriceBasis.NEEDS_REVIEW,
            unit_price=100.0,
            currency="KRW",
            price_unit="EA",
            issues=(IssueCode.INSUFFICIENT_DATA,),
            computed_at=NOW,
        )


def test_needs_review_quote_must_state_an_issue():
    with pytest.raises(ValidationError):
        PriceQuote(
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            basis=PriceBasis.NEEDS_REVIEW,
            currency="KRW",
            price_unit="EA",
            computed_at=NOW,
        )


def test_confirmed_quote_must_cite_observation():
    with pytest.raises(ValidationError):
        PriceQuote(
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            basis=PriceBasis.CONFIRMED,
            unit_price=100.0,
            currency="KRW",
            price_unit="EA",
            computed_at=NOW,
        )


def test_estimated_quote_must_not_cite_observation():
    with pytest.raises(ValidationError):
        PriceQuote(
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            basis=PriceBasis.ESTIMATED_SIMILAR,
            unit_price=100.0,
            currency="KRW",
            price_unit="EA",
            source_observation_id="PO-1",
            computed_at=NOW,
        )


# ---------------------------------------------------------------------------
# BOM and material cost
# ---------------------------------------------------------------------------


def test_fixed_price_line_requires_price_and_currency():
    with pytest.raises(ValidationError):
        BomLine(
            bom_line_id="L1",
            product_model_id="PM-001",
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            quantity=1,
            quantity_unit="EA",
            price_mode=PriceMode.FIXED,
        )
    with pytest.raises(ValidationError):
        BomLine(
            bom_line_id="L1",
            product_model_id="PM-001",
            part_id="P-0001",
            spec_values={"size_mm": 5.0},
            quantity=1,
            quantity_unit="EA",
            price_mode=PriceMode.AUTO,
            fixed_unit_price=10.0,
            fixed_currency="KRW",
        )


def test_incomplete_cost_must_not_present_a_total():
    unpriced = BomLineCost(
        bom_line_id="L2",
        part_id="P-0002",
        part_name="LED B02",
        spec_values={"size_mm": 6.0},
        quantity=1,
        quantity_unit="EA",
        price_basis=PriceBasis.NEEDS_REVIEW,
        currency="KRW",
        issues=(IssueCode.NO_CONFIRMED_PRICE,),
    )
    with pytest.raises(ValidationError):
        MaterialCost(
            product_model_id="PM-001",
            product_name="M",
            currency="KRW",
            completeness=Completeness.INCOMPLETE,
            lines=(_line_cost(), unpriced),
            total_material_cost=200.0,
            computed_at=NOW,
        )
    ok = MaterialCost(
        product_model_id="PM-001",
        product_name="M",
        currency="KRW",
        completeness=Completeness.INCOMPLETE,
        lines=(_line_cost(), unpriced),
        computed_at=NOW,
    )
    assert ok.total_material_cost is None


def test_complete_cost_total_must_equal_line_sum():
    with pytest.raises(ValidationError):
        MaterialCost(
            product_model_id="PM-001",
            product_name="M",
            currency="KRW",
            completeness=Completeness.COMPLETE,
            lines=(_line_cost(),),
            total_material_cost=999.0,
            shares=(
                CostShare(bom_line_id="L1", part_name="LED A01", line_cost=200.0, share=1.0),
            ),
            computed_at=NOW,
        )


def test_complete_cost_shares_must_sum_to_one():
    with pytest.raises(ValidationError):
        MaterialCost(
            product_model_id="PM-001",
            product_name="M",
            currency="KRW",
            completeness=Completeness.COMPLETE,
            lines=(_line_cost(),),
            total_material_cost=200.0,
            shares=(
                CostShare(bom_line_id="L1", part_name="LED A01", line_cost=200.0, share=0.7),
            ),
            computed_at=NOW,
        )


def test_basis_counts_must_cover_every_line_when_given():
    with pytest.raises(ValidationError):
        MaterialCost(
            product_model_id="PM-001",
            product_name="M",
            currency="KRW",
            completeness=Completeness.COMPLETE,
            lines=(_line_cost(),),
            total_material_cost=200.0,
            shares=(
                CostShare(bom_line_id="L1", part_name="LED A01", line_cost=200.0, share=1.0),
            ),
            basis_counts={PriceBasis.ESTIMATED_MODEL: 1, PriceBasis.CONFIRMED: 1},
            computed_at=NOW,
        )


# ---------------------------------------------------------------------------
# update history
# ---------------------------------------------------------------------------


def test_delta_arithmetic_is_consistent():
    with pytest.raises(ValidationError):
        ProductCostDelta(
            product_model_id="PM-001",
            product_name="M",
            before_total=100.0,
            after_total=110.0,
            delta_amount=5.0,
            delta_pct=10.0,
            completeness=Completeness.COMPLETE,
            currency="KRW",
        )
    ok = ProductCostDelta(
        product_model_id="PM-001",
        product_name="M",
        before_total=100.0,
        after_total=110.0,
        delta_amount=10.0,
        delta_pct=10.0,
        completeness=Completeness.COMPLETE,
        currency="KRW",
    )
    assert ok.delta_amount == 10.0


def test_failed_update_requires_error_and_restore_requires_reference():
    with pytest.raises(ValidationError):
        UpdateEvent(update_id="U1", at=NOW, kind=UpdateKind.PRICE_BULK, status=UpdateStatus.FAILED)
    with pytest.raises(ValidationError):
        UpdateEvent(update_id="U2", at=NOW, kind=UpdateKind.RESTORE, status=UpdateStatus.SUCCEEDED)


def test_update_snapshot_ids_must_match_affected_products():
    with pytest.raises(ValidationError):
        UpdateEvent(
            update_id="U3",
            at=NOW,
            kind=UpdateKind.PRICE_BULK,
            status=UpdateStatus.SUCCEEDED,
            affected=(
                ProductCostDelta(
                    product_model_id="PM-001",
                    product_name="M",
                    before_total=100.0,
                    after_total=110.0,
                    delta_amount=10.0,
                    delta_pct=10.0,
                    completeness=Completeness.COMPLETE,
                    currency="KRW",
                ),
            ),
            before_snapshot_ids=(),
            after_snapshot_ids=("S2",),
        )


# ---------------------------------------------------------------------------
# request DTOs do not expose statistical settings
# ---------------------------------------------------------------------------


def test_price_input_row_needs_identity():
    with pytest.raises(ValidationError):
        PriceInputRow(spec_values={"size_mm": 1}, unit_price=10, effective_from=date(2026, 12, 1))


def test_bom_line_input_rejects_zero_quantity():
    with pytest.raises(ValidationError):
        BomLineInput(part_id="P-0001", quantity=0, quantity_unit="EA")


def test_no_user_facing_algorithm_setting_in_dtos():
    forbidden = {"algorithm", "ridge_alpha", "cv_folds", "polynomial_degree", "learning_rate"}
    names = set(BomLineInput.model_fields) | set(PriceInputRow.model_fields)
    for dto_name in ("RegisterPriceRequest", "BulkPriceRequest", "RefreshRequest", "BomReplaceRequest"):
        module = __import__("r2.backend.core.contracts.dto", fromlist=[dto_name])
        names |= set(getattr(module, dto_name).model_fields)
    assert not (forbidden & names)


# ---------------------------------------------------------------------------
# WO-0002 × WO-0003 integration: every IssueCode has a Korean screen label
# ---------------------------------------------------------------------------

def test_every_issue_code_has_a_korean_screen_label():
    """The frontend label map must cover the contract's IssueCode, including
    ``fixed_source_required`` and ``similar_needs_approval`` (WO-R2-B01-0002 §4)."""

    import re
    from pathlib import Path

    format_ts = (
        Path(__file__).resolve().parents[2] / "r2" / "frontend" / "src" / "lib" / "format.ts"
    ).read_text(encoding="utf-8")
    block = re.search(r"export const issueLabel: Record<string, string> = \{(.*?)\n\};", format_ts, re.S)
    assert block, "issueLabel map not found in r2/frontend/src/lib/format.ts"
    labels = dict(re.findall(r"^\s*([a-z_]+):\s*'([^']+)'", block.group(1), re.M))
    missing = {code.value for code in IssueCode} - set(labels)
    assert not missing, f"IssueCode without a Korean label: {sorted(missing)}"
    assert labels["fixed_source_required"] == "고정 단가 출처 필요"
    assert labels["similar_needs_approval"] == "유사 사양 확인 필요"
    assert all(label.strip() for label in labels.values())
