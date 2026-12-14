"""Numerical diagnostics exposed with a model version (WO-R11-0002).

Everything here is computed from the rows the model was fitted on and is written to two
places:

* ``ModelVersion.training_diagnostics`` — the compact, wire-safe summary: multicollinearity
  (VIF of every design column, condition number, rank), per-response residual/outlier
  diagnostics (studentized residual extremes, Cook's distance, leverage, the flagged
  formulations) and the interval parameters.
* the model artifact's diagnostics document — the same summary plus the exact leverage
  geometry (Gram inverse), which is too large for the wire but is needed to replay exact
  prediction intervals after a restart.

Outlier rules (documented, not tuned per dataset):

* studentized residual — internally studentized, ``e / (s·sqrt(1 - h))``; a value with
  ``|r*| > 3`` is flagged as a residual outlier.
* leverage — ``h = xᵀ(XᵀX)⁻¹x``; ``h > 3p/n`` is flagged as a high-leverage point.
* Cook's distance — ``D = (e² / (p·s²)) · h / (1 - h)²``; ``D > 4/n`` is flagged as
  influential.

The flagged set is deterministic: the same input gives the same ids in the same order
(a test runs the same fit twice and compares).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

STUDENTIZED_OUTLIER = 3.0
LEVERAGE_FACTOR = 3.0
COOKS_FACTOR = 4.0
TOP_OUTLIERS = 10
ZERO = 1e-12


@dataclass(frozen=True)
class ResponseDiagnostics:
    response_id: str
    sigma: float
    degrees_of_freedom: int
    max_abs_studentized: float | None
    max_cooks_distance: float | None
    max_leverage: float | None
    outlier_count: int
    high_leverage_count: int
    influential_count: int
    outliers: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "response_id": self.response_id,
            "sigma": self.sigma,
            "degrees_of_freedom": self.degrees_of_freedom,
            "max_abs_studentized_residual": self.max_abs_studentized,
            "max_cooks_distance": self.max_cooks_distance,
            "max_leverage": self.max_leverage,
            "outlier_count": self.outlier_count,
            "high_leverage_count": self.high_leverage_count,
            "influential_count": self.influential_count,
            "outliers": [dict(item) for item in self.outliers],
            "notes": list(self.notes),
        }


def leverage_diagonal(design: np.ndarray, gram_inverse: np.ndarray | None) -> np.ndarray:
    """Hat-matrix diagonal ``h_i`` for the rows of ``design``.

    The intercept is carried outside the design (the response is centred during fitting),
    so when the stored Gram inverse has one extra dimension it belongs to the augmented
    design ``[1, X]`` and a column of ones is prepended.
    """

    matrix = np.asarray(design, dtype=float)
    if matrix.size == 0:
        return np.zeros(0, dtype=float)
    if gram_inverse is None:
        return np.zeros(matrix.shape[0], dtype=float)
    augmented = matrix
    if gram_inverse.shape[0] == matrix.shape[1] + 1:
        augmented = np.column_stack([np.ones(matrix.shape[0]), matrix])
    if augmented.shape[1] != gram_inverse.shape[0]:
        return np.zeros(matrix.shape[0], dtype=float)
    leverage = np.einsum("ij,jk,ik->i", augmented, gram_inverse, augmented)
    return np.clip(np.where(np.isfinite(leverage), leverage, 0.0), 0.0, 1.0)


def studentized_residuals(
    residual: Sequence[float], leverage: Sequence[float], sigma: float
) -> np.ndarray:
    values = np.asarray(residual, dtype=float)
    hats = np.asarray(leverage, dtype=float)
    if not math.isfinite(sigma) or sigma <= ZERO:
        return np.zeros_like(values)
    denominator = sigma * np.sqrt(np.clip(1.0 - hats, ZERO, None))
    return values / denominator


def cook_distances(
    residual: Sequence[float],
    leverage: Sequence[float],
    sigma: float,
    predictors: int,
) -> np.ndarray:
    values = np.asarray(residual, dtype=float)
    hats = np.asarray(leverage, dtype=float)
    if not math.isfinite(sigma) or sigma <= ZERO or predictors <= 0:
        return np.zeros_like(values)
    numerator = values**2 / (float(predictors) * sigma**2)
    amplification = hats / np.clip((1.0 - hats) ** 2, ZERO, None)
    return numerator * amplification


def response_diagnostics(
    *,
    response_id: str,
    combination_ids: Sequence[str],
    residual: Sequence[float],
    leverage: Sequence[float],
    sigma: float,
    degrees_of_freedom: int,
    predictors: int,
    rows: int,
) -> ResponseDiagnostics:
    values = np.asarray(residual, dtype=float)
    hats = np.asarray(leverage, dtype=float)
    studentized = studentized_residuals(values, hats, sigma)
    cooks = cook_distances(values, hats, sigma, predictors)
    notes: list[str] = []
    if values.size == 0:
        return ResponseDiagnostics(
            response_id=response_id,
            sigma=float(sigma),
            degrees_of_freedom=int(degrees_of_freedom),
            max_abs_studentized=None,
            max_cooks_distance=None,
            max_leverage=None,
            outlier_count=0,
            high_leverage_count=0,
            influential_count=0,
            notes=("잔차를 계산할 행이 없어 진단을 비웠다",),
        )
    if sigma <= ZERO:
        notes.append("잔차 표준오차가 0이라 studentized 잔차·Cook 거리를 0으로 보고한다")
    leverage_threshold = LEVERAGE_FACTOR * float(predictors) / max(rows, 1)
    cook_threshold = COOKS_FACTOR / max(rows, 1)
    flags = np.abs(studentized) > STUDENTIZED_OUTLIER
    influential = cooks > cook_threshold
    high_leverage = hats > leverage_threshold
    order = np.argsort(-np.abs(studentized), kind="stable")[:TOP_OUTLIERS]
    flagged: list[dict[str, Any]] = []
    for index in order:
        if not (flags[index] or influential[index] or high_leverage[index]):
            continue
        flagged.append(
            {
                "combination_id": str(combination_ids[index]),
                "row": int(index),
                "residual": float(values[index]),
                "studentized_residual": float(studentized[index]),
                "cooks_distance": float(cooks[index]),
                "leverage": float(hats[index]),
                "is_residual_outlier": bool(flags[index]),
                "is_influential": bool(influential[index]),
                "is_high_leverage": bool(high_leverage[index]),
            }
        )
    return ResponseDiagnostics(
        response_id=response_id,
        sigma=float(sigma),
        degrees_of_freedom=int(degrees_of_freedom),
        max_abs_studentized=float(np.max(np.abs(studentized))),
        max_cooks_distance=float(np.max(cooks)),
        max_leverage=float(np.max(hats)),
        outlier_count=int(np.count_nonzero(flags)),
        high_leverage_count=int(np.count_nonzero(high_leverage)),
        influential_count=int(np.count_nonzero(influential)),
        outliers=tuple(flagged),
        notes=tuple(notes),
    )


def multicollinearity_summary(
    *,
    columns: Sequence[str],
    vif: Mapping[str, float],
    condition_number: float,
    rank: int,
    complete_collinearity: bool,
    vif_warning: float = 10.0,
) -> dict[str, Any]:
    """VIF of every design column plus the condition number — always reported."""

    values = {column: _finite(vif.get(column)) for column in columns}
    finite = [value for value in values.values() if value is not None]
    infinite = [column for column, value in values.items() if value is None]
    high = [
        column
        for column, value in values.items()
        if value is not None and value > vif_warning
    ]
    return {
        "condition_number": _finite(condition_number),
        "rank": int(rank),
        "columns": int(len(columns)),
        "complete_collinearity": bool(complete_collinearity),
        "vif": values,
        "vif_max": max(finite) if finite else None,
        "vif_warning_threshold": float(vif_warning),
        "high_vif_columns": high,
        "undetermined_columns": infinite,
        "reported": True,
    }


def build_training_diagnostics(
    *,
    algorithm: str,
    hyperparameters: Mapping[str, Any],
    n_train: int,
    predictors: int,
    degree: int,
    include_interactions: bool,
    multicollinearity: Mapping[str, Any],
    residuals: Mapping[str, ResponseDiagnostics],
    uncertainty: Mapping[str, Any] | None,
    constraints: Mapping[str, str],
    adjusted_r2_macro: float | None,
    raw_terms_count: int | None,
    computed_at: str,
    notes: Sequence[str] = (),
) -> dict[str, Any]:
    """The compact diagnostics block stored on the model version (wire-safe)."""

    return {
        "engine": "amre-regression-engine/1.1",
        "measured": True,
        "computed_at": computed_at,
        "algorithm": algorithm,
        "hyperparameters": dict(hyperparameters),
        "n_train": int(n_train),
        "n_features": int(predictors),
        "degree": int(degree),
        "include_interactions": bool(include_interactions),
        "adjusted_r2_macro": adjusted_r2_macro,
        "raw_terms": {
            "count": raw_terms_count,
            "location": "coefficients.raw_terms",
        },
        "multicollinearity": dict(multicollinearity),
        "residuals": {
            response_id: diagnostics.as_dict()
            for response_id, diagnostics in residuals.items()
        },
        "uncertainty": dict(uncertainty or {}),
        "constraints": dict(constraints),
        "notes": list(dict.fromkeys(notes)),
    }


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


__all__ = [
    "STUDENTIZED_OUTLIER",
    "LEVERAGE_FACTOR",
    "COOKS_FACTOR",
    "ResponseDiagnostics",
    "leverage_diagonal",
    "studentized_residuals",
    "cook_distances",
    "response_diagnostics",
    "multicollinearity_summary",
    "build_training_diagnostics",
]
