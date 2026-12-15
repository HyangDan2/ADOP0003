"""R2 B0.1 — reference material-cost calculation (Gate A prototype).

Boundaries enforced here:

* a BOM line cost is ``unit_price * quantity`` in one currency and one unit —
  no silent currency conversion and no silent unit conversion;
* a part price is resolved by :func:`pricing.make_quote` and carries its basis;
* one unpriced line makes the whole product cost ``INCOMPLETE`` with no total, so
  a partial sum can never be mistaken for a complete material cost;
* the only ratio produced is the share of each line inside the model's own
  material-cost sum, and the denominator is named explicitly (no business
  Cost Ratio is assumed).
"""

from __future__ import annotations

from datetime import date, datetime

from ..core.contracts.entities import (
    BomLine,
    BomLineCost,
    CostShare,
    MaterialCost,
    Part,
    PriceObservation,
    ProductModel,
)
from ..core.contracts.enums import Completeness, IssueCode, PriceMode, PriceBasis
from .pricing import TrainedPricer, make_quote, utcnow


def _unpriced_line(
    line: BomLine,
    part: Part | None,
    price_unit: str,
    currency: str,
    issues: tuple[IssueCode, ...],
) -> BomLineCost:
    return BomLineCost(
        bom_line_id=line.bom_line_id,
        part_id=line.part_id,
        part_name=part.name if part else line.part_id,
        category=part.category if part else "",
        spec_values=line.spec_values,
        quantity=line.quantity,
        quantity_unit=line.quantity_unit,
        unit_price=None,
        price_basis=PriceBasis.NEEDS_REVIEW,
        currency=currency,
        line_cost=None,
        issues=issues,
    )


def material_cost_from_lines(
    *,
    product_model_id: str,
    product_name: str,
    currency: str,
    lines: tuple[BomLineCost, ...],
    computed_at: datetime,
) -> MaterialCost:
    """Rebuild a MaterialCost from already-computed lines (e.g. a snapshot)."""
    priced = [line for line in lines if line.line_cost is not None]
    complete = bool(lines) and len(priced) == len(lines)
    total = round(sum(line.line_cost or 0.0 for line in priced), 2) if complete else None
    shares: list[CostShare] = []
    if complete and total and total > 0:
        shares = [
            CostShare(
                bom_line_id=line.bom_line_id,
                part_name=line.part_name,
                category=line.category,
                line_cost=line.line_cost or 0.0,
                share=round((line.line_cost or 0.0) / total, 6),
            )
            for line in priced
        ]
    basis_counts: dict[PriceBasis, int] = {}
    for line in lines:
        basis_counts[line.price_basis] = basis_counts.get(line.price_basis, 0) + 1
    return MaterialCost(
        product_model_id=product_model_id,
        product_name=product_name,
        currency=currency,
        completeness=Completeness.COMPLETE if complete else Completeness.INCOMPLETE,
        lines=lines,
        total_material_cost=total,
        shares=tuple(shares),
        basis_counts=basis_counts,
        computed_at=computed_at,
    )


def compute_material_cost(
    product: ProductModel,
    lines: list[BomLine],
    parts: dict[str, Part],
    observations: dict[str, list[PriceObservation]],
    pricers: dict[str, TrainedPricer | None],
    *,
    as_of: date | None = None,
    computed_at: datetime | None = None,
) -> MaterialCost:
    computed_at = computed_at or utcnow()
    line_costs: list[BomLineCost] = []

    for line in sorted(lines, key=lambda item: (item.sort_order, item.bom_line_id)):
        part = parts.get(line.part_id)
        if part is None:
            line_costs.append(
                _unpriced_line(line, None, product.currency, product.currency, (IssueCode.UNKNOWN_PART,))
            )
            continue
        try:
            # specification must exist in the part schema even for a fixed line
            from .pricing import validate_spec

            validate_spec(part, line.spec_values)
        except ValueError:
            line_costs.append(
                _unpriced_line(
                    line, part, product.currency, product.currency, (IssueCode.SPEC_MISMATCH,)
                )
            )
            continue

        if line.price_mode is PriceMode.FIXED:
            assert line.fixed_unit_price is not None and line.fixed_currency is not None
            if line.fixed_currency != product.currency:
                line_costs.append(
                    _unpriced_line(
                        line, part, product.currency, product.currency, (IssueCode.CURRENCY_MISMATCH,)
                    )
                )
                continue
            if line.quantity_unit != part.default_price_unit:
                line_costs.append(
                    _unpriced_line(
                        line, part, product.currency, product.currency, (IssueCode.UNIT_MISMATCH,)
                    )
                )
                continue
            unit_price = round(line.fixed_unit_price, 4)
            line_costs.append(
                BomLineCost(
                    bom_line_id=line.bom_line_id,
                    part_id=line.part_id,
                    part_name=part.name,
                    category=part.category,
                    spec_values=line.spec_values,
                    quantity=line.quantity,
                    quantity_unit=line.quantity_unit,
                    unit_price=unit_price,
                    price_basis=PriceBasis.CONTRACT_FIXED,
                    currency=product.currency,
                    line_cost=round(line.quantity * unit_price, 2),
                )
            )
            continue

        quote = make_quote(
            part,
            observations.get(line.part_id, []),
            line.spec_values,
            as_of=as_of,
            pricer=pricers.get(line.part_id, None),
            currency=product.currency,
            price_unit=line.quantity_unit,
        )
        if quote.basis is PriceBasis.NEEDS_REVIEW or quote.unit_price is None:
            line_costs.append(
                _unpriced_line(
                    line,
                    part,
                    line.quantity_unit,
                    product.currency,
                    quote.issues or (IssueCode.NO_CONFIRMED_PRICE,),
                )
            )
            continue
        line_costs.append(
            BomLineCost(
                bom_line_id=line.bom_line_id,
                part_id=line.part_id,
                part_name=part.name,
                category=part.category,
                spec_values=line.spec_values,
                quantity=line.quantity,
                quantity_unit=line.quantity_unit,
                unit_price=quote.unit_price,
                price_basis=quote.basis,
                currency=quote.currency,
                line_cost=round(line.quantity * quote.unit_price, 2),
                model_id=quote.model_id,
                source_observation_id=quote.source_observation_id,
            )
        )

    priced = [line for line in line_costs if line.line_cost is not None]
    complete = bool(line_costs) and len(priced) == len(line_costs)
    total = round(sum(line.line_cost or 0.0 for line in priced), 2) if complete else None
    shares: list[CostShare] = []
    if complete and total and total > 0:
        for line in priced:
            shares.append(
                CostShare(
                    bom_line_id=line.bom_line_id,
                    part_name=line.part_name,
                    category=line.category,
                    line_cost=line.line_cost or 0.0,
                    share=round((line.line_cost or 0.0) / total, 6),
                )
            )
    basis_counts: dict[PriceBasis, int] = {}
    for line in line_costs:
        basis_counts[line.price_basis] = basis_counts.get(line.price_basis, 0) + 1

    return MaterialCost(
        product_model_id=product.product_model_id,
        product_name=product.name,
        currency=product.currency,
        completeness=Completeness.COMPLETE if complete else Completeness.INCOMPLETE,
        lines=tuple(line_costs),
        total_material_cost=total,
        shares=tuple(shares),
        basis_counts=basis_counts,
        computed_at=computed_at,
    )
