"""WO-R11-0001 — Adaptive Learning 2.0: streaming update strategies, drift detection
and the controlled stationary/drifting comparison.

R1.0 kept ``full_retrain`` as the only production strategy and excluded ``rls``,
``incremental`` (SGD) and ``windowed`` (``ADR-0003-01``). ``ADOP0003-CO-0003``
WO-R11-0001 reopens that decision: the recursive/streaming strategies are implemented,
compared against full retraining on controlled stationary and drifting datasets, and
*only the ones that survive that comparison* may produce a promotable candidate.
``full_retrain`` therefore stays the reference and the fallback.

What this module contains
-------------------------
* ``DesignBasis`` — the exact design matrix a fitted model implies: column names, raw
  values, the standardised design and the targets, rebuilt from the project's factors,
  combinations and ACTUAL measurements in observation order. The rebuild is verified
  against the production engine's own fit in ``tests/modules/adaptive``.
* Four learners: least squares (reference), recursive least squares with an optional
  forgetting factor, exponentially weighted / incremental SGD, and sliding-window
  least squares.
* ``detect_drift`` — residual-shift and distribution-shift statistics over the same
  ordered design.
* ``run_controlled_comparison`` — the stationary / sudden-drift / gradual-drift
  comparison the Gate A acceptance criteria (contract diff §6.6, §6.7, §6.8) are
  stated against.
* ``materialise_strategy_model`` — turns a strategy's coefficients into a new CANDIDATE
  model version through the contract's artifact round trip, so the update workflow, the
  promotion gate and the prediction path treat it like any other candidate.

Why replay instead of a persisted optimiser state
-------------------------------------------------
Every strategy is a deterministic function of the *ordered* dataset it is given: the
R1.1 run replays the current ACTUAL measurements in observation order, from zero, on
one basis. That is what makes a corrected or deleted measurement take effect
immediately (there is no stale state to reconcile) and what makes a restart consistent
by construction — replaying the same stream reproduces the same coefficients. The
price is one pass over the data, the same order of cost as the full retrain it is
compared with.

No model family is added: RLS, SGD and windowed least squares are estimators of the
same linear model, so a strategy candidate keeps the algorithm label of the reference
fit and records its estimator identity in ``update_strategy`` and
``training_diagnostics``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import numpy as np

from backend.core.contracts.dto import ModelArtifact, ModelDeserializeRequest
from backend.core.contracts.entities import (
    CoefficientTerm,
    Combination,
    EvaluationMetrics,
    Factor,
    FeatureStat,
    Measurement,
    ModelCoefficients,
    ModelVersion,
    ResponseMetrics,
)
from backend.core.contracts.enums import FactorType, PreprocessingEncoder, UpdateStrategy
from backend.core.contracts.errors import ValidationError
from backend.core.contracts.protocols import RegressionEngineProtocol

#: Strategies that learn by replaying a stream instead of one least-squares solve.
STREAMING_STRATEGIES: frozenset[UpdateStrategy] = frozenset(
    {
        UpdateStrategy.RLS,
        UpdateStrategy.FORGETTING_SGD,
        UpdateStrategy.INCREMENTAL,
        UpdateStrategy.WINDOWED,
    }
)

#: Strategies the engine executes as a plain full retrain. ``challenger`` is the same
#: computation; it additionally records a challenger-vs-champion evaluation.
RETRAIN_STRATEGIES: frozenset[UpdateStrategy] = frozenset(
    {UpdateStrategy.FULL_RETRAIN, UpdateStrategy.CHALLENGER}
)

#: Default parameters of a strategy run when the request leaves them out.
DEFAULT_FORGETTING_FACTOR = 1.0
DEFAULT_WINDOW_SIZE = 24
DEFAULT_LEARNING_RATE = 0.10
DEFAULT_SGD_EPOCHS = 400
#: Prior covariance of the recursive estimator. Large enough that the prior has no
#: measurable effect on the solution (checked against least squares in the tests),
#: small enough to stay inside float64 while the first rows are processed.
DEFAULT_PRIOR_COVARIANCE = 1.0e12
#: A design whose condition number exceeds this is treated as unusable.
MAX_CONDITION_NUMBER = 1.0e8
#: Drift statistic above which a stream is reported as drifting.
DEFAULT_DRIFT_THRESHOLD = 1.0
#: Bound on any coefficient a strategy may emit before it is called diverged.
DIVERGENCE_BOUND = 1.0e12


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


class StrategyError(ValueError):
    """A strategy cannot be executed with the parameters or data it was given."""


def finite_number(value: Any) -> float | None:
    """``value`` as a JSON-safe float, or ``None`` when it is not finite.

    The engine state and the job log are JSON documents; ``inf``/``nan`` are not valid
    JSON and would make the persisted evidence unreadable to a strict parser, so a
    non-finite diagnostic is reported as ``None`` next to its own finite flag.
    """

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


_finite_number = finite_number


# ---------------------------------------------------------------------------
# parameters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrategyParameters:
    """Resolved parameters of one strategy run (also recorded on the update job)."""

    strategy: UpdateStrategy
    forgetting_factor: float | None = None
    window_size: int | None = None
    learning_rate: float | None = None
    epochs: int = DEFAULT_SGD_EPOCHS
    prior_covariance: float = DEFAULT_PRIOR_COVARIANCE

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy.value,
            "forgetting_factor": self.forgetting_factor,
            "window_size": self.window_size,
            "learning_rate": self.learning_rate,
            "epochs": self.epochs,
        }

    @property
    def digest(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def resolve_strategy_parameters(
    strategy: UpdateStrategy,
    *,
    forgetting_factor: float | None = None,
    window_size: int | None = None,
    learning_rate: float | None = None,
    epochs: int = DEFAULT_SGD_EPOCHS,
    prior_covariance: float = DEFAULT_PRIOR_COVARIANCE,
) -> StrategyParameters:
    """Validate that the request's parameters belong to the requested strategy.

    A parameter another strategy owns is rejected instead of ignored: silently
    accepting ``forgetting_factor`` for a full retrain would let a caller believe the
    update forgot old data when it did not (no silent substitution, Gate A §6.10).
    Out-of-contract ranges are already rejected by ``UpdateRequest`` (422); the checks
    here cover applicability and the values the engine fills in itself.
    """

    if not isinstance(strategy, UpdateStrategy):
        strategy = UpdateStrategy(strategy)
    if strategy in RETRAIN_STRATEGIES:
        rejected = [
            name
            for name, value in (
                ("forgetting_factor", forgetting_factor),
                ("window_size", window_size),
                ("learning_rate", learning_rate),
            )
            if value is not None
        ]
        if rejected:
            raise ValidationError(
                f"update strategy {strategy.value!r} does not accept {sorted(rejected)}; "
                "forgetting_factor belongs to rls/forgetting_sgd, window_size to "
                "windowed and learning_rate to forgetting_sgd/incremental"
            )
        return StrategyParameters(strategy=strategy)

    if strategy is UpdateStrategy.RLS:
        rejected = [
            name
            for name, value in (
                ("window_size", window_size),
                ("learning_rate", learning_rate),
            )
            if value is not None
        ]
        if rejected:
            raise ValidationError(
                f"update strategy 'rls' accepts only forgetting_factor; got {sorted(rejected)}"
            )
        factor = DEFAULT_FORGETTING_FACTOR if forgetting_factor is None else float(forgetting_factor)
        if not 0.0 < factor <= 1.0:
            raise ValidationError("forgetting_factor must be within (0, 1]")
        return StrategyParameters(
            strategy=strategy,
            forgetting_factor=factor,
            prior_covariance=float(prior_covariance),
        )

    if strategy in {UpdateStrategy.FORGETTING_SGD, UpdateStrategy.INCREMENTAL}:
        if window_size is not None:
            raise ValidationError(
                f"update strategy {strategy.value!r} accepts learning_rate and "
                "forgetting_factor, not window_size; use 'windowed' for a sliding window"
            )
        factor = DEFAULT_FORGETTING_FACTOR if forgetting_factor is None else float(forgetting_factor)
        rate = DEFAULT_LEARNING_RATE if learning_rate is None else float(learning_rate)
        if not 0.0 < factor <= 1.0:
            raise ValidationError("forgetting_factor must be within (0, 1]")
        if not rate > 0.0:
            raise ValidationError("learning_rate must be strictly positive")
        if int(epochs) < 1:
            raise ValidationError("epochs must be >= 1")
        return StrategyParameters(
            strategy=strategy,
            forgetting_factor=factor,
            learning_rate=rate,
            epochs=int(epochs),
        )

    if strategy is UpdateStrategy.WINDOWED:
        if forgetting_factor is not None or learning_rate is not None:
            raise ValidationError(
                "update strategy 'windowed' accepts only window_size; a sliding window "
                "neither forgets exponentially nor takes a step size"
            )
        size = DEFAULT_WINDOW_SIZE if window_size is None else int(window_size)
        if size < 1:
            raise ValidationError("window_size must be >= 1")
        return StrategyParameters(strategy=strategy, window_size=size)

    raise ValidationError(
        f"update strategy {strategy.value!r} is not executable in this build; supported: "
        f"{sorted(item.value for item in RETRAIN_STRATEGIES | STREAMING_STRATEGIES)}"
    )


# ---------------------------------------------------------------------------
# design basis
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StreamRow:
    """One complete ACTUAL row of the replay stream."""

    combination_id: str
    observed_at: str
    values: dict[str, float]


@dataclass(frozen=True)
class DesignBasis:
    """One fitted model's design matrix, rebuilt from the dataset in stream order."""

    columns: tuple[str, ...]
    raw: np.ndarray
    design: np.ndarray
    targets: dict[str, np.ndarray]
    combination_ids: tuple[str, ...]
    response_ids: tuple[str, ...]
    observed_at: tuple[str, ...]
    means: np.ndarray
    standard_deviations: np.ndarray
    standardized: bool = True

    @property
    def n_rows(self) -> int:
        return int(self.design.shape[0])

    @property
    def n_features(self) -> int:
        return len(self.columns)

    @property
    def n_parameters(self) -> int:
        return int(self.design.shape[1])

    def summary(self) -> dict[str, Any]:
        return {
            "rows": self.n_rows,
            "features": self.n_features,
            "columns": list(self.columns),
            "responses": list(self.response_ids),
            "standardised": self.standardized,
        }


