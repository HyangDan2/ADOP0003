"""R2 B0.1 — row mapping between the frozen contract entities and SQLite rows.

The contract entities (``r2/backend/core/contracts/entities.py``) stay the only
shape application code sees; this module is the single place that knows the column
layout. Two invariants are implemented here rather than in the engine:

* a stored row is the serialised entity — no column loses information that the
  contract carries (``payload``/JSON columns hold the nested parts);
* a confirmed price observation is **immutable once written**: only
  ``superseded_by``, ``present`` and ``voided_by`` may change afterwards, and a
  content change always arrives as a new ``observation_id``. That is what lets the
  state synchroniser compare a cheap signature instead of re-hashing 1,200 rows on
  every write.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from ..core.contracts.dto import PriceInputRow
from ..core.contracts.entities import (
    BomLine,
    CostSnapshot,
    Part,
    PriceObservation,
    PricingModel,
    ProductModel,
    SpecDefinition,
    UpdateEvent,
)
from .db import from_iso, to_iso


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def loads(value: str) -> Any:
    return json.loads(value)


def short_hash(value: Any) -> str:
    return hashlib.sha256(dumps(value).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# parts / spec definitions
# ---------------------------------------------------------------------------


def part_row(part: Part, *, present: int = 1) -> dict[str, Any]:
    return {
        "part_id": part.part_id,
        "code": part.code,
        "name": part.name,
        "category": part.category,
        "default_currency": part.default_currency,
        "default_price_unit": part.default_price_unit,
        "status": part.status.value,
        "origin": part.origin.value,
        "revision": part.revision,
        "created_at": to_iso(part.created_at),
        "updated_at": to_iso(part.updated_at),
        "present": present,
    }


def spec_definition_rows(part: Part) -> list[dict[str, Any]]:
    return [
        {
            "part_id": part.part_id,
            "spec_key": spec.key,
            "label": spec.label,
            "value_type": spec.value_type.value,
            "unit": spec.unit,
            "required": 1 if spec.required else 0,
            "options": dumps(list(spec.options)),
            "min_value": spec.min_value,
            "max_value": spec.max_value,
            "sort_order": spec.sort_order,
        }
        for spec in part.spec_definitions
    ]


def spec_definition_from_row(row: Any) -> SpecDefinition:
    return SpecDefinition(
        key=row["spec_key"],
        label=row["label"],
        value_type=row["value_type"],
        unit=row["unit"],
        required=bool(row["required"]),
        options=tuple(loads(row["options"])),
        min_value=row["min_value"],
        max_value=row["max_value"],
        sort_order=row["sort_order"],
    )


def part_from_rows(row: Any, spec_rows: Iterable[Any]) -> Part:
    return Part(
        part_id=row["part_id"],
        code=row["code"],
        name=row["name"],
        category=row["category"],
        spec_definitions=tuple(
            spec_definition_from_row(spec) for spec in sorted(spec_rows, key=lambda spec: spec["sort_order"])
        ),
        default_currency=row["default_currency"],
        default_price_unit=row["default_price_unit"],
        status=row["status"],
        origin=row["origin"],
        revision=row["revision"],
        created_at=from_iso(row["created_at"]),
        updated_at=from_iso(row["updated_at"]),
    )


# ---------------------------------------------------------------------------
# price observations
# ---------------------------------------------------------------------------


def observation_row(
    obs: PriceObservation, *, present: int = 1, voided_by: str | None = None
) -> dict[str, Any]:
    return {
        "observation_id": obs.observation_id,
        "part_id": obs.part_id,
        "spec_fingerprint": observation_fingerprint(obs),
        "spec_values": dumps(obs.spec_values),
        "unit_price": obs.unit_price,
        "currency": obs.currency,
        "price_unit": obs.price_unit,
        "effective_from": obs.effective_from.isoformat(),
        "source": obs.source.value,
        "source_ref": obs.source_ref,
        "note": obs.note,
        "recorded_at": to_iso(obs.recorded_at),
        "revision_no": obs.revision_no,
        "supersedes": obs.supersedes,
        "superseded_by": obs.superseded_by,
        "state": obs.state.value,
        "origin": obs.origin.value,
        "present": present,
        "voided_by": voided_by,
    }


def observation_fingerprint(obs: PriceObservation) -> str:
    # Late import keeps records.py free of a pricing-service dependency cycle.
    from ..service.pricing import spec_fingerprint

    return spec_fingerprint(obs.spec_values)


def observation_from_row(row: Any) -> PriceObservation:
    return PriceObservation(
        observation_id=row["observation_id"],
        part_id=row["part_id"],
        spec_values=loads(row["spec_values"]),
        unit_price=row["unit_price"],
        currency=row["currency"],
        price_unit=row["price_unit"],
        effective_from=date.fromisoformat(row["effective_from"]),
        source=row["source"],
        source_ref=row["source_ref"],
        note=row["note"],
        recorded_at=from_iso(row["recorded_at"]),
        revision_no=row["revision_no"],
        supersedes=row["supersedes"],
        superseded_by=row["superseded_by"],
        state=row["state"],
        origin=row["origin"],
    )


# ---------------------------------------------------------------------------
# product models / BOM lines
# ---------------------------------------------------------------------------


def product_row(product: ProductModel, *, present: int = 1) -> dict[str, Any]:
    return {
        "product_model_id": product.product_model_id,
        "code": product.code,
        "name": product.name,
        "description": product.description,
        "currency": product.currency,
        "status": product.status.value,
        "origin": product.origin.value,
        "revision": product.revision,
        "created_at": to_iso(product.created_at),
        "updated_at": to_iso(product.updated_at),
        "present": present,
    }


def product_from_row(row: Any) -> ProductModel:
    return ProductModel(
        product_model_id=row["product_model_id"],
        code=row["code"],
        name=row["name"],
        description=row["description"],
        currency=row["currency"],
        status=row["status"],
        origin=row["origin"],
        revision=row["revision"],
        created_at=from_iso(row["created_at"]),
        updated_at=from_iso(row["updated_at"]),
    )


def bom_line_row(line: BomLine, *, product_revision: int, present: int = 1) -> dict[str, Any]:
    return {
        "product_model_id": line.product_model_id,
        "product_revision": product_revision,
        "bom_line_id": line.bom_line_id,
        "part_id": line.part_id,
        "spec_values": dumps(line.spec_values),
        "quantity": line.quantity,
        "quantity_unit": line.quantity_unit,
        "price_mode": line.price_mode.value,
        "fixed_unit_price": line.fixed_unit_price,
        "fixed_currency": line.fixed_currency,
        "note": line.note,
        "sort_order": line.sort_order,
        "present": present,
    }


def bom_line_from_row(row: Any) -> BomLine:
    return BomLine(
        bom_line_id=row["bom_line_id"],
        product_model_id=row["product_model_id"],
        part_id=row["part_id"],
        spec_values=loads(row["spec_values"]),
        quantity=row["quantity"],
        quantity_unit=row["quantity_unit"],
        price_mode=row["price_mode"],
        fixed_unit_price=row["fixed_unit_price"],
        fixed_currency=row["fixed_currency"],
        note=row["note"],
        sort_order=row["sort_order"],
    )


# ---------------------------------------------------------------------------
# cost snapshots
# ---------------------------------------------------------------------------


def snapshot_row(snapshot: CostSnapshot) -> dict[str, Any]:
    return {
        "snapshot_id": snapshot.snapshot_id,
        "product_model_id": snapshot.product_model_id,
        "computed_at": to_iso(snapshot.computed_at),
        "trigger": snapshot.trigger.value,
        "completeness": snapshot.completeness.value,
        "total_material_cost": snapshot.total_material_cost,
        "currency": snapshot.currency,
        "lines": dumps([line.model_dump(mode="json") for line in snapshot.lines]),
        "note": snapshot.note,
    }


def snapshot_from_row(row: Any) -> CostSnapshot:
    return CostSnapshot(
        snapshot_id=row["snapshot_id"],
        product_model_id=row["product_model_id"],
        computed_at=from_iso(row["computed_at"]),
        trigger=row["trigger"],
        completeness=row["completeness"],
        total_material_cost=row["total_material_cost"],
        currency=row["currency"],
        lines=tuple(loads(row["lines"])),
        note=row["note"],
    )


# ---------------------------------------------------------------------------
# update events / undo records
# ---------------------------------------------------------------------------


def update_event_row(event: UpdateEvent) -> dict[str, Any]:
    return {
        "update_id": event.update_id,
        "at": to_iso(event.at),
        "kind": event.kind.value,
        "status": event.status.value,
        "message": event.message,
        "batch_id": event.batch_id,
        "part_count": len(event.part_ids),
        "affected_count": len(event.affected),
        "restored_from": event.restored_from,
        "payload": event.model_dump_json(),
    }


def update_event_from_row(row: Any) -> UpdateEvent:
    return UpdateEvent.model_validate_json(row["payload"])


@dataclass
class UndoRecord:
    """Persisted undo material of one update (what ``restore`` needs).

    Kept separate from the engine dataclass so the storage layer carries no service
    import; ``persistent_engine`` converts it to ``UpdateUndo``.
    """

    part_ids: list[str] = field(default_factory=list)
    observations_before: list[dict[str, Any]] = field(default_factory=list)
    created_observation_ids: list[str] = field(default_factory=list)
    bom_before: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def as_kwargs(self) -> dict[str, Any]:
        return {
            "part_ids": list(self.part_ids),
            "observations_before": [dict(row) for row in self.observations_before],
            "created_observation_ids": list(self.created_observation_ids),
            "bom_before": {key: [dict(line) for line in lines] for key, lines in self.bom_before.items()},
        }

    def to_row(self, update_id: str) -> dict[str, Any]:
        return {
            "update_id": update_id,
            "part_ids": dumps(list(self.part_ids)),
            "observations_before": dumps(self.observations_before),
            "created_observation_ids": dumps(list(self.created_observation_ids)),
            "bom_before": dumps(self.bom_before),
        }

    @classmethod
    def from_row(cls, row: Any) -> "UndoRecord":
        return cls(
            part_ids=list(loads(row["part_ids"])),
            observations_before=list(loads(row["observations_before"])),
            created_observation_ids=list(loads(row["created_observation_ids"])),
            bom_before=dict(loads(row["bom_before"])),
        )


# ---------------------------------------------------------------------------
# pricing models
# ---------------------------------------------------------------------------


def pricing_model_row(model: PricingModel) -> dict[str, Any]:
    return {
        "part_id": model.part_id,
        "model_id": model.model_id,
        "algorithm": model.algorithm.value,
        "feature_keys": dumps(list(model.feature_keys)),
        "coefficients": dumps(model.coefficients),
        "intercept": model.intercept,
        "metrics": model.metrics.model_dump_json(),
        "trained_at": to_iso(model.trained_at),
        "status": model.status.value,
        "training_fingerprint": model.training_fingerprint,
        "n_observations": model.metrics.n_observations,
        "rmse": model.metrics.rmse,
    }


def pricing_model_from_row(row: Any) -> PricingModel:
    from ..core.contracts.entities import ModelMetrics

    return PricingModel(
        model_id=row["model_id"],
        part_id=row["part_id"],
        algorithm=row["algorithm"],
        feature_keys=tuple(loads(row["feature_keys"])),
        coefficients=dict(loads(row["coefficients"])),
        intercept=row["intercept"],
        metrics=ModelMetrics.model_validate_json(row["metrics"]),
        trained_at=from_iso(row["trained_at"]),
        status=row["status"],
        training_fingerprint=row["training_fingerprint"],
    )


# ---------------------------------------------------------------------------
# pending sample batch
# ---------------------------------------------------------------------------


def pending_rows_payload(rows: Iterable[PriceInputRow]) -> str:
    return dumps([row.model_dump(mode="json") for row in rows])


def pending_rows_from_payload(payload: str) -> list[PriceInputRow]:
    return [PriceInputRow.model_validate(row) for row in loads(payload)]


# ---------------------------------------------------------------------------
# engine state
# ---------------------------------------------------------------------------


@dataclass
class EngineState:
    """The engine's working state, as references to the engine's own containers.

    ``SqliteStore.commit`` diffs this against the persisted index, so no copy of the
    state is made per write.
    """

    parts: dict[str, Part]
    observations: list[PriceObservation]
    products: dict[str, ProductModel]
    bom: dict[str, list[BomLine]]
    updates: list[UpdateEvent]
    snapshots: dict[str, CostSnapshot]
    undo: dict[str, UndoRecord]
    pricers: dict[str, PricingModel | None]
    pending_rows: list[PriceInputRow]
    pending_label: str | None


__all__ = [
    "dumps",
    "loads",
    "short_hash",
    "part_row",
    "spec_definition_rows",
    "spec_definition_from_row",
    "part_from_rows",
    "observation_row",
    "observation_from_row",
    "observation_fingerprint",
    "product_row",
    "product_from_row",
    "bom_line_row",
    "bom_line_from_row",
    "snapshot_row",
    "snapshot_from_row",
    "update_event_row",
    "update_event_from_row",
    "UndoRecord",
    "pricing_model_row",
    "pricing_model_from_row",
    "pending_rows_payload",
    "pending_rows_from_payload",
    "EngineState",
]
