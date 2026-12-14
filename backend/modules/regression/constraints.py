"""Response constraint handling (WO-0002 R07, R1.1 WO-R11-0002).

Four semantics are frozen on the response entity: ``continuous``, ``bounded``,
``percentage_0_100`` (fixed to [0, 100]) and ``sum_100_group`` (every predicted member
of a group must sum to 100). A constraint is *detected* on every prediction; whether it
is also *projected* (enforced) is a per-model setting recorded with the model version,
so a stored model replays exactly the same handling.

Policies (``constraints`` block of the model hyperparameters)
------------------------------------------------------------
``sum_100_correction``
    * ``report`` (default) — predictions are returned unchanged and a
      ``ConstraintViolation`` is emitted when a group does not sum to 100. This is the
      R1.0 behaviour and stays the default: a constraint is never silently applied.
    * ``proportional`` — the group's predictions are scaled by ``100 / sum`` so the
      ratio between components is preserved (R1.0 option, unchanged).
    * ``bounded`` — each member is first clipped into its own ``[min, max]`` and the
      group is then moved onto the exact 100 plane by a bounded simplex projection:
      the remaining distance is distributed over the members that still have room in
      the needed direction. The result respects every member bound and sums to 100 to
      machine precision (``|sum - 100| <= 1e-6``; measured ~1e-13).
``bounds``
    * ``report`` (default) — bounds are only reported, never applied (R1.0 behaviour).
    * ``clip`` — each predicted value is clipped into the response's ``[min, max]``.

Every projection is audited: the delivered values and a per-response identifier are
returned, and the caller keeps the raw value in the prediction explanation. Values
that cannot be projected (a group that is incomplete, a zero/negative total for
proportional scaling, a non-finite value, or bounds that make 100 unreachable) are
**not** guessed at: they are left as computed, tagged with a token that says why, and
the violation stays visible through :func:`check_constraints`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from backend.core.contracts.entities import ConstraintViolation, ResponseSchemaEntry
from backend.core.contracts.enums import ConstraintType

SUM_TOLERANCE = 1e-6
EXACT_SUM_TOLERANCE = 1e-9
GROUP_TARGET = 100.0

BOUND_POLICIES = ("report", "clip")
SUM_100_POLICIES = ("report", "proportional", "bounded")

TOKEN_NONNEGATIVE_CLIP = "nonnegative_clip"
TOKEN_BOUNDS_CLIP = "bounds_clip"
TOKEN_PERCENTAGE_CLIP = "percentage_clip"
TOKEN_LOWER_CLIP = "lower_clip"
TOKEN_UPPER_CLIP = "upper_clip"
TOKEN_SUM_PROPORTIONAL = "sum_100_proportional"
TOKEN_SUM_BOUNDED = "sum_100_bounded"
TOKEN_SUM_ZERO_TOTAL = "sum_100_zero_total"
TOKEN_SUM_INFEASIBLE = "sum_100_infeasible"
TOKEN_SUM_INCOMPLETE = "sum_100_incomplete_group"
TOKEN_SUM_NONFINITE = "sum_100_nonfinite"


@dataclass(frozen=True)
class Adjustment:
    response_id: str
    group_id: str
    raw_value: float
    adjusted_value: float


@dataclass(frozen=True)
class ConstraintPolicy:
    sum_100_correction: str = "report"
    bounds: str = "report"

    @property
    def enforces(self) -> bool:
        return self.sum_100_correction != "report" or self.bounds != "report"

    def as_dict(self) -> dict[str, str]:
        return {"sum_100_correction": self.sum_100_correction, "bounds": self.bounds}


REPORT_ONLY = ConstraintPolicy()


@dataclass(frozen=True)
class ProjectionOutcome:
    """Delivered values plus the audit trail of the constraint handling."""

    values: dict[str, float]
    adjustments: tuple[Adjustment, ...] = ()
    applied: dict[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.adjustments)


def policy_from_hyperparameters(hyperparameters: Mapping[str, Any] | None) -> ConstraintPolicy:
    """Read the constraint policy from stored model hyperparameters (never raises)."""

    if not isinstance(hyperparameters, Mapping):
        return REPORT_ONLY
    block = hyperparameters.get("constraints")
    if not isinstance(block, Mapping):
        return REPORT_ONLY
    sum_policy = str(block.get("sum_100_correction", "report"))
    if sum_policy not in SUM_100_POLICIES:
        sum_policy = "report"
    bound_policy = str(block.get("bounds", "report"))
    if bound_policy not in BOUND_POLICIES:
        bound_policy = "report"
    return ConstraintPolicy(sum_100_correction=sum_policy, bounds=bound_policy)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def check_constraints(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> list[ConstraintViolation]:
    violations: list[ConstraintViolation] = []
    for entry in entries:
        if entry.response_id not in predicted:
            continue
        value = float(predicted[entry.response_id])
        if not math.isfinite(value):
            violations.append(
                ConstraintViolation(
                    response_id=entry.response_id,
                    constraint_type=entry.constraint_type,
                    message=f"{entry.display_name} is not a finite number ({value!r})",
                    value=None,
                    min_value=entry.min_value,
                    max_value=entry.max_value,
                    group_id=entry.group_id,
                )
            )
            continue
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
        if any(not math.isfinite(value) for value in values):
            violations.append(
                ConstraintViolation(
                    response_id=members[0].response_id,
                    constraint_type=ConstraintType.SUM_100_GROUP,
                    message=(
                        f"group {group_id!r} contains a non-finite prediction, so its sum "
                        f"cannot be checked ({', '.join(member.name for member in members)})"
                    ),
                    value=None,
                    min_value=0.0,
                    max_value=GROUP_TARGET,
                    group_id=group_id,
                )
            )
            continue
        total = float(sum(values))
        if abs(total - GROUP_TARGET) > SUM_TOLERANCE:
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
                    max_value=GROUP_TARGET,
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


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------


def project_constraints(
    entries: Sequence[ResponseSchemaEntry],
    predicted: Mapping[str, float],
    policy: ConstraintPolicy | None = None,
) -> ProjectionOutcome:
    """Apply the model's constraint policy and audit every change.

    The default policy (``report``/``report``) returns the values untouched, which is
    the R1.0 behaviour: constraints are reported, not applied.
    """

    chosen = policy or REPORT_ONLY
    delivered = {key: float(value) for key, value in predicted.items()}
    if not chosen.enforces:
        return ProjectionOutcome(values=delivered)

    by_id = {entry.response_id: entry for entry in entries}
    adjustments: list[Adjustment] = []
    applied: dict[str, str] = {}
    notes: list[str] = []

    if chosen.bounds == "clip":
        for response_id in list(delivered):
            entry = by_id.get(response_id)
            if entry is None:
                continue
            value = delivered[response_id]
            token = _clip_token(entry)
            if token is None:
                continue
            if not math.isfinite(value):
                # A non-finite prediction is an engine fault, not a constraint value;
                # it is reported through check_constraints instead of being clipped.
                notes.append(
                    f"{entry.name}: 예측값이 유한하지 않아 경계 클리핑을 건너뛰었다"
                )
                continue
            clipped = _clip_value(entry, value)
            if clipped != value:
                delivered[response_id] = clipped
                applied[response_id] = token
                notes.append(
                    f"{entry.name}: {value:.6g} → {clipped:.6g} ({token})"
                )

    for group_id, members in group_members(entries).items():
        _project_group(
            group_id,
            members,
            delivered,
            chosen,
            adjustments,
            applied,
            notes,
        )

    return ProjectionOutcome(
        values=delivered,
        adjustments=tuple(adjustments),
        applied=applied,
        notes=tuple(notes),
    )


def _project_group(
    group_id: str,
    members: Sequence[ResponseSchemaEntry],
    delivered: dict[str, float],
    policy: ConstraintPolicy,
    adjustments: list[Adjustment],
    applied: dict[str, str],
    notes: list[str],
) -> None:
    if policy.sum_100_correction == "report":
        return
    present = [member for member in members if member.response_id in delivered]
    if len(present) != len(members) or len(members) < 2:
        # A group needs at least two modelled members: projecting a single member onto
        # 100 would throw its prediction away (it would become a constant 100).
        for member in present:
            applied.setdefault(member.response_id, TOKEN_SUM_INCOMPLETE)
        notes.append(
            f"group {group_id!r}: 모델이 예측하는 그룹 구성원이 2개 미만이거나 일부만 "
            "요청되어 합 100 처리를 적용하지 않았다"
        )
        return
    raw = {member.response_id: float(delivered[member.response_id]) for member in present}
    if any(not math.isfinite(value) for value in raw.values()):
        for member in present:
            applied.setdefault(member.response_id, TOKEN_SUM_NONFINITE)
        notes.append(
            f"group {group_id!r}: 유한하지 않은 예측값이 있어 합 100 처리를 건너뛰었다"
        )
        return

    if policy.sum_100_correction == "proportional":
        total = float(sum(raw.values()))
        if total <= SUM_TOLERANCE:
            for member in present:
                applied.setdefault(member.response_id, TOKEN_SUM_ZERO_TOTAL)
            notes.append(
                f"group {group_id!r}: 합이 {total:.6g}이라 비례 보정을 적용할 수 없다"
            )
            return
        factor = GROUP_TARGET / total
        for member in present:
            value = raw[member.response_id]
            projected = value * factor
            if projected != value:
                applied[member.response_id] = TOKEN_SUM_PROPORTIONAL
                delivered[member.response_id] = projected
                adjustments.append(
                    Adjustment(
                        response_id=member.response_id,
                        group_id=group_id,
                        raw_value=value,
                        adjusted_value=projected,
                    )
                )
            else:
                applied.setdefault(member.response_id, TOKEN_SUM_PROPORTIONAL)
        return

    # -- bounded projection (clip each member, then land on the 100 plane) --
    lows = [
        member.min_value if member.min_value is not None else -math.inf for member in present
    ]
    highs = [
        member.max_value if member.max_value is not None else math.inf for member in present
    ]
    values = [raw[member.response_id] for member in present]
    projected = bounded_simplex_projection(values, lows, highs, target=GROUP_TARGET)
    if projected is None:
        for member in present:
            applied.setdefault(member.response_id, TOKEN_SUM_INFEASIBLE)
        notes.append(
            f"group {group_id!r}: 구성원 경계 안에서 합 100을 만족하는 해가 없어 "
            "경계 클리핑 결과를 그대로 둔다"
        )
        for value, low, high, member in zip(values, lows, highs, present):
            clipped = min(max(value, low), high)
            delivered[member.response_id] = clipped
        return
    for value, new_value, member in zip(values, projected, present):
        if new_value != value:
            applied[member.response_id] = TOKEN_SUM_BOUNDED
            delivered[member.response_id] = new_value
            adjustments.append(
                Adjustment(
                    response_id=member.response_id,
                    group_id=group_id,
                    raw_value=value,
                    adjusted_value=new_value,
                )
            )
        else:
            applied.setdefault(member.response_id, TOKEN_SUM_BOUNDED)


def bounded_simplex_projection(
    values: Sequence[float],
    lows: Sequence[float],
    highs: Sequence[float],
    *,
    target: float = GROUP_TARGET,
    tolerance: float = EXACT_SUM_TOLERANCE,
    max_iter: int = 100,
) -> list[float] | None:
    """Move ``values`` onto ``sum == target`` inside ``[low, high]``.

    Each member is first clipped into its own bounds; the remaining distance is then
    distributed proportionally to the room each member still has in the needed
    direction, so no member leaves its bounds. Returns ``None`` when the bounds make
    the target unreachable (``sum(low) > target`` or ``sum(high) < target``).
    """

    if not values:
        return []
    if len(values) != len(lows) or len(values) != len(highs):
        raise ValueError("values, lows and highs must have the same length")
    clipped = [min(max(value, low), high) for value, low, high in zip(values, lows, highs)]
    if not all(math.isfinite(value) for value in clipped):
        return None
    lower_total = sum(low for low in lows if math.isfinite(low))
    if len([low for low in lows if math.isfinite(low)]) == len(lows) and (
        lower_total > target + SUM_TOLERANCE
    ):
        return None
    finite_highs = [high for high in highs if math.isfinite(high)]
    if len(finite_highs) == len(highs) and (
        sum(finite_highs) < target - SUM_TOLERANCE
    ):
        return None

    for _ in range(max_iter):
        difference = target - sum(clipped)
        if abs(difference) <= tolerance:
            break
        if difference > 0:
            room = [
                (high - value) if math.isfinite(high) else math.inf
                for value, high in zip(clipped, highs)
            ]
        else:
            room = [
                (value - low) if math.isfinite(low) else math.inf
                for value, low in zip(clipped, lows)
            ]
        room_total = sum(room)
        if not math.isfinite(room_total):
            # Unbounded room on both sides: distribute over the free members equally.
            free = [index for index, room_i in enumerate(room) if math.isfinite(room_i)]
            if not free:
                free = list(range(len(clipped)))
                step_each = difference / len(free)
                for index in free:
                    clipped[index] += step_each
            else:
                step_each = difference / len(free)
                for index in free:
                    clipped[index] += step_each
        elif room_total <= 0:
            break
        else:
            step = min(abs(difference), room_total)
            sign = 1.0 if difference > 0 else -1.0
            for index, room_value in enumerate(room):
                if room_value <= 0 or not math.isfinite(room_value):
                    continue
                clipped[index] += sign * step * room_value / room_total

    # Exact float fix: put the (tiny) remainder on the members with room left.
    for _ in range(8):
        remainder = target - sum(clipped)
        if abs(remainder) <= 1e-14:
            break
        candidates = []
        for index, value in enumerate(clipped):
            if remainder > 0 and value < highs[index]:
                candidates.append(index)
            elif remainder < 0 and value > lows[index]:
                candidates.append(index)
        if not candidates:
            break
        share = remainder / len(candidates)
        for index in candidates:
            clipped[index] = min(max(clipped[index] + share, lows[index]), highs[index])
    return clipped


def _clip_token(entry: ResponseSchemaEntry) -> str | None:
    has_low = entry.min_value is not None
    has_high = entry.max_value is not None
    if not has_low and not has_high:
        return None
    if entry.constraint_type is ConstraintType.PERCENTAGE_0_100:
        return TOKEN_PERCENTAGE_CLIP
    if entry.constraint_type is ConstraintType.SUM_100_GROUP:
        return TOKEN_BOUNDS_CLIP
    if entry.constraint_type is ConstraintType.BOUNDED:
        return TOKEN_BOUNDS_CLIP
    if has_low and not has_high and float(entry.min_value or 0.0) >= 0.0:
        return TOKEN_NONNEGATIVE_CLIP
    if has_low and has_high:
        return TOKEN_BOUNDS_CLIP
    if has_low:
        return TOKEN_LOWER_CLIP
    return TOKEN_UPPER_CLIP


def _clip_value(entry: ResponseSchemaEntry, value: float) -> float:
    clipped = value
    if entry.min_value is not None and clipped < entry.min_value:
        clipped = entry.min_value
    if entry.max_value is not None and clipped > entry.max_value:
        clipped = entry.max_value
    return float(clipped)


# ---------------------------------------------------------------------------
# R1.0 helpers kept for compatibility (used by earlier tests and explanations)
# ---------------------------------------------------------------------------


def apply_sum_100_correction(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> tuple[dict[str, float], list[Adjustment]]:
    """Scale each complete sum-100 group to 100, preserving component ratios.

    Returns the delivered values and the audited adjustments. A group whose raw sum is
    not positive cannot be scaled without inventing values, so it is left untouched and
    the violation stays visible through :func:`check_constraints`.
    """

    outcome = project_constraints(
        entries,
        predicted,
        ConstraintPolicy(sum_100_correction="proportional", bounds="report"),
    )
    return outcome.values, list(outcome.adjustments)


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


def group_sum_deviation(
    entries: Sequence[ResponseSchemaEntry], predicted: Mapping[str, float]
) -> float:
    """Largest ``|sum - 100|`` over the complete sum-100 groups (0.0 if none)."""

    worst = 0.0
    for _group_id, members in group_members(entries).items():
        if any(member.response_id not in predicted for member in members):
            continue
        values = [float(predicted[member.response_id]) for member in members]
        worst = max(worst, abs(sum(values) - GROUP_TARGET))
    return worst


__all__ = [
    "SUM_TOLERANCE",
    "GROUP_TARGET",
    "Adjustment",
    "ConstraintPolicy",
    "ProjectionOutcome",
    "BOUND_POLICIES",
    "SUM_100_POLICIES",
    "check_constraints",
    "group_members",
    "policy_from_hyperparameters",
    "project_constraints",
    "bounded_simplex_projection",
    "apply_sum_100_correction",
    "explain_group_balance",
    "group_sum_deviation",
]
