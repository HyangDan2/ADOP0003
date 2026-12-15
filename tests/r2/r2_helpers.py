"""Helpers shared by the R2 Gate B pricing tests.

The sample dataset already contains the states the work order asks about (old
prices, a foreign-currency part, a fixed-price line, parts with too few
observations). Some policies need *exact* control over the distance, the 적용일
or the record origin, so those cases build the contract entities directly — the
same way ``tests/r2/test_contracts.py`` does.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from r2.backend.core.contracts.entities import Part, PriceObservation, SpecDefinition
from r2.backend.core.contracts.enums import (
    ObservationState,
    PriceSource,
    RecordOrigin,
    SpecValueType,
)

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
TODAY = date(2026, 12, 15)


class Synthetic:
    """Builders for contract entities with controlled evidence."""

    def __init__(self) -> None:
        self.counter = 0

    def part(
        self,
        *,
        part_id: str = "P-TST-01",
        code: str = "TST-0001",
        origin: RecordOrigin = RecordOrigin.SAMPLE,
        currency: str = "KRW",
        price_unit: str = "EA",
        name: str = "테스트 부품",
    ) -> Part:
        return Part(
            part_id=part_id,
            code=code,
            name=name,
            category="TEST",
            spec_definitions=(
                SpecDefinition(
                    key="size_mm",
                    label="크기",
                    value_type=SpecValueType.NUMBER,
                    unit="mm",
                    min_value=1.0,
                    max_value=1000.0,
                    sort_order=0,
                ),
                SpecDefinition(
                    key="grade",
                    label="등급",
                    value_type=SpecValueType.CATEGORY,
                    options=("A", "B", "C"),
                    sort_order=1,
                ),
            ),
            default_currency=currency,
            default_price_unit=price_unit,
            origin=origin,
            created_at=NOW,
            updated_at=NOW,
        )

    def observation(
        self,
        part: Part,
        *,
        size: float,
        grade: str = "A",
        price: float,
        effective_from: date = date(2026, 1, 1),
        index: int | None = None,
        revision_no: int = 1,
        supersedes: str | None = None,
        superseded_by: str | None = None,
        state: ObservationState = ObservationState.ACTIVE,
        currency: str | None = None,
        price_unit: str | None = None,
    ) -> PriceObservation:
        self.counter += 1
        number = index if index is not None else self.counter
        return PriceObservation(
            observation_id=f"PO-T-{number:04d}",
            part_id=part.part_id,
            spec_values={"size_mm": size, "grade": grade},
            unit_price=price,
            currency=currency or part.default_currency,
            price_unit=price_unit or part.default_price_unit,
            effective_from=effective_from,
            source=PriceSource.SAMPLE,
            source_ref="synthetic",
            recorded_at=NOW,
            revision_no=revision_no,
            supersedes=supersedes,
            superseded_by=superseded_by,
            state=state,
            origin=part.origin,
        )


def products(client) -> dict[str, dict]:
    return {item["product_model_id"]: item for item in client.get("/api/v2/products").json()["items"]}


def product_detail(client, ref: str) -> dict:
    return client.get(f"/api/v2/products/{ref}").json()


def product_costs(client) -> dict[str, dict]:
    """Every product model's computed cost, keyed by id."""

    return {
        item["product_model_id"]: product_detail(client, item["product_model_id"])["cost"]
        for item in client.get("/api/v2/products?limit=200").json()["items"]
    }


def first_price_row(client, category: str = "PCB") -> tuple[dict, dict, dict]:
    """(part list item, part detail, first price-table row) for one part."""

    part = client.get(f"/api/v2/parts?category={category}&limit=1").json()["items"][0]
    detail = client.get(f"/api/v2/parts/{part['part_id']}").json()
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    return part, detail, table["rows"][0]


def models_using(costs: dict[str, dict], part_id: str) -> set[str]:
    return {
        product_id
        for product_id, cost in costs.items()
        if any(line["part_id"] == part_id for line in cost["lines"])
    }


def confirmed_line(client, product_ref: str = "PM-001") -> tuple[dict, dict]:
    """A BOM line priced by a confirmed observation, plus the row it came from.

    Probes must use the exact specification a model actually applies — a price
    registered for a different specification of the same part changes nothing.
    """

    detail = product_detail(client, product_ref)
    line = next(
        item
        for item in detail["cost"]["lines"]
        if item["price_basis"] == "confirmed" and item["line_cost"] is not None
    )
    table = client.get(f"/api/v2/parts/{line['part_id']}/price-table").json()
    row = next(item for item in table["rows"] if item["spec_values"] == line["spec_values"])
    return line, row

