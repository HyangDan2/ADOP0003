"""Combination design generation for WO-0001 D02.

* Cartesian product (full factorial) over each factor's discrete candidate values.
* Random and Latin-hypercube sampling that treats a continuous factor's *range*
  as continuous (stratified for LHS) instead of sampling only its endpoints.
* Candidate-space estimation, explicit truncation and human warnings so a user
  never accidentally requests a design that is too large for SQLite/UI.

Every generated row is keyed by ``factor_id`` and carries ``level_id`` strings for
categorical factors and floats for continuous ones, which is exactly what the
frozen ``Combination.factor_values`` contract expects.
"""

from __future__ import annotations

import math
import random
from datetime import datetime
from itertools import islice, product
from typing import Any, Iterable, Sequence

from backend.core.contracts.entities import Factor
from backend.core.contracts.enums import FactorType, GenerationStrategy

from .datatypes import DesignEstimate, DesignWarning

#: Above this many candidates the engine always warns loudly, even if the request
#: limit is high, because the UI design grid becomes unreadable.
LARGE_DESIGN_THRESHOLD = 10_000
#: Guard against pathological products (e.g. 40 factors with 10 levels each).
MAX_CANDIDATE_PRODUCT = 10_000_000
#: Maximum stepped values synthesised from a continuous range.
MAX_STEP_VALUES = 50
#: Decimal places kept for sampled continuous values (stable ids across runs).
SAMPLE_PRECISION = 6


def candidate_values(factor: Factor) -> list[float | str]:
    """Discrete grid values of a factor used by full-factorial generation."""
    if factor.factor_type is FactorType.CATEGORICAL:
        return [level.level_id for level in factor.levels]
    if factor.discrete_values:
        return [float(value) for value in factor.discrete_values]
    numeric = factor.range
    if numeric is None:  # pragma: no cover - guarded by the entity contract
        return []
    if numeric.step:
        count = int(math.floor((numeric.max - numeric.min) / numeric.step + 1e-9)) + 1
        if count <= MAX_STEP_VALUES:
            return [round(numeric.min + index * numeric.step, 10) for index in range(count)]
    return [numeric.min, numeric.max]


def candidate_count(factors: Sequence[Factor]) -> int:
    total = 1
    for factor in factors:
        total *= max(1, len(candidate_values(factor)))
        if total > MAX_CANDIDATE_PRODUCT:
            return total
    return total


def _plan_size(
    factors: Sequence[Factor], strategy: GenerationStrategy, limit: int
) -> int:
    total = candidate_count(factors)
    if strategy is GenerationStrategy.FULL_FACTORIAL:
        return min(total, limit)
    return min(total, limit)


def estimate_design(
    project_id: str,
    factors: Sequence[Factor],
    *,
    strategy: GenerationStrategy,
    max_combinations: int,
    response_count: int = 0,
    now: datetime,
) -> DesignEstimate:
    counts = {factor.factor_id: len(candidate_values(factor)) for factor in factors}
    total = candidate_count(factors)
    planned = _plan_size(factors, strategy, max_combinations)
    warnings: list[DesignWarning] = []

    if not factors:
        warnings.append(
            DesignWarning(code="no_factors", message="No factor is defined; a design cannot be generated.")
        )
    for factor in factors:
        if counts[factor.factor_id] == 0:
            warnings.append(
                DesignWarning(
                    code="factor_without_values",
                    message=f"Factor {factor.name!r} has no candidate value; it cannot take part in a design.",
                )
            )
    if response_count == 0:
        warnings.append(
            DesignWarning(
                code="no_responses",
                message="No response is defined; imported or measured values will be rejected.",
            )
        )
    if total > max_combinations:
        warnings.append(
            DesignWarning(
                code="design_truncated",
                message=(
                    f"Full candidate space is {total:,} combinations but max_combinations is "
                    f"{max_combinations:,}; only {max_combinations:,} will be generated. "
                    "Narrow a factor's levels, add exclusions, or raise the limit."
                ),
            )
        )
    if planned >= LARGE_DESIGN_THRESHOLD:
        warnings.append(
            DesignWarning(
                code="design_large",
                message=(
                    f"{planned:,} combinations will be stored. Prefer a random or Latin-hypercube "
                    "design if a full factorial is not required."
                ),
            )
        )
    if strategy is GenerationStrategy.CUSTOM:
        warnings.append(
            DesignWarning(
                code="custom_via_import",
                message="Custom designs are registered by importing a dataset, not by generation.",
            )
        )
    return DesignEstimate(
        project_id=project_id,
        strategy=strategy,
        factor_count=len(factors),
        values_per_factor=counts,
        candidate_count=total,
        max_combinations=max_combinations,
        will_truncate=total > max_combinations,
        planned_combinations=planned,
        estimated_measurements=planned * max(response_count, 0),
        estimated_export_rows=planned,
        warnings=warnings,
        generated_at=now,
    )


