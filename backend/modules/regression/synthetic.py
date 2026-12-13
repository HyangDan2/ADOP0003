"""Synthetic datasets for WO-0002 numerical verification (§5 of the work order).

Everything is generated locally and deterministically: no network, no external model.
A caller supplies the factor design and a *truth function* per response, so tests can
compare the fitted coefficients against a known mathematical answer and against an
independent reference calculation (NumPy least squares on the raw design).

The builder emits frozen contract entities only, so a synthetic dataset is
indistinguishable from a real one to the engine.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import product
from typing import Any

import numpy as np

from backend.core.contracts.entities import (
    Combination,
    Factor,
    FactorLevel,
    Measurement,
    NumericRange,
    Response,
)
from backend.core.contracts.enums import ConstraintType, DataValueType, FactorType
from backend.core.contracts.ids import combination_id as derive_combination_id
from backend.core.contracts.errors import ValidationError

from .dataset import DatasetBundle

Truth = Callable[[Mapping[str, Any]], float]


def stable_id(prefix: str, *parts: object) -> str:
    """Deterministic identifier so a synthetic dataset is reproducible across runs."""

    digest = hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{digest}"


@dataclass(frozen=True)
class ContinuousFactor:
    name: str
    low: float
    high: float
    steps: int = 3
    display_name: str = ""
    unit: str | None = None


@dataclass(frozen=True)
class CategoricalFactor:
    name: str
    levels: tuple[str, ...]
    display_name: str = ""


@dataclass(frozen=True)
class SyntheticResponse:
    name: str
    truth: Truth
    display_name: str = ""
    unit: str | None = None
    constraint_type: ConstraintType = ConstraintType.CONTINUOUS
    min_value: float | None = None
    max_value: float | None = None
    group_id: str | None = None
    noise: float = 0.0
    repeats: int = 1


@dataclass(frozen=True)
class SyntheticDataset:
    bundle: DatasetBundle
    factor_ids: dict[str, str]
    level_ids: dict[str, dict[str, str]]
    response_ids: dict[str, str]
    formulations: tuple[dict[str, Any], ...]
    truth: dict[str, tuple[float, ...]] = field(default_factory=dict)

    def values_by_name(self, row_index: int) -> dict[str, Any]:
        return self.formulations[row_index]


def build_dataset(
    *,
    factors: Sequence[ContinuousFactor | CategoricalFactor],
    responses: Sequence[SyntheticResponse],
    project_id: str = "prj_00000000000000000001",
    n_formulations: int | None = None,
    formulations: Sequence[Mapping[str, Any]] | None = None,
    seed: int = 42,
    excluded_indices: Sequence[int] = (),
    omit_targets: Mapping[int, Sequence[str]] | None = None,
    start: datetime | None = None,
) -> SyntheticDataset:
    if not factors or not responses:
        raise ValidationError("a synthetic dataset needs factors and responses")
    rng = np.random.default_rng(seed)
    now = start or datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
    namespace = f"{project_id}:{seed}"

    factor_entities: list[Factor] = []
    factor_ids: dict[str, str] = {}
    level_ids: dict[str, dict[str, str]] = {}
    for order, factor in enumerate(factors):
        factor_id = stable_id("fct", namespace, factor.name)
        factor_ids[factor.name] = factor_id
        if isinstance(factor, CategoricalFactor):
            levels = [
                FactorLevel(
                    level_id=stable_id("lvl", namespace, factor.name, label),
                    factor_id=factor_id,
                    label=label,
                    description="",
                    order=index,
                )
                for index, label in enumerate(factor.levels)
            ]
            level_ids[factor.name] = {level.label: level.level_id for level in levels}
            factor_entities.append(
                Factor(
                    factor_id=factor_id,
                    project_id=project_id,
                    name=factor.name,
                    display_name=factor.display_name or factor.name,
                    factor_type=FactorType.CATEGORICAL,
                    unit=None,
                    description="",
                    levels=levels,
                    range=None,
                    discrete_values=[],
                    order=order,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            factor_entities.append(
                Factor(
                    factor_id=factor_id,
                    project_id=project_id,
                    name=factor.name,
                    display_name=factor.display_name or factor.name,
                    factor_type=FactorType.CONTINUOUS,
                    unit=factor.unit,
                    description="",
                    levels=[],
                    range=NumericRange(min=factor.low, max=factor.high),
                    discrete_values=[],
                    order=order,
                    created_at=now,
                    updated_at=now,
                )
            )

    response_entities: list[Response] = []
    response_ids: dict[str, str] = {}
    for order, response in enumerate(responses):
        response_id = stable_id("rsp", namespace, response.name)
        response_ids[response.name] = response_id
        bounds = _bounds(response)
        response_entities.append(
            Response(
                response_id=response_id,
                project_id=project_id,
                name=response.name,
                display_name=response.display_name or response.name,
                unit=response.unit,
                constraint_type=response.constraint_type,
                min_value=bounds[0],
                max_value=bounds[1],
                group_id=response.group_id,
                target_value=None,
                description="",
                order=order,
                created_at=now,
                updated_at=now,
            )
        )

    design = list(formulations) if formulations is not None else _design_grid(factors, rng, n_formulations)
    if not design:
        raise ValidationError("the synthetic design is empty")

    omits = {int(key): set(value) for key, value in (omit_targets or {}).items()}
    excluded = {int(index) for index in excluded_indices}
    combos: list[Combination] = []
    measurements: list[Measurement] = []
    truth: dict[str, list[float]] = {response.name: [] for response in responses}

    for row_index, values in enumerate(design):
        encoded: dict[str, Any] = {}
        factor_values: dict[str, Any] = {}
        for factor in factors:
            value = values[factor.name]
            if isinstance(factor, CategoricalFactor):
                if value not in level_ids[factor.name]:
                    raise ValidationError(
                        f"formulation {row_index}: {factor.name}={value!r} is not a level"
                    )
                encoded[factor.name] = value
                factor_values[factor_ids[factor.name]] = level_ids[factor.name][value]
            else:
                number = float(value)
                encoded[factor.name] = number
                factor_values[factor_ids[factor.name]] = number
        combo_id = derive_combination_id(project_id, factor_values)
        is_excluded = row_index in excluded
        combos.append(
            Combination(
                combination_id=combo_id,
                project_id=project_id,
                factor_values=factor_values,
                exclusion_status="excluded" if is_excluded else "included",
                exclusion_reason="합성 제외 배합" if is_excluded else None,
                created_at=now,
                updated_at=now,
            )
        )
        if is_excluded:
            continue
        for response in responses:
            truth[response.name].append(float(response.truth(encoded)))
            if response.name in omits.get(row_index, set()):
                continue
            measured = _measure(
                response,
                encoded,
                rng,
                base_index=row_index,
                combo_id=combo_id,
                response_id=response_ids[response.name],
                project_id=project_id,
                start=now,
                namespace=namespace,
            )
            measurements.append(measured)

    bundle = DatasetBundle(
        project_id=project_id,
        factors=tuple(factor_entities),
        responses=tuple(response_entities),
        combinations=tuple(combos),
        measurements=tuple(measurements),
    )
    return SyntheticDataset(
        bundle=bundle,
        factor_ids=factor_ids,
        level_ids=level_ids,
        response_ids=response_ids,
        formulations=tuple(dict(values) for values in design),
        truth={key: tuple(values) for key, values in truth.items()},
    )


def _bounds(response: SyntheticResponse) -> tuple[float | None, float | None]:
    if response.constraint_type is ConstraintType.PERCENTAGE_0_100:
        return 0.0, 100.0
    if response.constraint_type is ConstraintType.SUM_100_GROUP:
        return (
            response.min_value if response.min_value is not None else 0.0,
            response.max_value if response.max_value is not None else 100.0,
        )
    return response.min_value, response.max_value


def _design_grid(
    factors: Sequence[ContinuousFactor | CategoricalFactor],
    rng: np.random.Generator,
    n_formulations: int | None,
) -> list[dict[str, Any]]:
    axes: list[list[Any]] = []
    for factor in factors:
        if isinstance(factor, CategoricalFactor):
            axes.append(list(factor.levels))
        else:
            steps = max(2, factor.steps)
            axes.append(
                [round(float(value), 6) for value in np.linspace(factor.low, factor.high, steps)]
            )
    grid = [
        {factor.name: value for factor, value in zip(factors, combination)}
        for combination in product(*axes)
    ]
    if n_formulations is not None and n_formulations < len(grid):
        indices = rng.choice(len(grid), size=n_formulations, replace=False)
        grid = [grid[int(index)] for index in sorted(indices)]
    return grid


def _measure(
    response: SyntheticResponse,
    encoded: Mapping[str, Any],
    rng: np.random.Generator,
    *,
    base_index: int,
    combo_id: str,
    response_id: str,
    project_id: str,
    start: datetime,
    namespace: str,
) -> Measurement:
    center = float(response.truth(encoded))
    stamp = start + timedelta(hours=base_index)
    if response.repeats > 1:
        draws = [
            center + (rng.normal(0.0, response.noise) if response.noise else 0.0)
            for _ in range(response.repeats)
        ]
        return Measurement(
            measurement_id=stable_id("msr", namespace, base_index, response_id),
            project_id=project_id,
            combination_id=combo_id,
            response_id=response_id,
            value_type=DataValueType.ACTUAL,
            value=float(sum(draws) / len(draws)),
            repeats=[float(value) for value in draws],
            timestamp=stamp,
            source_note="synthetic",
            created_at=stamp,
        )
    value = center + (float(rng.normal(0.0, response.noise)) if response.noise else 0.0)
    return Measurement(
        measurement_id=stable_id("msr", namespace, base_index, response_id),
        project_id=project_id,
        combination_id=combo_id,
        response_id=response_id,
        value_type=DataValueType.ACTUAL,
        value=float(value),
        repeats=[],
        timestamp=stamp,
        source_note="synthetic",
        created_at=stamp,
    )


__all__ = [
    "ContinuousFactor",
    "CategoricalFactor",
    "SyntheticResponse",
    "SyntheticDataset",
    "build_dataset",
]
