"""Gate B (WO-R11-0003 §4.2 ①): prediction must not load the whole dataset.

At the 100k-measurement workload a single-row prediction used to pull every
measurement through the WO-0001 page API before it could read one formulation's factor
values (p95 5.99 s). These tests pin the corrected shape of the path:

* ``predict(combination_id=...)`` reads exactly that one combination and never the full
  dataset,
* batch prediction builds the design index (combinations only) and never the full
  dataset,
* the error contract is unchanged: an unknown combination is NOT_FOUND, a combination of
  another project is a VALIDATION_ERROR.
"""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import BatchPredictRequest, FitModelRequest, PredictRequest
from backend.core.contracts.errors import NotFoundError, ValidationError
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"
OTHER_PROJECT = "prj_00000000000000000002"


class _CountingSource(StaticDatasetSource):
    """A source that records which read paths the engine used."""

    def __init__(self, bundles) -> None:  # type: ignore[no-untyped-def]
        super().__init__(bundles)
        self.full_loads = 0
        self.combination_loads = 0
        self.index_loads = 0

    def load(self, project_id: str, snapshot_id: str | None = None):  # type: ignore[no-untyped-def]
        self.full_loads += 1
        return super().load(project_id, snapshot_id)

    def load_combination(self, project_id: str, combination_id: str):  # type: ignore[no-untyped-def]
        self.combination_loads += 1
        return super().load_combination(project_id, combination_id)

    def load_combinations(self, project_id: str):  # type: ignore[no-untyped-def]
        self.index_loads += 1
        return super().load_combinations(project_id)


@pytest.fixture()
def dataset():
    return build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 4.0, steps=5)],
        responses=[SyntheticResponse("y", lambda values: 2.0 + 3.0 * values["x1"])],
        n_formulations=5,
    )


@pytest.fixture()
def tracked(dataset):
    source = _CountingSource(dataset.bundle)
    engine = RegressionEngine(source)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]]),
    )
    return dataset, engine, source, model


def test_single_prediction_reads_only_the_named_combination(tracked) -> None:
    dataset, engine, source, model = tracked
    source.full_loads = 0
    source.combination_loads = 0
    combination = dataset.bundle.combinations[0]

    record = engine.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )

    assert record.combination_id == combination.combination_id
    assert source.full_loads == 0, "single-row prediction must not load the dataset"
    assert source.combination_loads == 1
    assert record.input_values == combination.factor_values


def test_batch_prediction_reads_the_design_index_only(tracked) -> None:
    dataset, engine, source, model = tracked
    source.full_loads = 0
    source.index_loads = 0
    items = [
        PredictRequest(combination_id=combo.combination_id)
        for combo in dataset.bundle.combinations
    ]

    result = engine.batch_predict(
        model.model_version_id, BatchPredictRequest(items=items)
    )

    assert len(result.records) == len(items)
    assert source.full_loads == 0, "batch prediction must not load measurements"
    assert source.index_loads == 1


def test_unknown_combination_is_not_found(tracked) -> None:
    _dataset, engine, source, model = tracked
    source.full_loads = 0
    with pytest.raises(NotFoundError):
        engine.predict(
            model.model_version_id,
            PredictRequest(combination_id="cmb_00000000000000000000"),
        )
    assert source.full_loads == 0


def test_combination_of_another_project_is_a_validation_error() -> None:
    mine = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 4.0, steps=4)],
        responses=[SyntheticResponse("y", lambda values: 1.0 + values["x1"])],
        n_formulations=4,
        project_id=PROJECT,
    )
    other = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 4.0, steps=4)],
        responses=[SyntheticResponse("y", lambda values: 1.0 + values["x1"])],
        n_formulations=4,
        project_id=OTHER_PROJECT,
    )
    source = _CountingSource([mine.bundle, other.bundle])
    engine = RegressionEngine(source)
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[mine.response_ids["y"]])
    )
    foreign = other.bundle.combinations[0]
    source.full_loads = 0

    with pytest.raises(ValidationError):
        engine.predict(
            model.model_version_id, PredictRequest(combination_id=foreign.combination_id)
        )
    assert source.full_loads == 0