def _sample_value(factor: Factor, rng: random.Random) -> float | str:
    if factor.factor_type is FactorType.CATEGORICAL:
        return rng.choice([level.level_id for level in factor.levels])
    if factor.discrete_values:
        return float(rng.choice([float(value) for value in factor.discrete_values]))
    numeric = factor.range
    assert numeric is not None
    return round(rng.uniform(numeric.min, numeric.max), SAMPLE_PRECISION)


def _is_discrete_space(factors: Sequence[Factor]) -> bool:
    """True when every factor's candidate list is a finite, explicit set."""
    for factor in factors:
        if factor.factor_type is FactorType.CATEGORICAL or factor.discrete_values:
            continue
        numeric = factor.range
        if numeric is not None and numeric.step:
            count = int(math.floor((numeric.max - numeric.min) / numeric.step + 1e-9)) + 1
            if count <= MAX_STEP_VALUES:
                continue
        return False
    return True


def _random_design(
    factors: Sequence[Factor], max_combinations: int, rng: random.Random
) -> list[dict[str, float | str]]:
    total = candidate_count(factors)
    if total <= max_combinations and _is_discrete_space(factors):
        values_per_factor = [candidate_values(factor) for factor in factors]
        rows = [
            dict(zip((factor.factor_id for factor in factors), combination))
            for combination in product(*values_per_factor)
        ]
        rng.shuffle(rows)
        return rows
    rows: list[dict[str, float | str]] = []
    seen: set[tuple[Any, ...]] = set()
    attempts = 0
    limit = max_combinations * 50
    ids = [factor.factor_id for factor in factors]
    while len(rows) < max_combinations and attempts < limit:
        attempts += 1
        combination = tuple(_sample_value(factor, rng) for factor in factors)
        if combination in seen:
            continue
        seen.add(combination)
        rows.append(dict(zip(ids, combination)))
    return rows


def _latin_hypercube_attempt(
    factors: Sequence[Factor], count: int, rng: random.Random
) -> list[dict[str, float | str]]:
    ids = [factor.factor_id for factor in factors]
    columns: list[list[float | str]] = []
    for factor in factors:
        if factor.factor_type is FactorType.CATEGORICAL or factor.discrete_values:
            pool = candidate_values(factor)
            if not pool:  # pragma: no cover - guarded by the caller
                pool = [0.0]
            # Even spread over the levels keeps the design balanced.
            column = [pool[index % len(pool)] for index in range(count)]
            rng.shuffle(column)
            columns.append(column)
            continue
        numeric = factor.range
        assert numeric is not None
        points = [
            round(numeric.min + ((index + rng.random()) / count) * (numeric.max - numeric.min), SAMPLE_PRECISION)
            for index in range(count)
        ]
        rng.shuffle(points)
        columns.append(points)
    rows: list[dict[str, float | str]] = []
    seen: set[tuple[Any, ...]] = set()
    for values in zip(*columns):
        if values in seen:
            continue
        seen.add(values)
        rows.append(dict(zip(ids, values)))
    return rows


