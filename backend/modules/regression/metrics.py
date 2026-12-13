"""Regression metrics and residual statistics (WO-0002 R05)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from backend.core.contracts.enums import MetricName
from backend.core.contracts.errors import ValidationError

LOWER_IS_BETTER = {MetricName.RMSE, MetricName.MAE, MetricName.MAPE}


def _arrays(actual: Sequence[float], predicted: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    y_true = np.asarray(actual, dtype=float)
    y_pred = np.asarray(predicted, dtype=float)
    if y_true.shape != y_pred.shape:
        raise ValidationError("actual and predicted values must have the same length")
    if y_true.size == 0:
        raise ValidationError("metrics require at least one observation")
    return y_true, y_pred


def residuals(actual: Sequence[float], predicted: Sequence[float]) -> np.ndarray:
    y_true, y_pred = _arrays(actual, predicted)
    return y_true - y_pred


def rmse(actual: Sequence[float], predicted: Sequence[float]) -> float:
    residual = residuals(actual, predicted)
    return float(np.sqrt(np.mean(residual**2)))


def mae(actual: Sequence[float], predicted: Sequence[float]) -> float:
    residual = residuals(actual, predicted)
    return float(np.mean(np.abs(residual)))


def mape(actual: Sequence[float], predicted: Sequence[float]) -> float | None:
    y_true, y_pred = _arrays(actual, predicted)
    residual = y_true - y_pred
    nonzero = np.abs(y_true) > 1e-12
    if not np.any(nonzero):
        return None
    return float(np.mean(np.abs(residual[nonzero] / y_true[nonzero])) * 100.0)


def r2(actual: Sequence[float], predicted: Sequence[float]) -> float | None:
    y_true, y_pred = _arrays(actual, predicted)
    residual = y_true - y_pred
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    if ss_tot <= 1e-12:
        return None
    return float(1.0 - float(np.sum(residual**2)) / ss_tot)


def adjusted_r2(r2_value: float | None, n: int, predictors: int) -> float | None:
    """Adjusted R²; ``None`` when it is undefined for this model/data pair."""

    if r2_value is None or n <= predictors + 1:
        return None
    return float(1.0 - (1.0 - r2_value) * (n - 1) / (n - predictors - 1))


def durbin_watson(actual: Sequence[float], predicted: Sequence[float]) -> float | None:
    residual = residuals(actual, predicted)
    if residual.size < 2:
        return None
    denominator = float(np.sum(residual**2))
    if denominator <= 1e-18:
        return None
    numerator = float(np.sum(np.diff(residual) ** 2))
    return numerator / denominator


def _moment(values: np.ndarray, order: int) -> float | None:
    if values.size < 2:
        return None
    mean = values.mean()
    std = values.std()
    if std <= 1e-18:
        return None
    return float(np.mean(((values - mean) / std) ** order))


@dataclass(frozen=True)
class ResidualSummary:
    response_id: str
    count: int
    mean: float
    std: float
    min_value: float
    max_value: float
    max_abs: float
    skewness: float | None = None
    kurtosis: float | None = None
    durbin_watson: float | None = None
    rmse: float = 0.0

    @classmethod
    def from_arrays(
        cls, response_id: str, actual: Sequence[float], predicted: Sequence[float]
    ) -> "ResidualSummary":
        residual = residuals(actual, predicted)
        return cls(
            response_id=response_id,
            count=int(residual.size),
            mean=float(np.mean(residual)),
            std=float(np.std(residual)),
            min_value=float(np.min(residual)),
            max_value=float(np.max(residual)),
            max_abs=float(np.max(np.abs(residual))),
            skewness=_moment(residual, 3),
            kurtosis=_moment(residual, 4),
            durbin_watson=durbin_watson(actual, predicted),
            rmse=float(np.sqrt(np.mean(residual**2))),
        )


@dataclass(frozen=True)
class MetricSet:
    """All metrics computed for one response on one split."""

    response_id: str
    r2: float | None
    adjusted_r2: float | None
    mae: float
    rmse: float
    mape: float | None
    n_train: int
    n_test: int
    residuals: tuple[float, ...]


def metric_set(
    response_id: str,
    actual: Sequence[float],
    predicted: Sequence[float],
    *,
    n_train: int,
    n_test: int,
    predictors: int,
) -> MetricSet:
    y_true, y_pred = _arrays(actual, predicted)
    r2_value = r2(y_true, y_pred)
    return MetricSet(
        response_id=response_id,
        r2=r2_value,
        adjusted_r2=adjusted_r2(r2_value, int(y_true.size), predictors),
        mae=mae(y_true, y_pred),
        rmse=rmse(y_true, y_pred),
        mape=mape(y_true, y_pred),
        n_train=n_train,
        n_test=n_test,
        residuals=tuple(float(value) for value in (y_true - y_pred)),
    )


def macro(metrics: dict[str, MetricSet], metric: MetricName) -> float | None:
    values: list[float] = []
    for item in metrics.values():
        if metric is MetricName.RMSE:
            values.append(item.rmse)
        elif metric is MetricName.MAE:
            values.append(item.mae)
        elif metric is MetricName.MAPE:
            if item.mape is not None:
                values.append(item.mape)
        elif metric is MetricName.R2:
            if item.r2 is not None:
                values.append(item.r2)
    if not values:
        return None
    return float(np.mean(values))


def is_better(metric: MetricName, candidate: float, baseline: float) -> bool:
    if not (math.isfinite(candidate) and math.isfinite(baseline)):
        return False
    if metric in LOWER_IS_BETTER:
        return candidate < baseline
    return candidate > baseline


__all__ = [
    "LOWER_IS_BETTER",
    "ResidualSummary",
    "MetricSet",
    "residuals",
    "rmse",
    "mae",
    "mape",
    "r2",
    "adjusted_r2",
    "durbin_watson",
    "metric_set",
    "macro",
    "is_better",
]
