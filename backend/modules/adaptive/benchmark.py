"""WO-0003 A02 — learning-strategy benchmark (ADR evidence only).

This module exists to *decide* and *document* the R1.0 update strategy, not to serve
traffic. Nothing here is reachable from the update workflow: a candidate is always
trained by WO-0002 (``regression.fit_model``), and this benchmark never creates a
model version, never writes to the registry and never touches the active model.

It compares three ways of absorbing a new dataset:

* ``full_retrain`` — the reference: one least-squares solve over the whole training
  split. Algebraically the same computation WO-0002 performs, so its numbers are the
  production baseline.
* ``rls`` — recursive least squares (Sherman–Morrison rank-one update). Exact for a
  frozen feature basis, but it must keep the inverse covariance and cannot survive a
  schema/scaling change.
* ``incremental_sgd`` — mini-batch gradient descent with a fixed schedule. Needs
  hyperparameters and repeats, converges to a different optimum than least squares.

The numbers reported here are what ADR-0003-01 cites; the test suite asserts that RLS
reproduces least squares on a frozen basis (so it buys no accuracy), that SGD is not
better, and that RLS is path-dependent when rows arrive in another order.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from backend.core.contracts.dto import CombinationQuery, MeasurementQuery
from backend.core.contracts.enums import DataValueType, ExclusionStatus, FactorType
from backend.core.contracts.errors import InsufficientDataError, ValidationError
from backend.core.contracts.protocols import DataEngineProtocol

from .config import EngineSettings


def _utc() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class _Matrix:
    design: np.ndarray  # raw features (no intercept)
    targets: dict[str, np.ndarray]
    combination_ids: list[str]
    columns: list[str]


class LearningStrategyBenchmark:
    """Compare full retraining against recursive and incremental learning."""

    def __init__(self, data: DataEngineProtocol, settings: EngineSettings | None = None) -> None:
        self.data = data
        self.settings = settings or EngineSettings()

    # -- dataset ---------------------------------------------------------
    def _combinations(self, project_id: str) -> list[Any]:
        items: list[Any] = []
        offset = 0
        while True:
            page = self.data.query_combinations(
                project_id,
                CombinationQuery(
                    exclusion_status=ExclusionStatus.INCLUDED,
                    limit=self.settings.combination_page_size,
                    offset=offset,
                ),
            )
            items.extend(page.items)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
        return items

    def _measurements(self, project_id: str) -> list[Any]:
        items: list[Any] = []
        offset = 0
        while True:
            page = self.data.query_measurements(
                project_id,
                MeasurementQuery(
                    value_type=DataValueType.ACTUAL,
                    limit=self.settings.measurement_page_size,
                    offset=offset,
                ),
            )
            items.extend(page.items)
            offset += len(page.items)
            if not page.items or offset >= page.total:
                break
        return items

    def _matrix(
        self, project_id: str, response_ids: Sequence[str], *, polynomial_degree: int = 1
    ) -> _Matrix:
        factors = self.data.list_factors(project_id)
        combinations = self._combinations(project_id)
        measurements = self._measurements(project_id)
        by_combo: dict[str, dict[str, float]] = {}
        for measurement in measurements:
            value = measurement.effective_value
            if value is None:
                continue
            by_combo.setdefault(measurement.combination_id, {})[measurement.response_id] = float(
                value
            )
        columns: list[str] = []
        encoders: list[tuple[str, Any, list[Any]]] = []
        for factor in factors:
            if factor.factor_type is FactorType.CATEGORICAL:
                for level in factor.levels[1:]:  # reference level dropped: full-rank basis
                    columns.append(f"{factor.name}={level.label}")
                    encoders.append(("level", factor, [level.level_id]))
            else:
                columns.append(factor.name)
                encoders.append(("continuous", factor, []))
                for degree in range(2, polynomial_degree + 1):
                    columns.append(f"{factor.name}^{degree}")
                    encoders.append(("power", factor, [degree]))

        rows: list[list[float]] = []
        combo_ids: list[str] = []
        targets: dict[str, list[float]] = {response_id: [] for response_id in response_ids}
        for combination in combinations:
            values = by_combo.get(combination.combination_id, {})
            if any(response_id not in values for response_id in response_ids):
                continue
            row: list[float] = []
            for kind, factor, extra in encoders:
                raw = combination.factor_values.get(factor.factor_id)
                if kind == "level":
                    row.append(1.0 if raw == extra[0] else 0.0)
                elif kind == "power":
                    row.append(float(raw or 0.0) ** int(extra[0]))
                else:
                    row.append(float(raw or 0.0))
            rows.append(row)
            combo_ids.append(combination.combination_id)
            for response_id in response_ids:
                targets[response_id].append(values[response_id])
        if not rows:
            raise InsufficientDataError("no complete ACTUAL row for the benchmark")
        return _Matrix(
            design=np.asarray(rows, dtype=float),
            targets={key: np.asarray(value, dtype=float) for key, value in targets.items()},
            combination_ids=combo_ids,
            columns=columns,
        )

    # -- strategies ------------------------------------------------------
    @staticmethod
    def _split(n: int, test_size: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
        rng = np.random.default_rng(seed)
        indices = np.arange(n)
        rng.shuffle(indices)
        test_count = max(1, int(round(n * test_size)))
        return indices[test_count:], indices[:test_count]

    @staticmethod
    def _scale(train: np.ndarray, test: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mean = train.mean(axis=0)
        std = train.std(axis=0)
        std[std < 1e-12] = 1.0
        return (train - mean) / std, (test - mean) / std

    @staticmethod
    def _metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
        residual = y_true - y_pred
        rmse = float(np.sqrt(np.mean(residual**2)))
        mae = float(np.mean(np.abs(residual)))
        ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
        r2 = None if ss_tot <= 1e-12 else float(1.0 - np.sum(residual**2) / ss_tot)
        return {"rmse": rmse, "mae": mae, "r2": r2 if r2 is not None else float("nan")}

    def _full_retrain(
        self, x_train: np.ndarray, y_train: np.ndarray
    ) -> tuple[np.ndarray, float]:
        design = np.column_stack([np.ones(len(x_train)), x_train])
        started = time.perf_counter()
        beta, *_ = np.linalg.lstsq(design, y_train, rcond=None)
        return beta, time.perf_counter() - started

    def _rls(
        self, x_train: np.ndarray, y_train: np.ndarray, *, delta: float = 1e3
    ) -> tuple[np.ndarray, float]:
        design = np.column_stack([np.ones(len(x_train)), x_train])
        n_features = design.shape[1]
        inverse = np.eye(n_features) * delta
        beta = np.zeros(n_features)
        started = time.perf_counter()
        for row, target in zip(design, y_train):
            projected = inverse @ row
            gain = projected / (1.0 + row @ projected)
            beta = beta + gain * (target - row @ beta)
            inverse = inverse - np.outer(gain, row @ inverse)
        return beta, time.perf_counter() - started

    def _incremental_sgd(
        self,
        x_train: np.ndarray,
        y_train: np.ndarray,
        *,
        learning_rate: float = 0.05,
        epochs: int = 60,
        seed: int = 42,
    ) -> tuple[np.ndarray, float]:
        design = np.column_stack([np.ones(len(x_train)), x_train])
        beta = np.zeros(design.shape[1])
        rng = np.random.default_rng(seed)
        order = np.arange(len(design))
        started = time.perf_counter()
        for _ in range(epochs):
            rng.shuffle(order)
            for index in order:
                row = design[index]
                error = y_train[index] - row @ beta
                beta = beta + learning_rate * error * row
        return beta, time.perf_counter() - started

    # -- public API ------------------------------------------------------
    def run(
        self,
        project_id: str,
        *,
        response_ids: Sequence[str] | None = None,
        test_size: float = 0.25,
        random_seed: int = 42,
    ) -> dict[str, Any]:
        self.data.get_project(project_id)
        responses = [item.response_id for item in self.data.list_responses(project_id)]
        if response_ids:
            unknown = [rid for rid in response_ids if rid not in responses]
            if unknown:
                raise ValidationError(f"unknown response_ids: {unknown}")
            responses = list(response_ids)
        if not responses:
            raise ValidationError("project has no responses to benchmark")
        matrix = self._matrix(project_id, responses)
        if len(matrix.design) < 6:
            raise InsufficientDataError("at least 6 complete rows are required to benchmark")

        train_index, test_index = self._split(len(matrix.design), test_size, random_seed)
        x_train_raw = matrix.design[train_index]
        x_test_raw = matrix.design[test_index]
        x_train, x_test = self._scale(x_train_raw, x_test_raw)

        results: dict[str, Any] = {}
        for response_id in responses:
            y = matrix.targets[response_id]
            y_train, y_test = y[train_index], y[test_index]

            beta_full, seconds_full = self._full_retrain(x_train, y_train)
            beta_rls, seconds_rls = self._rls(x_train, y_train)
            beta_sgd, seconds_sgd = self._incremental_sgd(x_train, y_train)

            def predict(beta: np.ndarray) -> np.ndarray:
                return np.column_stack([np.ones(len(x_test)), x_test]) @ beta

            reference_scale = max(float(np.max(np.abs(beta_full))), 1e-12)

            def coef_distance(beta: np.ndarray) -> dict[str, float]:
                difference = np.abs(beta - beta_full)
                return {
                    "max_abs_difference": float(np.max(difference)),
                    "max_difference_relative_to_reference_scale": float(
                        np.max(difference) / reference_scale
                    ),
                }

            reference = self._metrics(y_test, predict(beta_full))
            rls_metrics = self._metrics(y_test, predict(beta_rls))
            sgd_metrics = self._metrics(y_test, predict(beta_sgd))

            shuffled = np.random.default_rng(seed=random_seed + 1).permutation(len(x_train))
            beta_rls_shuffled, _ = self._rls(x_train[shuffled], y_train[shuffled])
            beta_sgd_shuffled, _ = self._incremental_sgd(x_train[shuffled], y_train[shuffled])

            results[response_id] = {
                "training_rows": int(len(train_index)),
                "test_rows": int(len(test_index)),
                "feature_count": int(x_train.shape[1]),
                "strategies": {
                    "full_retrain": {
                        "metrics": reference,
                        "seconds": seconds_full,
                        "coefficients": beta_full.tolist(),
                        "versus_reference": coef_distance(beta_full),
                        "path_dependent": False,
                    },
                    "rls": {
                        "metrics": rls_metrics,
                        "seconds": seconds_rls,
                        "coefficients": beta_rls.tolist(),
                        "versus_reference": coef_distance(beta_rls),
                        "row_order_coefficient_shift": float(
                            np.max(np.abs(beta_rls_shuffled - beta_rls))
                        ),
                        "path_dependent": bool(
                            np.max(np.abs(beta_rls_shuffled - beta_rls)) > 1e-6
                        ),
                    },
                    "incremental_sgd": {
                        "metrics": sgd_metrics,
                        "seconds": seconds_sgd,
                        "coefficients": beta_sgd.tolist(),
                        "versus_reference": coef_distance(beta_sgd),
                        "row_order_coefficient_shift": float(
                            np.max(np.abs(beta_sgd_shuffled - beta_sgd))
                        ),
                        "path_dependent": bool(
                            np.max(np.abs(beta_sgd_shuffled - beta_sgd)) > 1e-6
                        ),
                    },
                },
            }

        qualitative = {
            "full_retrain": {
                "deterministic": True,
                "path_dependent": False,
                "survives_schema_or_scaling_change": True,
                "extra_state": "none",
                "maintenance": "single least-squares solve; one code path for every update",
            },
            "rls": {
                "deterministic": False,
                "path_dependent": True,
                "survives_schema_or_scaling_change": False,
                "extra_state": "inverse covariance matrix (p x p)",
                "maintenance": (
                    "must freeze feature basis/scaling; a new level, a 2차항 switch or a "
                    "different standardization invalidates the recursive state"
                ),
            },
            "incremental_sgd": {
                "deterministic": "only with a seeded order and a fixed schedule",
                "path_dependent": True,
                "survives_schema_or_scaling_change": False,
                "extra_state": "optimizer schedule and epoch count",
                "maintenance": (
                    "learning-rate/epoch tuning per dataset; converges to a different optimum "
                    "than least squares"
                ),
            },
        }
        return {
            "project_id": project_id,
            "generated_at": _utc(),
            "rows": len(matrix.design),
            "columns": matrix.columns,
            "test_size": test_size,
            "random_seed": random_seed,
            "per_response": results,
            "qualitative": qualitative,
            "reference_strategy": "full_retrain",
            "recommendation": "full_retrain",
            "note": (
                "benchmark only: the production candidate is always trained by WO-0002; "
                "see ADR-0003-01 for the adoption decision"
            ),
        }


__all__ = ["LearningStrategyBenchmark"]
