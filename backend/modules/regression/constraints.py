"""Response constraint handling (WO-0002 R07).

Four semantics are frozen on the response entity: ``continuous``, ``bounded``,
``percentage_0_100`` (fixed to [0, 100]) and ``sum_100_group`` (every predicted member
of a group must sum to 100). Violations are reported, never clipped away.

``sum_100_group`` additionally supports one explicit, auditable correction policy,
selected when the model is fitted and stored with it:

* ``report`` (default): predictions are returned unchanged and a
  ``ConstraintViolation`` is emitted when a group does not sum to 100.
* ``proportional``: the group's predictions are scaled by ``100 / sum`` so the ratio
  between components is preserved; the raw and delivered values are both kept in the
  prediction explanation.

No policy truncates individual values to the bounds — bounded/percentage violations
always surface to the caller.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from backend.core.contracts.entities import ConstraintViolation, ResponseSchemaEntry
from backend.core.contracts.enums import ConstraintType

SUM_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Adjustment:
    response_id: str
    group_id: str
    raw_value: float
    adjusted_value: float


def check_constraints(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> list[ConstraintViolation]:
    violations: list[ConstraintViolation] = []
    for entry in entries:
        if entry.response_id not in predicted:
            continue
        value = float(predicted[entry.response_id])
        if entry.min_value is not None and value < entry.min_value - SUM_TOLERANCE:
            violations.append(
                ConstraintViolation(
                    response_id=entry.response_id,
                    constraint_type=entry.constraint_type,
                    message=f"{entry.display_name}={value:.6g} is below {entry.min_value:g}",
                    value=value,
                    min_value=entry.min_value,
                    max_value=entry.max_value,
                    group_id=entry.group_id,
                )
            )
        if entry.max_value is not None and value > entry.max_value + SUM_TOLERANCE:
            violations.append(
                ConstraintViolation(
                    response_id=entry.response_id,
                    constraint_type=entry.constraint_type,
                    message=f"{entry.display_name}={value:.6g} is above {entry.max_value:g}",
                    value=value,
                    min_value=entry.min_value,
                    max_value=entry.max_value,
                    group_id=entry.group_id,
                )
            )

    for group_id, members in group_members(entries).items():
        values = [float(predicted[member.response_id]) for member in members if member.response_id in predicted]
        if len(values) != len(members):
            # The caller asked for a subset of the group; a sum check is undefined.
            continue
        total = float(sum(values))
        if abs(total - 100.0) > SUM_TOLERANCE:
            violations.append(
                ConstraintViolation(
                    response_id=members[0].response_id,
                    constraint_type=ConstraintType.SUM_100_GROUP,
                    message=(
                        f"group {group_id!r} sums to {total:.6g}, not 100 "
                        f"({', '.join(member.name for member in members)})"
                    ),
                    value=total,
                    min_value=0.0,
                    max_value=100.0,
                    group_id=group_id,
                )
            )
    return violations


def group_members(
    entries: Sequence[ResponseSchemaEntry],
) -> dict[str, list[ResponseSchemaEntry]]:
    groups: dict[str, list[ResponseSchemaEntry]] = {}
    for entry in entries:
        if entry.constraint_type is ConstraintType.SUM_100_GROUP and entry.group_id:
            groups.setdefault(entry.group_id, []).append(entry)
    return groups


def apply_sum_100_correction(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> tuple[dict[str, float], list[Adjustment]]:
    """Scale each complete sum-100 group to 100, preserving component ratios.

    Returns the delivered values and the audited adjustments. A group whose raw sum is
    not positive cannot be scaled without inventing values, so it is left untouched and
    the violation stays visible through :func:`check_constraints`.
    """

    delivered = {key: float(value) for key, value in predicted.items()}
    adjustments: list[Adjustment] = []
    for group_id, members in group_members(entries).items():
        if any(member.response_id not in delivered for member in members):
            continue
        raw_values = [delivered[member.response_id] for member in members]
        total = float(sum(raw_values))
        if abs(total - 100.0) <= SUM_TOLERANCE:
            continue
        if total <= SUM_TOLERANCE:
            continue
        factor = 100.0 / total
        for member, raw in zip(members, raw_values):
            value = raw * factor
            delivered[member.response_id] = value
            adjustments.append(
                Adjustment(
                    response_id=member.response_id,
                    group_id=group_id,
                    raw_value=raw,
                    adjusted_value=value,
                )
            )
    return delivered, adjustments


def explain_group_balance(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> dict[str, dict[str, float]]:
    summary: dict[str, dict[str, float]] = {}
    for group_id, members in group_members(entries).items():
        if any(member.response_id not in predicted for member in members):
            continue
        total = float(sum(float(predicted[member.response_id]) for member in members))
        summary[group_id] = {"sum": total, "members": float(len(members))}
    return summary


__all__ = [
    "SUM_TOLERANCE",
    "Adjustment",
    "check_constraints",
    "group_members",
    "apply_sum_100_correction",
    "explain_group_balance",
]