def _measurement_order(measurement: Measurement) -> tuple[str, str, str]:
    return (
        _iso(measurement.timestamp),
        measurement.created_at.isoformat(),
        measurement.measurement_id,
    )


def build_stream(
    measurements: Sequence[Measurement], response_ids: Sequence[str]
) -> list[StreamRow]:
    """Group ACTUAL measurements into complete rows, in observation order.

    A row is ordered by the last measurement that completes it, which is when the row
    becomes usable for training. Grouping also means a corrected value (an updated
    measurement) and a deleted one are picked up by the next replay without any
    reconciliation step.
    """

    grouped: dict[str, dict[str, float]] = {}
    completed: dict[str, tuple[str, str]] = {}
    for measurement in sorted(measurements, key=_measurement_order):
        if measurement.response_id not in response_ids:
            continue
        value = measurement.effective_value
        if value is None:
            continue
        grouped.setdefault(measurement.combination_id, {})[measurement.response_id] = float(value)
        completed[measurement.combination_id] = (
            _iso(measurement.timestamp),
            measurement.measurement_id,
        )
    rows: list[StreamRow] = []
    for combination_id, values in grouped.items():
        if not all(response_id in values for response_id in response_ids):
            continue
        stamp, _measurement_id = completed[combination_id]
        rows.append(
            StreamRow(combination_id=combination_id, observed_at=stamp, values=dict(values))
        )
    rows.sort(key=lambda row: (row.observed_at, row.combination_id))
    return rows


def _level_lookups(
    factors: Sequence[Factor],
) -> tuple[dict[tuple[str, str], str], dict[tuple[str, str], int]]:
    labels: dict[tuple[str, str], str] = {}
    indexes: dict[tuple[str, str], int] = {}
    for factor in factors:
        ordered = sorted(factor.levels, key=lambda item: (item.order, item.label))
        for index, level in enumerate(ordered):
            labels[(factor.name, level.level_id)] = level.label
            indexes[(factor.name, level.level_id)] = index
    return labels, indexes


def _column_value(
    column: str,
    *,
    factors: Mapping[str, Factor],
    labels: Mapping[tuple[str, str], str],
    indexes: Mapping[tuple[str, str], int],
    factor_values: Mapping[str, Any],
    encoder: PreprocessingEncoder,
) -> float:
    """Resolve one design column for one combination (mirrors the frozen layout)."""

    def base(name: str) -> float:
        factor = factors.get(name)
        if factor is None:
            raise ValidationError(f"design column {name!r} names an unknown factor")
        raw = factor_values.get(factor.factor_id)
        if factor.factor_type is FactorType.CATEGORICAL:
            if encoder is not PreprocessingEncoder.ORDINAL:
                raise ValidationError(
                    f"design column {name!r} is categorical without a level suffix; only "
                    "the ordinal encoder produces one column per categorical factor"
                )
            index = indexes.get((name, str(raw)))
            if index is None:
                raise ValidationError(f"combination has no known level for factor {name!r}")
            return float(index)
        try:
            return float(raw or 0.0)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                f"combination has no numeric value for factor {name!r}"
            ) from exc

    if "=" in column:
        name, label = column.split("=", 1)
        factor = factors.get(name)
        if factor is None:
            raise ValidationError(f"design column {column!r} names an unknown factor")
        known = labels.get((name, str(factor_values.get(factor.factor_id))))
        if known is None:
            raise ValidationError(f"combination has no known level for factor {name!r}")
        return 1.0 if known == label else 0.0
    if "*" in column:
        left, right = column.split("*", 1)
        return float(
            _column_value(
                left,
                factors=factors,
                labels=labels,
                indexes=indexes,
                factor_values=factor_values,
                encoder=encoder,
            )
            * _column_value(
                right,
                factors=factors,
                labels=labels,
                indexes=indexes,
                factor_values=factor_values,
                encoder=encoder,
            )
        )
    if "^" in column:
        name, power = column.split("^", 1)
        return float(base(name) ** int(power))
    return base(column)


