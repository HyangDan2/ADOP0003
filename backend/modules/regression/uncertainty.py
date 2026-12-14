"""Prediction / confidence intervals for the linear models (WO-R11-0002).

Two different questions, two different intervals — never converted into each other:

* **prediction interval (PI)** — where a *new observation* of the response may fall.
  It carries the residual noise on top of the estimation error:
  ``ŷ ± t·s·sqrt(1 + h)``.
* **confidence interval (CI)** — where the model's *mean response* at that input may
  fall. It carries only the estimation error: ``ŷ ± t·s·sqrt(h)``.

``h`` is the leverage of the input under the fitted design, ``s`` the residual
standard error (``sqrt(RSS/(n - rank))``) and ``t`` the two-sided Student-t quantile at
``level`` with ``n - rank`` degrees of freedom. Because ``sqrt(1 + h) > sqrt(h)`` for
every ``h``, the PI is always strictly wider than the CI at the same level; a test
pins that inequality and the empirical coverage of the PI.

Leakage: the interval state is built from exactly the rows the coefficients were fitted
on (``FitResult``). Validation/holdout rows enter only when a *coverage* number is
measured, never when the interval width is estimated. Prediction needs no dataset at
all: the state is carried with the model (the compact part on the model record, the
Gram inverse in the model artifact's diagnostics), so nothing is re-read at predict
time.

When the exact Gram inverse is not available (a model restored without its artifact
diagnostics), leverage falls back to the mean ``p / n`` and the state says so
(``leverage_policy: "mean"``) instead of silently pretending to be exact.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.core.contracts.entities import ModelVersion

from .fitting import FitResult

INTERVAL_LEVEL = 0.95
MIN_DEGREES_OF_FREEDOM = 1
MAX_STORED_GRAM_INVERSE = 64


@dataclass(frozen=True)
class ResponseIntervalParameters:
    """Residual scale of one response (original response units)."""

    sigma: float
    degrees_of_freedom: int
    t_quantile: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "sigma": self.sigma,
            "degrees_of_freedom": self.degrees_of_freedom,
            "t_quantile": self.t_quantile,
        }


@dataclass(frozen=True)
class IntervalState:
    level: float
    columns: tuple[str, ...]
    n_train: int
    predictors: int
    per_response: dict[str, ResponseIntervalParameters] = field(default_factory=dict)
    gram_inverse: np.ndarray | None = None
    leverage_policy: str = "exact"

    @property
    def available(self) -> bool:
        return bool(self.per_response)

    @property
    def has_intercept_column(self) -> bool:
        if self.gram_inverse is None:
            return False
        return self.gram_inverse.shape[0] == len(self.columns) + 1

    def leverage(self, design_row: Sequence[float]) -> float:
        vector = np.asarray(design_row, dtype=float)
        if self.gram_inverse is None:
            return self.mean_leverage
        augmented = (
            np.concatenate(([1.0], vector)) if self.has_intercept_column else vector
        )
        if augmented.shape[0] != self.gram_inverse.shape[0]:
            return self.mean_leverage
        leverage = float(augmented @ self.gram_inverse @ augmented)
        if not math.isfinite(leverage) or leverage < 0.0:
            return self.mean_leverage
        return min(leverage, 1.0)

    @property
    def mean_leverage(self) -> float:
        if self.n_train <= 0:
            return 0.0
        parameters = self.predictors + (1 if self.has_intercept_column else 0)
        return float(parameters) / float(self.n_train)

    def bounds(
        self, response_id: str, point: float, design_row: Sequence[float]
    ) -> tuple[float, float, float, float] | None:
        """``(pi_low, pi_high, ci_low, ci_high)`` for one point prediction."""

        parameters = self.per_response.get(response_id)
        if parameters is None:
            return None
        objective = float(point)
        if not math.isfinite(objective):
            return None
        sigma = parameters.sigma
        if not math.isfinite(sigma) or sigma < 0.0:
            return None
        leverage = self.leverage(design_row)
        t_value = parameters.t_quantile
        ci_half = t_value * sigma * math.sqrt(max(leverage, 0.0))
        pi_half = t_value * sigma * math.sqrt(1.0 + max(leverage, 0.0))
        pi_low, pi_high = objective - pi_half, objective + pi_half
        ci_low, ci_high = objective - ci_half, objective + ci_half
        # A zero-width interval (sigma == 0) is legitimate for an exact fit; the
        # ordering is still guaranteed by construction.
        return (pi_low, pi_high, ci_low, ci_high)

    def document(self) -> dict[str, Any]:
        """Serialisable form kept in the model artifact diagnostics."""

        payload: dict[str, Any] = {
            "level": self.level,
            "columns": list(self.columns),
            "n_train": self.n_train,
            "predictors": self.predictors,
            "leverage_policy": self.leverage_policy,
            "per_response": {
                response_id: parameters.as_dict()
                for response_id, parameters in self.per_response.items()
            },
        }
        if self.gram_inverse is not None:
            payload["gram_inverse"] = self.gram_inverse.tolist()
        return payload

    def summary_document(self) -> dict[str, Any]:
        """Compact form kept on the model record (wire-safe, no matrices)."""

        return {
            "level": self.level,
            "n_train": self.n_train,
            "predictors": self.predictors,
            "leverage_policy": self.leverage_policy,
            "per_response": {
                response_id: parameters.as_dict()
                for response_id, parameters in self.per_response.items()
            },
        }


def t_quantile(level: float, degrees_of_freedom: int) -> float:
    """Two-sided Student-t quantile.

    ``scipy.special.stdtrit`` is the inverse t-CDF and costs ~3 MB of RSS, where
    ``scipy.stats.t.ppf`` pulls in the whole distribution framework (~40 MB) — same
    number, an order of magnitude cheaper for a closed-network desktop product.
    """

    probability = 0.5 + float(level) / 2.0
    dof = max(int(degrees_of_freedom), 1)
    try:
        from scipy.special import stdtrit  # local import keeps the module importable alone

        return float(stdtrit(dof, probability))
    except Exception:  # pragma: no cover - scipy is a declared dependency
        # Normal approximation, only used if scipy is unavailable at runtime.
        normal = {0.90: 1.6448536269514722, 0.95: 1.959963984540054, 0.99: 2.5758293035489004}
        closest = min(normal, key=lambda key: abs(key - float(level)))
        return normal[closest]


def build_interval_state(
    fit: FitResult,
    response_ids: Sequence[str],
    *,
    level: float = INTERVAL_LEVEL,
) -> IntervalState:
    """Estimate the residual scale and leverage geometry from the fitted rows only."""

    design = np.asarray(fit.design, dtype=float)
    n_train, predictors = (design.shape[0], design.shape[1]) if design.size else (0, 0)
    gram_inverse: np.ndarray | None = None
    if n_train > 0 and predictors > 0 and predictors + 1 <= MAX_STORED_GRAM_INVERSE:
        # The intercept is carried outside the design (the response is centred), so it
        # enters the leverage geometry as a leading column of ones: that is what makes
        # the mean-response variance σ²/n at the centroid rather than 0.
        augmented = np.column_stack([np.ones(n_train), design])
        gram = augmented.T @ augmented
        try:
            gram_inverse = np.linalg.inv(gram)
        except np.linalg.LinAlgError:
            gram_inverse = np.linalg.pinv(gram)
    per_response: dict[str, ResponseIntervalParameters] = {}
    for response_id in response_ids:
        solution = fit.solutions.get(response_id)
        if solution is None:
            continue
        dof = int(n_train - int(solution.rank))
        if dof < MIN_DEGREES_OF_FREEDOM:
            continue
        sigma = math.sqrt(max(float(solution.residual_sum_squares), 0.0) / dof)
        per_response[response_id] = ResponseIntervalParameters(
            sigma=float(sigma),
            degrees_of_freedom=dof,
            t_quantile=t_quantile(level, dof),
        )
    return IntervalState(
        level=float(level),
        columns=tuple(fit.preprocessor.columns),
        n_train=int(n_train),
        predictors=int(predictors),
        per_response=per_response,
        gram_inverse=gram_inverse,
        leverage_policy="exact" if gram_inverse is not None else "mean",
    )


def interval_state_from_document(document: Mapping[str, Any] | None) -> IntervalState | None:
    if not isinstance(document, Mapping):
        return None
    level = document.get("level")
    columns = document.get("columns") or ()
    per_response_raw = document.get("per_response")
    if not isinstance(level, (int, float)) or not isinstance(per_response_raw, Mapping):
        return None
    per_response: dict[str, ResponseIntervalParameters] = {}
    for response_id, values in per_response_raw.items():
        if not isinstance(values, Mapping):
            continue
        sigma = values.get("sigma")
        dof = values.get("degrees_of_freedom")
        quantile = values.get("t_quantile")
        if not isinstance(sigma, (int, float)) or not isinstance(dof, int):
            continue
        if not isinstance(quantile, (int, float)):
            quantile = t_quantile(float(level), int(dof))
        per_response[str(response_id)] = ResponseIntervalParameters(
            sigma=float(sigma),
            degrees_of_freedom=int(dof),
            t_quantile=float(quantile),
        )
    if not per_response:
        return None
    gram_inverse = None
    raw_inverse = document.get("gram_inverse")
    if isinstance(raw_inverse, Sequence) and raw_inverse and not isinstance(raw_inverse, str):
        try:
            matrix = np.asarray(raw_inverse, dtype=float)
        except (TypeError, ValueError):
            matrix = None
        if matrix is not None and matrix.ndim == 2 and matrix.shape[0] == matrix.shape[1]:
            gram_inverse = matrix
    return IntervalState(
        level=float(level),
        columns=tuple(str(column) for column in columns),
        n_train=int(document.get("n_train") or 0),
        predictors=int(document.get("predictors") or (gram_inverse.shape[0] if gram_inverse is not None else 0)),
        per_response=per_response,
        gram_inverse=gram_inverse,
        leverage_policy=str(document.get("leverage_policy") or ("exact" if gram_inverse is not None else "mean")),
    )


def interval_state_from_model(
    model: ModelVersion, document: Mapping[str, Any] | None = None
) -> IntervalState | None:
    """Rebuild the state from the artifact diagnostics or the model record summary.

    The artifact copy is preferred (it carries the exact Gram inverse). The model
    record's ``training_diagnostics.uncertainty`` block is enough for the widths, with
    mean-leverage geometry, so an artifact-less model still reports honest intervals.
    """

    state = interval_state_from_document(document)
    if state is not None:
        return state
    block = None
    if isinstance(model.training_diagnostics, Mapping):
        block = model.training_diagnostics.get("uncertainty")
    if not isinstance(block, Mapping):
        return None
    return interval_state_from_document(block)


def coverage_rate(
    intervals: Sequence[tuple[float, float]], actual: Sequence[float]
) -> float | None:
    """Share of actual values inside their interval (``None`` if nothing to score)."""

    if not intervals or len(intervals) != len(actual):
        return None
    total = 0
    inside = 0
    for (low, high), value in zip(intervals, actual):
        if not (math.isfinite(low) and math.isfinite(high) and math.isfinite(float(value))):
            continue
        total += 1
        if low <= float(value) <= high:
            inside += 1
    if total == 0:
        return None
    return inside / total


def intervals_for_rows(
    state: IntervalState,
    preprocessor,
    factor_rows: Sequence[Mapping[str, Any]],
    response_ids: Sequence[str],
    points: Mapping[str, Sequence[float]],
    *,
    level: float | None = None,
) -> dict[str, dict[str, list[float]]]:
    """Bulk interval computation for evaluation/coverage measurements.

    Returns ``{"prediction_interval_lower": {response: [...]}, ...}``. Rows the state
    cannot score (unknown response, non-finite point) simply carry no entry.
    """

    design = preprocessor.transform_rows(list(factor_rows))
    leverage = _leverage_vector(state, design)
    output: dict[str, dict[str, list[float]]] = {
        "prediction_interval_lower": {},
        "prediction_interval_upper": {},
        "confidence_interval_lower": {},
        "confidence_interval_upper": {},
    }
    chosen_level = float(level if level is not None else state.level)
    for response_id in response_ids:
        parameters = state.per_response.get(response_id)
        if parameters is None:
            continue
        sigma = parameters.sigma
        if not math.isfinite(sigma) or sigma < 0.0:
            continue
        quantile = (
            parameters.t_quantile
            if abs(chosen_level - state.level) < 1e-12
            else t_quantile(chosen_level, parameters.degrees_of_freedom)
        )
        point_values = np.asarray(points[response_id], dtype=float)
        ci_half = quantile * sigma * np.sqrt(np.clip(leverage, 0.0, None))
        pi_half = quantile * sigma * np.sqrt(1.0 + np.clip(leverage, 0.0, None))
        output["prediction_interval_lower"][response_id] = (point_values - pi_half).tolist()
        output["prediction_interval_upper"][response_id] = (point_values + pi_half).tolist()
        output["confidence_interval_lower"][response_id] = (point_values - ci_half).tolist()
        output["confidence_interval_upper"][response_id] = (point_values + ci_half).tolist()
    return output


def _leverage_vector(state: IntervalState, design: np.ndarray) -> np.ndarray:
    if design.size == 0:
        return np.zeros(0, dtype=float)
    if state.gram_inverse is None:
        return np.full(design.shape[0], state.mean_leverage, dtype=float)
    augmented = (
        np.column_stack([np.ones(design.shape[0]), design])
        if state.has_intercept_column
        else design
    )
    if augmented.shape[1] != state.gram_inverse.shape[0]:
        return np.full(design.shape[0], state.mean_leverage, dtype=float)
    leverage = np.einsum("ij,jk,ik->i", augmented, state.gram_inverse, augmented)
    leverage = np.where(np.isfinite(leverage), leverage, state.mean_leverage)
    return np.clip(leverage, 0.0, 1.0)


__all__ = [
    "INTERVAL_LEVEL",
    "MAX_STORED_GRAM_INVERSE",
    "ResponseIntervalParameters",
    "IntervalState",
    "t_quantile",
    "build_interval_state",
    "interval_state_from_document",
    "interval_state_from_model",
    "coverage_rate",
    "intervals_for_rows",
]
