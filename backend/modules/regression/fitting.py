"""Fit/predict plumbing shared by the engine and the degree comparison.

Kept separate so the 1차/2차 comparison and the final training run use the exact same
code path: fit the preprocessor on the rows it is given (never on validation rows),
then fit one linear model per response on that design.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from backend.core.contracts.enums import AlgorithmName
from backend.core.contracts.errors import AMREError

from .algorithms import LinearSolution, fit_linear
from .dataset import TrainingRow
from .features import FeatureLayout, FittedPreprocessor


@dataclass(frozen=True)
class FitResult:
    layout: FeatureLayout
    preprocessor: FittedPreprocessor
    rows: tuple[TrainingRow, ...]
    design: np.ndarray
    solutions: dict[str, LinearSolution]
    warnings: tuple[str, ...] = ()

    @property
    def predictors(self) -> int:
        return len(self.preprocessor.stats)

    def predict_rows(
        self, rows: Sequence[TrainingRow], response_ids: Sequence[str] | None = None
    ) -> dict[str, np.ndarray]:
        wanted = list(response_ids) if response_ids else list(self.solutions)
        missing = [response_id for response_id in wanted if response_id not in self.solutions]
        if missing:
            raise KeyError(f"model does not predict responses: {missing}")
        design = self.preprocessor.transform_rows([row.factor_values for row in rows])
        return {
            response_id: design @ self.solutions[response_id].coefficients
            + self.solutions[response_id].intercept
            for response_id in wanted
        }


def fit_on_rows(
    layout: FeatureLayout,
    rows: Sequence[TrainingRow],
    response_ids: Sequence[str],
    algorithm: AlgorithmName,
    hyperparameters: Mapping[str, object],
    *,
    warnings: list[str] | None = None,
) -> FitResult:
    collected: list[str] = warnings if warnings is not None else []
    preprocessor, usable = FittedPreprocessor.fit(
        layout, [row.factor_values for row in rows], warnings=collected
    )
    kept = tuple(rows[index] for index in usable)
    design = preprocessor.transform_rows([row.factor_values for row in kept])
    solutions: dict[str, LinearSolution] = {}
    for response_id in response_ids:
        target = np.asarray([row.values[response_id] for row in kept], dtype=float)
        solutions[response_id] = fit_linear(
            algorithm, design, target, preprocessor.columns, hyperparameters
        )
        collected.extend(
            f"{response_id}: {message}" for message in solutions[response_id].warnings
        )
    return FitResult(
        layout=layout,
        preprocessor=preprocessor,
        rows=kept,
        design=design,
        solutions=solutions,
        warnings=tuple(dict.fromkeys(collected)),
    )


def collect_fit_errors(error: AMREError) -> str:
    return getattr(error, "message", str(error))


__all__ = ["FitResult", "fit_on_rows", "collect_fit_errors"]