def build_design_basis(
    *,
    model: ModelVersion,
    factors: Sequence[Factor],
    combinations: Sequence[Combination],
    measurements: Sequence[Measurement],
    response_ids: Sequence[str] | None = None,
) -> DesignBasis:
    """Rebuild the design matrix a fitted model implies, in observation order.

    The columns and the standardisation statistics come from the model record itself
    (``feature_stats``), so the basis *is* the model's basis rather than a second,
    independent feature pipeline: a coefficient estimated on it can be handed back to
    the model without rescaling. A column the record does not list (a dropped
    zero-variance column, for example) is simply not part of the basis.
    """

    responses = tuple(response_ids or [entry.response_id for entry in model.response_schema])
    if not responses:
        raise ValidationError("a strategy run needs at least one response")
    stats: tuple[FeatureStat, ...] = tuple(model.feature_stats)
    if not stats:
        raise ValidationError(
            "model carries no feature statistics; a strategy cannot rebuild its basis"
        )
    columns = tuple(stat.column for stat in stats)
    by_name = {factor.name: factor for factor in factors}
    labels, indexes = _level_lookups(factors)
    encoder = model.preprocessing_config.encoder
    standardize = bool(model.preprocessing_config.standardize)
    combination_by_id = {
        combination.combination_id: combination for combination in combinations
    }
    stream = build_stream(measurements, responses)
    if not stream:
        raise ValidationError(
            "no combination has a complete ACTUAL value for every response; "
            "a strategy has nothing to replay"
        )
    raw = np.zeros((len(stream), len(columns)), dtype=float)
    targets = {response_id: np.zeros(len(stream), dtype=float) for response_id in responses}
    combination_ids: list[str] = []
    observed_at: list[str] = []
    usable: list[int] = []
    for position, row in enumerate(stream):
        combination = combination_by_id.get(row.combination_id)
        if combination is None:
            continue
        for column_position, column in enumerate(columns):
            raw[position, column_position] = _column_value(
                column,
                factors=by_name,
                labels=labels,
                indexes=indexes,
                factor_values=combination.factor_values,
                encoder=encoder,
            )
        for response_id in responses:
            targets[response_id][position] = row.values[response_id]
        combination_ids.append(row.combination_id)
        observed_at.append(row.observed_at)
        usable.append(position)
    if not usable:
        raise ValidationError(
            "no combination of the replay stream belongs to this project"
        )
    raw = raw[usable]
    for response_id in responses:
        targets[response_id] = targets[response_id][usable]
    means = np.asarray([float(stat.mean) for stat in stats], dtype=float)
    standard_deviations = np.asarray([float(stat.std) for stat in stats], dtype=float)
    standard_deviations[standard_deviations < 1e-12] = 1.0
    scaled = (raw - means) / standard_deviations if standardize else raw
    design = np.column_stack([np.ones(len(scaled)), scaled])
    return DesignBasis(
        columns=columns,
        raw=raw,
        design=design,
        targets=targets,
        combination_ids=tuple(combination_ids),
        response_ids=responses,
        observed_at=tuple(observed_at),
        means=means,
        standard_deviations=standard_deviations,
        standardized=standardize,
    )


# ---------------------------------------------------------------------------
# learners
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FitInfo:
    """Diagnostics of one learner run."""

    diverged: bool = False
    message: str = ""
    condition_number: float = 0.0
    epochs_run: int = 0
    iterations: int = 0
    recursion_delta: float | None = None
    rank_deficient: bool = False
    numerical_rank: int = 0


def singular_values(design: np.ndarray) -> np.ndarray:
    try:
        values = np.linalg.svd(np.asarray(design, dtype=float), compute_uv=False)
    except np.linalg.LinAlgError:  # pragma: no cover - SVD rarely fails
        return np.asarray([], dtype=float)
    return np.asarray(values, dtype=float)


def numerical_rank(design: np.ndarray) -> int:
    """Rank of the design at the usual ``max(n, p) * eps * σ_max`` tolerance."""

    values = singular_values(design)
    if values.size == 0:
        return 0
    largest = float(values[0])
    if largest <= 0.0:
        return 0
    tolerance = max(design.shape) * np.finfo(float).eps * largest
    return int(np.count_nonzero(values > tolerance))


def condition_number(design: np.ndarray) -> float:
    """2-norm condition number over the design's own (numerical) rank.

    A design with fewer independent columns than parameters — the frozen fixture keeps
    every dummy level, and a constant categorical factor occurs in real datasets — is
    still solvable (least squares returns the minimum-norm solution, exactly as the R1.0
    full retrain does). Reporting ``σ_max / σ_min`` on the whole matrix would call that
    ``inf`` and block every strategy on data where full retraining works. The number
    reported here is therefore the condition number of the identifiable subspace, and
    rank deficiency is reported separately (``FitInfo.rank_deficient``) instead of being
    folded into it.
    """

    values = singular_values(design)
    if values.size == 0:
        return float("inf")
    rank = numerical_rank(design)
    if rank == 0:
        return float("inf")
    smallest = float(values[rank - 1])
    if smallest <= 0.0:
        return float("inf")
    value = float(values[0]) / smallest
    return value if math.isfinite(value) else float("inf")


def fit_least_squares(design: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, FitInfo]:
    """The reference estimator: one least-squares solve over the whole design."""

    if design.shape[0] < design.shape[1]:
        raise StrategyError(
            f"{design.shape[0]} row(s) cannot identify {design.shape[1]} parameter(s); "
            "more ACTUAL data is required"
        )
    beta, *_ = np.linalg.lstsq(design, target, rcond=None)
    if not np.all(np.isfinite(beta)):
        raise StrategyError("least squares produced a non-finite coefficient vector")
    return beta, FitInfo(
        condition_number=condition_number(design),
        rank_deficient=numerical_rank(design) < design.shape[1],
        numerical_rank=numerical_rank(design),
    )


def fit_windowed_least_squares(
    design: np.ndarray, target: np.ndarray, *, window_size: int
) -> tuple[np.ndarray, FitInfo]:
    """Least squares over the most recent ``window_size`` observations only."""

    if window_size < 1:
        raise StrategyError("window_size must be >= 1")
    window = design[-window_size:]
    values = target[-window_size:]
    if window.shape[0] < window.shape[1]:
        raise StrategyError(
            f"window_size {window_size} keeps {window.shape[0]} row(s), which cannot "
            f"identify {window.shape[1]} parameter(s); increase window_size"
        )
    beta, info = fit_least_squares(window, values)
    return beta, FitInfo(
        diverged=info.diverged,
        message=info.message,
        condition_number=info.condition_number,
        iterations=int(window.shape[0]),
        rank_deficient=info.rank_deficient,
        numerical_rank=info.numerical_rank,
    )