def _latin_hypercube_design(
    factors: Sequence[Factor], max_combinations: int, rng: random.Random
) -> list[dict[str, float | str]]:
    """Stratified design; retries a few times so categorical collisions do not
    shrink the result below the requested size."""
    wanted = min(max_combinations, candidate_count(factors))
    best: list[dict[str, float | str]] = []
    for _ in range(12):
        rows = _latin_hypercube_attempt(factors, max_combinations, rng)
        if len(rows) > len(best):
            best = rows
        if len(best) >= wanted:
            break
    return best


def build_design(
    factors: Sequence[Factor],
    *,
    strategy: GenerationStrategy,
    max_combinations: int,
    random_seed: int,
) -> tuple[list[dict[str, float | str]], int, bool]:
    """Return ``(rows, candidate_count, truncated)``.

    ``candidate_count`` is the size of the full candidate space before any limit.
    """
    total = candidate_count(factors)
    rng = random.Random(random_seed)
    if strategy is GenerationStrategy.FULL_FACTORIAL:
        values_per_factor = [candidate_values(factor) for factor in factors]
        ids = [factor.factor_id for factor in factors]
        rows = [
            dict(zip(ids, combination))
            for combination in islice(product(*values_per_factor), max_combinations)
        ]
        return rows, total, total > max_combinations
    if strategy is GenerationStrategy.RANDOM:
        return _random_design(factors, max_combinations, rng), total, False
    if strategy is GenerationStrategy.LATIN_HYPERCUBE:
        return _latin_hypercube_design(factors, max_combinations, rng), total, False
    raise ValueError("custom designs are registered through dataset import")


# ---------------------------------------------------------------------------
# exclusion rule evaluation (D02 조건 제외)
# ---------------------------------------------------------------------------
def _condition_matches(
    factor: Factor,
    value: float | str,
    operator: str,
    expected: float | str | Iterable[float | str],
) -> bool:
    if factor.factor_type is FactorType.CATEGORICAL:
        accepted = {str(expected)} if isinstance(expected, (str, int, float)) else {str(item) for item in expected}
        resolved: set[str] = set()
        for candidate in accepted:
            resolved.add(candidate)
            for level in factor.levels:
                if candidate in (level.level_id, level.label):
                    resolved.add(level.level_id)
                    resolved.add(level.label)
        actual = str(value)
        if operator == "eq":
            return actual in resolved
        if operator == "ne":
            return actual not in resolved
        if operator == "in":
            return actual in resolved
        if operator == "not_in":
            return actual not in resolved
        raise ValueError(f"operator {operator!r} is not valid for a categorical factor")

    try:
        actual_number = float(value)
        if isinstance(expected, (list, tuple, set)):
            expected_numbers = [float(item) for item in expected]
        else:
            expected_numbers = [float(expected)]
    except (TypeError, ValueError) as exc:  # pragma: no cover - callers validate
        raise ValueError(f"continuous factor {factor.name!r} needs numeric rule values") from exc
    if operator == "eq":
        return actual_number == expected_numbers[0]
    if operator == "ne":
        return actual_number != expected_numbers[0]
    if operator == "lt":
        return actual_number < expected_numbers[0]
    if operator == "le":
        return actual_number <= expected_numbers[0]
    if operator == "gt":
        return actual_number > expected_numbers[0]
    if operator == "ge":
        return actual_number >= expected_numbers[0]
    if operator == "in":
        return actual_number in expected_numbers
    if operator == "not_in":
        return actual_number not in expected_numbers
    raise ValueError(f"unknown operator {operator!r}")


__all__ = [
    "candidate_values",
    "candidate_count",
    "estimate_design",
    "build_design",
    "_condition_matches",
    "LARGE_DESIGN_THRESHOLD",
    "MAX_CANDIDATE_PRODUCT",
    "MAX_STEP_VALUES",
    "SAMPLE_PRECISION",
]