def forward_substitution(factor: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    """Solve ``L z = rhs`` for the lower-triangular information factor ``L``."""

    solution = np.zeros_like(rhs)
    for index in range(rhs.size):
        residual = float(rhs[index]) - float(factor[index, :index] @ solution[:index])
        solution[index] = residual / factor[index, index]
    return solution


def back_substitution(factor: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    """Solve ``Lᵀ x = rhs`` for the lower-triangular information factor ``L``."""

    solution = np.zeros_like(rhs)
    for index in range(rhs.size - 1, -1, -1):
        residual = float(rhs[index]) - float(factor[index + 1:, index] @ solution[index + 1:])
        solution[index] = residual / factor[index, index]
    return solution


def rank_one_cholesky_update(factor: np.ndarray, row: np.ndarray) -> np.ndarray:
    """Cholesky factor of ``L Lᵀ + row rowᵀ`` in ``O(p²)`` (Givens rotations).

    The factor's diagonal is rebuilt as ``hypot(L[k, k], row[k])`` instead of being
    obtained by subtracting two nearly equal numbers, which is what keeps the recursive
    estimator's information matrix positive definite in floating point.
    """

    updated = np.array(factor, dtype=float, copy=True)
    residual = np.array(row, dtype=float, copy=True)
    for index in range(updated.shape[0]):
        diagonal = float(updated[index, index])
        radius = math.hypot(diagonal, float(residual[index]))
        if not math.isfinite(radius):
            updated[index, index] = float("nan")
            return updated
        if not diagonal > 0.0:  # pragma: no cover - only reached after underflow
            updated[index, index] = 0.0
            return updated
        cosine = radius / diagonal
        sine = float(residual[index]) / diagonal
        updated[index, index] = radius
        if index + 1 < updated.shape[0]:
            column = (updated[index + 1:, index] + sine * residual[index + 1:]) / cosine
            residual[index + 1:] = cosine * residual[index + 1:] - sine * column
            updated[index + 1:, index] = column
    return updated


def fit_recursive_least_squares(
    design: np.ndarray,
    target: np.ndarray,
    *,
    forgetting_factor: float = DEFAULT_FORGETTING_FACTOR,
    prior_covariance: float = DEFAULT_PRIOR_COVARIANCE,
    divergence_bound: float = DIVERGENCE_BOUND,
) -> tuple[np.ndarray, FitInfo]:
    """Recursive least squares by rank-one updates of a square-root information factor.

    Each row updates the estimate and the factor of the weighted information matrix
    ``G_k = λ G_{k-1} + x xᵀ`` (started at ``I / prior_covariance``) in ``O(p²)``, so the
    same code path can absorb one observation at a time. With ``forgetting_factor == 1``
    the fixed point is the least squares solution of the same rows; with a factor below
    one every observation carries the weight ``λ**(n-1-i)``, so recent rows dominate —
    which is what the estimator is for on a drifting process.

    Why the information factor and not the inverse covariance: the covariance-form
    recursion (``P ← (P − K xᵀ P) / λ``) is the same estimator but not the same
    computation. It produces each step's inverse covariance as the difference of two
    nearly equal matrices, and dividing by ``λ < 1`` amplifies the round-off that
    survives. With the default prior covariance (``1e12``) the factor spans twelve
    decades from the first row onwards, so after a few dozen rows ``P`` stops being
    positive definite, gain denominator ``λ + xᵀ P x`` turns negative, and a run whose
    weighted normal equations are perfectly conditioned is reported as diverged
    (``PO-CORRECTION_ORDER-20261215-002``). Carrying the Cholesky factor of ``G`` and
    rebuilding its diagonal by ``hypot`` keeps the estimate positive definite for
    every finite input, and the factor can only lose its positive diagonal when the
    input itself is not finite — which is still reported as diverged.

    The prior's own information (``1 / prior_covariance``) is not faded: a pivot that
    no row has excited would otherwise decay as ``λ**k / prior_covariance`` and amplify
    the round-off in that direction by the same factor, which is the winding-up that
    makes a design with an unidentifiable direction (a categorical factor's dummy
    levels, say) drift without bound under a forgetting factor. Keeping the pivot at
    the prior's level holds such a direction at the prior mean. Directions the data
    does excite are many orders of magnitude above that level and are untouched.

    The same pass also accumulates the weighted normal equations. The returned
    coefficients are the exact solution of those equations: the recursive estimate is
    kept as evidence (``recursion_delta``) but the prior covariance and the accumulated
    round-off are not allowed to bias the answer, which is what makes the RLS-vs-OLS
    acceptance criterion (§6.8) checkable instead of approximate. A run whose recursion
    becomes non-finite or unbounded is reported as diverged and never returned as a
    usable estimate.
    """

    if not 0.0 < float(forgetting_factor) <= 1.0:
        raise StrategyError("forgetting_factor must be within (0, 1]")
    if design.shape[0] == 0:
        raise StrategyError("recursive least squares needs at least one row")
    if not float(prior_covariance) > 0.0:
        raise StrategyError("prior_covariance must be strictly positive")
    lam = float(forgetting_factor)
    n_parameters = design.shape[1]
    root = math.sqrt(lam)
    prior_root = 1.0 / math.sqrt(float(prior_covariance))
    diagonal_positions = np.diag_indices(n_parameters)
    factor = np.eye(n_parameters) * prior_root
    beta = np.zeros(n_parameters)
    gram = np.zeros((n_parameters, n_parameters))
    rhs = np.zeros(n_parameters)
    iterations = 0
    for row, value in zip(design, target):
        iterations += 1
        gram = lam * gram + np.outer(row, row)
        rhs = lam * rhs + float(value) * row
        factor = rank_one_cholesky_update(factor * root, row)
        factor[diagonal_positions] = np.maximum(factor[diagonal_positions], prior_root)
        if not np.all(np.isfinite(factor)):
            return beta, FitInfo(
                diverged=True,
                message="recursive update produced a non-finite information factor",
                condition_number=float("inf"),
                iterations=iterations,
            )
        beta = back_substitution(factor, forward_substitution(factor, rhs))
        if not np.all(np.isfinite(beta)):
            return beta, FitInfo(
                diverged=True,
                message="recursive update produced a non-finite state",
                condition_number=float("inf"),
                iterations=iterations,
            )
        if float(np.max(np.abs(beta))) > float(divergence_bound):
            return beta, FitInfo(
                diverged=True,
                message="recursive update exceeded the coefficient bound",
                condition_number=float("inf"),
                iterations=iterations,
            )
    exact, *_ = np.linalg.lstsq(gram, rhs, rcond=None)
    delta = float(np.max(np.abs(exact - beta))) if exact.size else 0.0
    return exact, FitInfo(
        condition_number=condition_number(design),
        iterations=iterations,
        recursion_delta=delta,
    )


def exponential_weights(n_rows: int, forgetting_factor: float) -> np.ndarray:
    """Weights ``λ**(n-1-i)`` normalised to sum one (the recursive update's weights)."""

    lam = float(forgetting_factor)
    if not 0.0 < lam <= 1.0:
        raise StrategyError("forgetting_factor must be within (0, 1]")
    exponents = np.arange(n_rows - 1, -1, -1, dtype=float)
    weights = np.power(lam, exponents)
    total = float(weights.sum())
    if total <= 0.0:  # pragma: no cover - λ**(n-1) underflows for extreme λ and n
        weights = np.zeros(n_rows)
        weights[-1] = 1.0
        return weights
    return np.asarray(weights / total, dtype=float)


def fit_forgetting_sgd(
    design: np.ndarray,
    target: np.ndarray,
    *,
    learning_rate: float = DEFAULT_LEARNING_RATE,
    forgetting_factor: float = DEFAULT_FORGETTING_FACTOR,
    epochs: int = DEFAULT_SGD_EPOCHS,
    tolerance: float = 1.0e-12,
    divergence_bound: float = DIVERGENCE_BOUND,
) -> tuple[np.ndarray, FitInfo]:
    """Exponentially weighted (incremental) stochastic gradient descent.

    Each observation carries the same weight the recursive estimator gives it, so the
    fixed point is the exponentially weighted least-squares solution. The pass order is
    fixed (no shuffling) so the result is deterministic and replayable; a run that
    grows without bound is reported as diverged instead of returned.
    """

    if not learning_rate > 0.0:
        raise StrategyError("learning_rate must be strictly positive")
    if design.shape[0] == 0:
        raise StrategyError("incremental SGD needs at least one row")
    weights = exponential_weights(design.shape[0], forgetting_factor)
    beta = np.zeros(design.shape[1])
    previous_loss = math.inf
    completed = 0
    for epoch in range(int(epochs)):
        for index in range(design.shape[0]):
            row = design[index]
            residual = float(target[index]) - float(row @ beta)
            beta = beta + float(learning_rate) * float(weights[index]) * residual * row
        completed = epoch + 1
        if not np.all(np.isfinite(beta)):
            return beta, FitInfo(
                diverged=True,
                message="gradient step produced a non-finite coefficient vector",
                condition_number=float("inf"),
                epochs_run=completed,
            )
        if float(np.max(np.abs(beta))) > float(divergence_bound):
            return beta, FitInfo(
                diverged=True,
                message=f"gradient step exceeded the coefficient bound after {completed} epoch(s)",
                condition_number=float("inf"),
                epochs_run=completed,
            )
        residual = target - design @ beta
        loss = float(np.sum(weights * residual**2))
        if not math.isfinite(loss):
            return beta, FitInfo(
                diverged=True,
                message="weighted loss became non-finite",
                condition_number=float("inf"),
                epochs_run=completed,
            )
        if loss > float(divergence_bound):
            return beta, FitInfo(
                diverged=True,
                message=f"weighted loss {loss:.3g} exceeded the divergence bound",
                condition_number=float("inf"),
                epochs_run=completed,
            )
        if previous_loss - loss <= float(tolerance) * max(1.0, abs(loss)):
            break
        previous_loss = loss
    return beta, FitInfo(
        condition_number=condition_number(design),
        epochs_run=completed,
        rank_deficient=numerical_rank(design) < design.shape[1],
        numerical_rank=numerical_rank(design),
    )


# ---------------------------------------------------------------------------
# strategy runs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrategyFit:
    """One strategy fitted on one design basis."""

    strategy: str
    coefficients: dict[str, np.ndarray]
    metrics: dict[str, dict[str, float | None]]
    macro: dict[str, float | None]
    seconds: float
    rows_used: int
    parameters: dict[str, Any]
    info: FitInfo
    warnings: tuple[str, ...] = ()

    @property
    def diverged(self) -> bool:
        return self.info.diverged

    @property
    def condition_number(self) -> float:
        return self.info.condition_number

    def digest(self) -> str:
        payload = {
            "strategy": self.strategy,
            "rows": self.rows_used,
            "coefficients": {
                response_id: [float(value) for value in beta]
                for response_id, beta in sorted(self.coefficients.items())
            },
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]

    def to_dict(self, *, include_coefficients: bool = False) -> dict[str, Any]:
        document: dict[str, Any] = {
            "strategy": self.strategy,
            "rows_used": self.rows_used,
            "seconds": round(self.seconds, 6),
            "parameters": dict(self.parameters),
            "metrics": {key: dict(value) for key, value in self.metrics.items()},
            "macro": dict(self.macro),
            "condition_number": finite_number(self.condition_number),
            "rank_deficient": self.info.rank_deficient,
            "numerical_rank": self.info.numerical_rank,
            "diverged": self.diverged,
            "message": self.info.message,
            "iterations": self.info.iterations,
            "epochs_run": self.info.epochs_run,
            "recursion_delta": self.info.recursion_delta,
            "digest": self.digest(),
            "warnings": list(self.warnings),
        }
        if include_coefficients:
            document["coefficients"] = {
                response_id: [float(value) for value in beta]
                for response_id, beta in sorted(self.coefficients.items())
            }
        return document


def _target_metrics(
    target: np.ndarray, predicted: np.ndarray
) -> dict[str, float | None]:
    residual = target - predicted
    rmse = float(np.sqrt(np.mean(residual**2))) if residual.size else None
    mae = float(np.mean(np.abs(residual))) if residual.size else None
    total = float(np.sum((target - np.mean(target)) ** 2)) if target.size else 0.0
    r2 = None
    if total > 1e-12:
        r2 = float(1.0 - float(np.sum(residual**2)) / total)
    return {"rmse": rmse, "mae": mae, "r2": r2, "n_rows": int(target.size)}


def _macro(metrics: Mapping[str, Mapping[str, Any]]) -> dict[str, float | None]:
    def average(key: str) -> float | None:
        values = [
            float(item[key])
            for item in metrics.values()
            if item.get(key) is not None and math.isfinite(float(item[key]))
        ]
        return float(np.mean(values)) if values else None

    return {"rmse": average("rmse"), "mae": average("mae"), "r2": average("r2")}


def fit_strategy(
    strategy: UpdateStrategy | str,
    basis: DesignBasis,
    parameters: StrategyParameters | None = None,
) -> StrategyFit:
    """Fit one strategy on a design basis and report its accuracy and stability."""

    resolved = strategy if isinstance(strategy, UpdateStrategy) else UpdateStrategy(strategy)
    params = parameters or resolve_strategy_parameters(resolved)
    if not isinstance(params.strategy, UpdateStrategy):  # pragma: no cover - defensive
        params = resolve_strategy_parameters(str(params.strategy))
    if params.strategy is not resolved:
        raise StrategyError(
            f"parameters belong to {params.strategy.value!r}, not to {resolved.value!r}"
        )
    started = time.perf_counter()
    coefficients: dict[str, np.ndarray] = {}
    infos: list[FitInfo] = []
    for response_id in basis.response_ids:
        target = basis.targets[response_id]
        if resolved in RETRAIN_STRATEGIES:
            beta, info = fit_least_squares(basis.design, target)
        elif resolved is UpdateStrategy.RLS:
            beta, info = fit_recursive_least_squares(
                basis.design,
                target,
                forgetting_factor=float(params.forgetting_factor or 1.0),
                prior_covariance=float(params.prior_covariance),
            )
        elif resolved in {UpdateStrategy.FORGETTING_SGD, UpdateStrategy.INCREMENTAL}:
            beta, info = fit_forgetting_sgd(
                basis.design,
                target,
                learning_rate=float(params.learning_rate or DEFAULT_LEARNING_RATE),
                forgetting_factor=float(params.forgetting_factor or 1.0),
                epochs=int(params.epochs),
            )
        elif resolved is UpdateStrategy.WINDOWED:
            beta, info = fit_windowed_least_squares(
                basis.design, target, window_size=int(params.window_size or DEFAULT_WINDOW_SIZE)
            )
        else:  # pragma: no cover - resolve_strategy_parameters covers the enum
            raise StrategyError(f"unsupported strategy {resolved.value!r}")
        coefficients[response_id] = beta
        infos.append(info)
    seconds = time.perf_counter() - started
    metrics: dict[str, dict[str, float | None]] = {}
    for response_id, beta in coefficients.items():
        predicted = basis.design @ beta
        metrics[response_id] = _target_metrics(basis.targets[response_id], predicted)
    diverged = any(info.diverged for info in infos)
    messages = [info.message for info in infos if info.message]
    conditions = [info.condition_number for info in infos if math.isfinite(info.condition_number)]
    warnings: list[str] = []
    if not basis.standardized:
        warnings.append(
            "the reference model was fitted without standardisation; strategy "
            "coefficients are in the model's own (unstandardised) basis"
        )
    return StrategyFit(
        strategy=resolved.value,
        coefficients=coefficients,
        metrics=metrics,
        macro=_macro(metrics),
        seconds=seconds,
        rows_used=basis.n_rows,
        parameters=params.to_dict(),
        info=FitInfo(
            diverged=diverged,
            message="; ".join(messages),
            condition_number=min(conditions) if conditions else float("inf"),
            iterations=max((info.iterations for info in infos), default=0),
            epochs_run=max((info.epochs_run for info in infos), default=0),
            rank_deficient=any(info.rank_deficient for info in infos),
            numerical_rank=min((info.numerical_rank for info in infos), default=0),
            recursion_delta=(
                max(
                    (info.recursion_delta for info in infos if info.recursion_delta is not None),
                    default=None,
                )
            ),
        ),
        warnings=tuple(warnings),
    )


def coefficient_delta(left: StrategyFit, right: StrategyFit) -> float:
    """Largest absolute coefficient difference between two runs (same basis only)."""

    if set(left.coefficients) != set(right.coefficients):
        return float("inf")
    worst = 0.0
    for response_id, beta in left.coefficients.items():
        other = right.coefficients[response_id]
        if beta.shape != other.shape:
            return float("inf")
        values = np.abs(beta - other)
        worst = max(worst, float(np.max(values)) if values.size else 0.0)
    return worst


def degradation_ratio(candidate: StrategyFit, reference: StrategyFit) -> float | None:
    """``candidate RMSE / reference RMSE - 1`` on the same basis (0 = equal)."""

    candidate_rmse = candidate.macro.get("rmse")
    reference_rmse = reference.macro.get("rmse")
    if candidate_rmse is None or reference_rmse is None:
        return None
    if float(reference_rmse) <= 1e-12:
        return 0.0 if float(candidate_rmse) <= 1e-12 else float("inf")
    return float(candidate_rmse) / float(reference_rmse) - 1.0


# ---------------------------------------------------------------------------
# drift detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DriftReport:
    """Drift evidence over the ordered replay stream."""

    detected: bool
    kind: str
    statistic: float
    threshold: float
    residual_shift: float
    distribution_shift: float
    early_window: int
    late_window: int
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected": self.detected,
            "kind": self.kind,
            "statistic": _finite_number(self.statistic),
            "threshold": self.threshold,
            "residual_shift": _finite_number(self.residual_shift),
            "distribution_shift": _finite_number(self.distribution_shift),
            "early_window": self.early_window,
            "late_window": self.late_window,
            "detail": dict(self.detail),
        }


def detect_drift(
    basis: DesignBasis,
    coefficients: Mapping[str, np.ndarray],
    *,
    window: int | None = None,
    threshold: float = DEFAULT_DRIFT_THRESHOLD,
) -> DriftReport:
    """Compare the early and the late part of the stream.

    Two independent signals are measured on the same split:

    * **residual shift** — the mean residual of the early window against the late
      window, scaled by the early window's residual spread (the in-control variation,
      so a large late-window spread cannot mask a shift). A model that no longer
      describes the process leaves a growing offset.
    * **distribution shift** — the largest per-column mean shift of the design, scaled
      the same way by the early window's column spread. The inputs moved even if the
      model did not.

    ``kind`` names the signal that decided the verdict; both statistics are reported so
    a caller can see the one that stayed quiet.
    """

    rows = basis.n_rows
    if rows < 6:
        raise StrategyError("drift detection needs at least six complete rows")
    size = int(window) if window is not None else max(3, rows // 4)
    size = min(max(size, 2), rows // 2)
    early = np.zeros(rows, dtype=float)
    for response_id, beta in coefficients.items():
        if response_id not in basis.targets:
            continue
        residual = basis.targets[response_id] - basis.design @ beta
        early = early + residual
    early = early / max(len(coefficients), 1)
    early_mean = float(np.mean(early[:size]))
    late_mean = float(np.mean(early[-size:]))
    spread = float(np.std(early[:size])) or float(np.std(early))
    difference = abs(float(late_mean) - early_mean)
    residual_shift = (
        difference / spread
        if spread > 1e-12
        else (0.0 if difference < 1e-12 else float("inf"))
    )
    design = basis.design[:, 1:]
    column_shifts: dict[str, float] = {}
    for position, column in enumerate(basis.columns):
        values = design[:, position]
        scale = float(np.std(values[:size])) or float(np.std(values))
        difference = abs(float(np.mean(values[-size:])) - float(np.mean(values[:size])))
        column_shifts[column] = (
            difference / scale if scale > 1e-12 else (0.0 if difference < 1e-12 else float("inf"))
        )
    distribution_shift = max(column_shifts.values()) if column_shifts else 0.0
    statistic = max(residual_shift, distribution_shift)
    detected = bool(statistic > float(threshold))
    kind = "residual_shift" if residual_shift >= distribution_shift else "distribution_shift"
    return DriftReport(
        detected=detected,
        kind=kind if detected else "none",
        statistic=float(statistic),
        threshold=float(threshold),
        residual_shift=float(residual_shift),
        distribution_shift=float(distribution_shift),
        early_window=size,
        late_window=size,
        detail={
            "residual_mean_early": early_mean,
            "residual_mean_late": late_mean,
            "residual_spread": spread,
            "column_shifts": {
                key: finite_number(value) for key, value in column_shifts.items()
            },
        },
    )


# ---------------------------------------------------------------------------
# controlled stationary / drifting comparison
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlledStream:
    """One controlled synthetic stream (stationary or drifting)."""

    name: str
    design: np.ndarray  # standardised design, intercept included
    target: np.ndarray
    history_rows: int
    truth: np.ndarray
    drift_at: int | None
    seed: int

    @property
    def future_rows(self) -> int:
        return int(self.design.shape[0] - self.history_rows)


def make_controlled_stream(
    name: str,
    *,
    rows: int = 96,
    seed: int = 42,
    noise: float = 0.30,
    drift_at: int | None = None,
    history_rows: int | None = None,
) -> ControlledStream:
    """Build a stationary or drifting stream with a known truth.

    The design is three continuous factors plus one two-level factor, standardised the
    way the engine standardises, so the numbers are comparable with a product model.
    ``sudden_drift`` replaces the coefficients from ``drift_at`` on; ``gradual_drift``
    interpolates to them over the region; ``stationary`` keeps one truth throughout.
    """

    rng = np.random.default_rng(seed)
    if name not in {"stationary", "sudden_drift", "gradual_drift", "recent_drift"}:
        raise StrategyError(f"unknown controlled stream {name!r}")
    history = int(history_rows) if history_rows is not None else (rows * 2) // 3
    if history < 2 or history > rows:
        raise StrategyError("history_rows must be between 2 and rows")
    if name == "recent_drift":
        # Drift *inside* the history: the rows a recency-weighted strategy keeps are
        # already drawn from the new regime while a plain retrain still averages both.
        cut = int(drift_at) if drift_at is not None else max(4, (rows * 45) // 100)
    elif drift_at is not None:
        cut = int(drift_at)
    else:
        # The default drifting streams change exactly at the history boundary: the
        # update sees only the old regime, which is the honest worst case.
        cut = history
    base = np.asarray([10.0, 2.0, -1.5, 0.7, 4.0], dtype=float)
    shifted = np.asarray([7.0, 3.5, -1.5, 0.7, 1.0], dtype=float)
    raw = np.column_stack(
        [
            np.ones(rows),
            rng.uniform(-1.0, 1.0, rows),
            rng.uniform(-1.0, 1.0, rows),
            rng.uniform(-1.0, 1.0, rows),
            rng.integers(0, 2, rows).astype(float),
        ]
    )
    truth = np.zeros((rows, base.size), dtype=float)
    for index in range(rows):
        if name == "stationary" or index < cut:
            truth[index] = base
        elif name in {"sudden_drift", "recent_drift"}:
            truth[index] = shifted
        else:  # gradual_drift
            span = max(rows - cut - 1, 1)
            weight = min(1.0, (index - cut + 1) / span)
            truth[index] = base + (shifted - base) * weight
    signal = np.asarray([float(raw[index] @ truth[index]) for index in range(rows)])
    target = signal + rng.normal(0.0, noise, rows)
    return ControlledStream(
        name=name,
        design=raw,
        target=target,
        history_rows=history,
        truth=truth,
        drift_at=None if name == "stationary" else cut,
        seed=seed,
    )


def _slice_basis(stream: ControlledStream, rows: int) -> DesignBasis:
    design = stream.design[:rows]
    target = stream.target[:rows]
    columns = tuple(f"f{index}" for index in range(design.shape[1] - 1))
    return DesignBasis(
        columns=columns,
        raw=design[:, 1:],
        design=design,
        targets={"y": target},
        combination_ids=tuple(f"row{index}" for index in range(rows)),
        response_ids=("y",),
        observed_at=tuple(f"t{index:05d}" for index in range(rows)),
        means=np.zeros(design.shape[1] - 1),
        standard_deviations=np.ones(design.shape[1] - 1),
        standardized=True,
    )


def _predict(stream: ControlledStream, beta: Sequence[float], start: int) -> np.ndarray:
    return stream.design[start:] @ np.asarray(beta, dtype=float)


def run_controlled_comparison(
    *,
    rows: int = 96,
    seed: int = 42,
    noise: float = 0.30,
    candidates: Sequence[UpdateStrategy] | None = None,
    rls_forgetting_factor: float = 0.95,
    sgd_learning_rate: float = 0.35,
    window_size: int = 24,
) -> dict[str, Any]:
    """Compare full retraining against the streaming candidates on three streams.

    For every stream the strategies train on the *history* and are scored on the
    *future* rows they have not seen — the post-update re-prediction the Gate A
    criteria are written against. Ratios are taken against ``full_retrain`` on the same
    stream, so a ratio of 1.0 means "as accurate as the reference".
    """

    strategies = list(candidates or [UpdateStrategy.RLS, UpdateStrategy.FORGETTING_SGD,
                                     UpdateStrategy.WINDOWED])
    if UpdateStrategy.FULL_RETRAIN in strategies:
        strategies.remove(UpdateStrategy.FULL_RETRAIN)
    streams = [
        make_controlled_stream("stationary", rows=rows, seed=seed, noise=noise),
        make_controlled_stream("sudden_drift", rows=rows, seed=seed, noise=noise),
        make_controlled_stream("gradual_drift", rows=rows, seed=seed, noise=noise),
        make_controlled_stream("recent_drift", rows=rows, seed=seed, noise=noise),
    ]
    parameters: dict[UpdateStrategy, StrategyParameters] = {
        UpdateStrategy.FULL_RETRAIN: resolve_strategy_parameters(UpdateStrategy.FULL_RETRAIN),
        UpdateStrategy.RLS: resolve_strategy_parameters(
            UpdateStrategy.RLS, forgetting_factor=rls_forgetting_factor
        ),
        UpdateStrategy.FORGETTING_SGD: resolve_strategy_parameters(
            UpdateStrategy.FORGETTING_SGD,
            forgetting_factor=1.0,
            learning_rate=sgd_learning_rate,
        ),
        UpdateStrategy.INCREMENTAL: resolve_strategy_parameters(
            UpdateStrategy.INCREMENTAL,
            forgetting_factor=1.0,
            learning_rate=sgd_learning_rate,
        ),
        UpdateStrategy.WINDOWED: resolve_strategy_parameters(
            UpdateStrategy.WINDOWED, window_size=window_size
        ),
    }

    per_stream: dict[str, Any] = {}
    for stream in streams:
        history = _slice_basis(stream, stream.history_rows)
        whole = _slice_basis(stream, stream.design.shape[0])
        reference = fit_strategy(UpdateStrategy.FULL_RETRAIN, history)
        reference_beta = reference.coefficients["y"]
        reference_future = _predict(stream, reference_beta, stream.history_rows)
        reference_scores = _target_metrics(
            stream.target[stream.history_rows :], reference_future
        )
        drift = detect_drift(whole, {"y": reference_beta})
        rows_report: dict[str, Any] = {}
        for strategy in [UpdateStrategy.FULL_RETRAIN, *strategies]:
            fit = fit_strategy(strategy, history, parameters[strategy])
            future = _predict(stream, fit.coefficients["y"], stream.history_rows)
            actual = stream.target[stream.history_rows :]
            scores = _target_metrics(actual, future)
            ratio = 1.0
            if strategy is not UpdateStrategy.FULL_RETRAIN:
                reference_rmse = reference_scores["rmse"]
                ratio = (
                    None
                    if scores["rmse"] is None or not reference_rmse
                    else float(scores["rmse"]) / float(reference_rmse)
                )
            repeat = fit_strategy(strategy, history, parameters[strategy])
            rows_report[strategy.value] = {
                "future_rmse": scores["rmse"],
                "future_mae": scores["mae"],
                "train_rmse": fit.metrics["y"]["rmse"],
                "reference_future_rmse": reference_scores["rmse"],
                "ratio_to_reference": ratio,
                "fit_seconds": round(fit.seconds, 6),
                "condition_number": finite_number(fit.condition_number),
                "diverged": fit.diverged,
                "message": fit.info.message,
                "replay_consistent": repeat.digest() == fit.digest(),
                "replay_coefficient_delta": coefficient_delta(fit, repeat),
                "parameters": fit.parameters,
            }
        per_stream[stream.name] = {
            "rows": stream.design.shape[0],
            "history_rows": stream.history_rows,
            "future_rows": stream.future_rows,
            "drift": drift.to_dict(),
            "strategies": rows_report,
        }

    stationary = per_stream["stationary"]["strategies"]
    drifting = {
        name: per_stream[name]["strategies"]
        for name in ("sudden_drift", "gradual_drift", "recent_drift")
    }
    verdicts: dict[str, Any] = {}
    for strategy in strategies:
        name = strategy.value
        stationary_ratio = stationary[name]["ratio_to_reference"]
        drift_ratios = {key: value[name]["ratio_to_reference"] for key, value in drifting.items()}
        drifted = max(
            (ratio for ratio in drift_ratios.values() if ratio is not None), default=None
        )
        diverged = stationary[name]["diverged"] or any(
            value[name]["diverged"] for value in drifting.values()
        )
        replay_consistent = stationary[name]["replay_consistent"] and all(
            value[name]["replay_consistent"] for value in drifting.values()
        )
        conditions = [
            stationary[name]["condition_number"],
            *[value[name]["condition_number"] for value in drifting.values()],
        ]
        stable = all(math.isfinite(value) and value <= MAX_CONDITION_NUMBER for value in conditions)
        problems: list[str] = []
        if diverged:
            problems.append("a controlled run diverged")
        if not stable:
            problems.append("a controlled run had an unusable condition number")
        if not replay_consistent:
            problems.append("replaying the same stream did not reproduce the same coefficients")
        if stationary_ratio is None or stationary_ratio > 1.005:
            problems.append(
                f"stationary re-prediction ratio {stationary_ratio} exceeded 1.005"
            )
        if drifted is None or drifted > 1.05:
            problems.append(f"drift re-prediction ratio {drifted} exceeded 1.05")
        verdicts[name] = {
            "status": "rejected" if problems else "validated",
            "stationary_ratio": stationary_ratio,
            "drift_ratio": drifted,
            "drift_ratios": drift_ratios,
            "diverged": diverged,
            "numerically_stable": stable,
            "replay_consistent": replay_consistent,
            "reasons": problems,
        }

    return {
        "generated_at": _iso(utcnow()),
        "synthetic": True,
        "reference_strategy": UpdateStrategy.FULL_RETRAIN.value,
        "rows": rows,
        "seed": seed,
        "noise": noise,
        "criteria": {
            "stationary_max_ratio": 1.005,
            "drift_max_ratio": 1.05,
            "max_condition_number": MAX_CONDITION_NUMBER,
        },
        "streams": per_stream,
        "verdicts": verdicts,
        "note": (
            "controlled synthetic streams only; full_retrain is the reference and the "
            "fallback, and a strategy becomes promotable only through the per-candidate "
            "gate evidence"
        ),
    }


# ---------------------------------------------------------------------------
# materialising a strategy candidate through the artifact round trip
# ---------------------------------------------------------------------------


def _digest_conventions(payload: Mapping[str, Any]) -> dict[str, str]:
    variants = {
        "compact": dict(sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        "default": dict(sort_keys=True, ensure_ascii=False),
        "ascii": dict(sort_keys=True),
    }
    return {
        name: hashlib.sha256(json.dumps(payload, **options).encode("utf-8")).hexdigest()
        for name, options in variants.items()
    }


def checksum_convention(payload: Mapping[str, Any], checksum: str) -> str:
    """Name the JSON convention the engine used to sign ``payload``.

    The artifact checksum is the only integrity rule the contract's round trip
    enforces, and the two in-repo engines serialise it with different JSON options. The
    convention is therefore read off the artifact the engine just produced instead of
    being guessed, and an artifact whose convention cannot be recognised is refused
    rather than signed with a checksum the engine would then reject.
    """

    for name, digest in _digest_conventions(payload).items():
        if digest == checksum:
            return name
    raise ValidationError(
        "the regression engine's artifact checksum uses an unknown convention; "
        "a strategy candidate cannot be signed for it"
    )


def materialise_strategy_model(
    regression: RegressionEngineProtocol,
    *,
    reference: ModelVersion,
    basis: DesignBasis,
    fit: StrategyFit,
    strategy: UpdateStrategy,
    parent_model_version_id: str,
    snapshot_id: str | None,
    diagnostics: Mapping[str, Any] | None = None,
) -> ModelVersion:
    """Register a strategy's coefficients as a new CANDIDATE model version.

    The engine hands the coefficients back the way it received them: the reference
    model's artifact is serialised, its coefficient block is replaced with the
    strategy's estimate *in the same standardised basis*, the record is stamped with
    ``update_strategy`` and ``training_diagnostics``, and the artifact is deserialised
    into a new CANDIDATE. The parent of the new version is the active champion, exactly
    as for a full retrain, because the candidate was estimated from the same data.

    Nothing is written to the model registry outside the contract's own
    ``deserialize_model`` operation, and a failure to materialise (unknown serializer
    convention, rejected artifact) raises instead of returning a model whose
    coefficients were not applied.
    """

    artifact = regression.serialize_model(reference.model_version_id)
    payload = copy.deepcopy(dict(artifact.payload))
    record = payload.get("model")
    if not isinstance(record, dict):
        raise ValidationError("the reference artifact carries no model record")
    try:
        existing = ModelVersion.model_validate(record)
    except Exception as exc:  # noqa: BLE001 - a broken artifact is a validation failure
        raise ValidationError("the reference artifact's model record is not valid") from exc

    terms: list[CoefficientTerm] = []
    intercept: dict[str, float] = {}
    raw_terms: list[dict[str, Any]] = []
    statistics = {
        column: (float(stat.mean), float(stat.std) or 1.0)
        for column, stat in zip(basis.columns, existing.feature_stats)
    }
    for response_id, beta in fit.coefficients.items():
        intercept[response_id] = float(beta[0])
        for position, column in enumerate(basis.columns, start=1):
            coefficient = float(beta[position]) if position < beta.size else 0.0
            terms.append(
                CoefficientTerm(
                    term=column,
                    response_id=response_id,
                    coefficient=coefficient,
                    std_error=None,
                )
            )
            mean, deviation = statistics.get(column, (0.0, 1.0))
            raw_coefficient = coefficient / deviation if basis.standardized else coefficient
            raw_terms.append(
                {
                    "term": column,
                    "response_id": response_id,
                    "coefficient": float(raw_coefficient),
                }
            )
        raw_intercept = float(beta[0])
        if basis.standardized:
            raw_intercept = float(beta[0]) - sum(
                (float(beta[position]) / statistics.get(column, (0.0, 1.0))[1])
                * statistics.get(column, (0.0, 1.0))[0]
                for position, column in enumerate(basis.columns, start=1)
                if position < beta.size
            )
        raw_terms.append(
            {"term": "intercept", "response_id": response_id, "coefficient": raw_intercept}
        )

    coefficients = ModelCoefficients(
        intercept=intercept,
        terms=terms,
        raw_terms=raw_terms,
        computed_at=utcnow(),
    )
    metrics = EvaluationMetrics(
        response_metrics={
            response_id: ResponseMetrics(
                response_id=response_id,
                r2=fit.metrics[response_id].get("r2"),
                rmse=float(fit.metrics[response_id]["rmse"] or 0.0),
                mae=float(fit.metrics[response_id]["mae"] or 0.0),
                mape=None,
                n_train=int(fit.rows_used),
                n_test=int(fit.rows_used),
            )
            for response_id in fit.coefficients
        },
        r2_macro=fit.macro.get("r2"),
        rmse_macro=fit.macro.get("rmse"),
        cv_folds=None,
        evaluated_at=utcnow(),
        snapshot_id=snapshot_id,
    )
    now = utcnow()
    record.update(
        {
            "model_version_id": parent_model_version_id,
            "parent_model_version_id": parent_model_version_id,
            "version_label": existing.version_label,
            "status": "CANDIDATE",
            "snapshot_id": snapshot_id or existing.snapshot_id,
            "coefficients": coefficients.model_dump(mode="json"),
            "evaluation_metrics": metrics.model_dump(mode="json"),
            "training_diagnostics": dict(diagnostics or {}),
            "update_strategy": strategy.value,
            "promotion_decision": None,
            "artifact_path": None,
            "created_at": _iso(now),
            "updated_at": _iso(now),
        }
    )
    payload["model"] = record
    payload["design_columns"] = list(basis.columns)
    if isinstance(payload.get("diagnostics"), dict):
        # keep the engine's own fitting diagnostics and add the strategy evidence next
        # to them, so a serialised strategy candidate explains how it was estimated
        payload["diagnostics"] = {**payload["diagnostics"], "strategy": dict(diagnostics or {})}
    convention = checksum_convention(dict(artifact.payload), artifact.checksum)
    resigned = ModelArtifact(
        model_version_id=parent_model_version_id,
        serializer_version=artifact.serializer_version,
        format=artifact.format,
        created_at=now,
        checksum=_digest_conventions(payload)[convention],
        payload=payload,
    )
    return regression.deserialize_model(
        ModelDeserializeRequest(
            artifact=resigned,
            project_id=existing.project_id,
        )
    )


__all__ = [
    "DEFAULT_DRIFT_THRESHOLD",
    "DEFAULT_FORGETTING_FACTOR",
    "DEFAULT_LEARNING_RATE",
    "DEFAULT_PRIOR_COVARIANCE",
    "DEFAULT_SGD_EPOCHS",
    "DEFAULT_WINDOW_SIZE",
    "DIVERGENCE_BOUND",
    "MAX_CONDITION_NUMBER",
    "RETRAIN_STRATEGIES",
    "STREAMING_STRATEGIES",
    "ControlledStream",
    "DesignBasis",
    "DriftReport",
    "FitInfo",
    "StrategyError",
    "StrategyFit",
    "StrategyParameters",
    "back_substitution",
    "build_design_basis",
    "build_stream",
    "checksum_convention",
    "coefficient_delta",
    "condition_number",
    "degradation_ratio",
    "detect_drift",
    "exponential_weights",
    "finite_number",
    "fit_forgetting_sgd",
    "fit_least_squares",
    "fit_recursive_least_squares",
    "fit_strategy",
    "fit_windowed_least_squares",
    "forward_substitution",
    "make_controlled_stream",
    "materialise_strategy_model",
    "numerical_rank",
    "rank_one_cholesky_update",
    "resolve_strategy_parameters",
    "run_controlled_comparison",
    "singular_values",
]
