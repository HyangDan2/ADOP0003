"""REV.01 §2 — 1차/2차 comparison on one grouped formulation split."""

from __future__ import annotations

import numpy as np
import pytest
from sklearn.linear_model import LinearRegression

from backend.core.contracts.dto import FitModelRequest, PreprocessingRequestInput
from backend.core.contracts.entities import PreprocessingConfig
from backend.core.contracts.enums import PolynomialDegreeDecision
from backend.core.contracts.entities import Measurement
from backend.core.contracts.ids import new_id
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from backend.modules.regression.dataset import prepare_training_rows
from backend.modules.regression.features import FeatureLayout, factor_specs

PROJECT = "prj_00000000000000000001"


def _with_duplicate_measurements(bundle):
    copies = [
        Measurement.model_validate(
            {
                **measurement.model_dump(mode="json"),
                "measurement_id": new_id("msr"),
            }
        )
        for measurement in bundle.measurements
    ]
    return type(bundle)(
        project_id=bundle.project_id,
        factors=bundle.factors,
        responses=bundle.responses,
        combinations=bundle.combinations,
        measurements=bundle.measurements + tuple(copies),
        snapshot_id=bundle.snapshot_id,
        snapshot_label=bundle.snapshot_label,
    )


def quadratic_project(*, noise: float = 0.01, seed: int = 11):
    return build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=10)],
        responses=[SyntheticResponse("yq", lambda values: 2.0 + 0.4 * values["x1"] ** 2, noise=noise)],
        n_formulations=10,
        seed=seed,
    )


def _rows(dataset, response_ids):
    prepared = prepare_training_rows(dataset.bundle, response_ids)
    return list(prepared.rows), prepared


def _reference_error(dataset, model, degree: int, split_ids: set[str], train_ids: set[str], response_ids):
    """Independent reference: manual design + train-only scaling + sklearn OLS."""

    factors = list(dataset.bundle.factors)
    rows, _ = _rows(dataset, response_ids)
    config = PreprocessingConfig(
        encoder=model.preprocessing_config.encoder,
        missing_policy=str(model.preprocessing_config.missing_policy),
        standardize=model.preprocessing_config.standardize,
        polynomial_degree=degree,
        include_interactions=model.preprocessing_config.include_interactions,
        random_seed=model.preprocessing_config.random_seed,
    )
    layout = FeatureLayout.build(factor_specs(factors), config)
    raw = {row.combination_id: layout.raw_row(row.factor_values).values for row in rows}
    columns = layout.column_names
    train = [row for row in rows if row.combination_id in train_ids]
    validation = [row for row in rows if row.combination_id in split_ids]
    matrix_train = np.asarray([[raw[row.combination_id][column] for column in columns] for row in train])
    matrix_validation = np.asarray(
        [[raw[row.combination_id][column] for column in columns] for row in validation]
    )
    mean = matrix_train.mean(axis=0)
    std = matrix_train.std(axis=0)
    std[std <= 1e-12] = 1.0
    scaled_train = (matrix_train - mean) / std
    scaled_validation = (matrix_validation - mean) / std
    errors: list[float] = []
    for response_id in response_ids:
        y_train = np.asarray([row.values[response_id] for row in train])
        y_validation = np.asarray([row.values[response_id] for row in validation])
        model_sk = LinearRegression().fit(scaled_train, y_train)
        predicted = model_sk.predict(scaled_validation)
        errors.append(float(np.sqrt(np.mean((y_validation - predicted) ** 2))))
    return float(np.mean(errors))


def test_degree_2_is_adopted_when_it_lowers_the_validation_error() -> None:
    dataset = quadratic_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_ids = [dataset.response_ids["yq"]]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    comparison = model.degree_comparison
    assert comparison is not None
    assert comparison.decision is PolynomialDegreeDecision.ADOPTED
    assert comparison.selected_degree == 2
    assert comparison.compared_degrees == [1, 2]
    assert comparison.split_method.value == "group_by_formulation"
    assert comparison.formulation_key == "combination_id"
    assert comparison.metric.value == "rmse"
    assert comparison.validation_error["2"] < comparison.validation_error["1"]
    assert model.preprocessing_config.polynomial_degree == 2
    assert "x1^2" in [column for entry in model.feature_schema for column in entry.columns]


def test_degree_1_is_retained_when_degree_2_does_not_improve() -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=20)],
        responses=[SyntheticResponse("yl", lambda values: 3.0 + 2.0 * values["x1"], noise=0.05)],
        n_formulations=20,
        seed=1,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_ids = [dataset.response_ids["yl"]]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    comparison = model.degree_comparison
    assert comparison is not None
    assert comparison.decision is PolynomialDegreeDecision.RETAINED
    assert comparison.selected_degree == 1
    assert comparison.reason
    assert comparison.validation_error["1"] < comparison.validation_error["2"]
    assert model.preprocessing_config.polynomial_degree == 1
    assert not any("^" in column for entry in model.feature_schema for column in entry.columns)


def test_default_degree_1_runs_no_adoption(linear_dataset) -> None:
    dataset = linear_dataset
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    comparison = model.degree_comparison
    assert comparison is not None
    assert comparison.decision is PolynomialDegreeDecision.RETAINED
    assert comparison.selected_degree == 1
    assert comparison.validation_error == {}
    assert "1차항" in comparison.reason
    assert model.preprocessing_config.polynomial_degree == 1


def test_formulation_ids_never_overlap_between_train_and_validation() -> None:
    synthetic = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=9)],
        responses=[
            SyntheticResponse(
                "y", lambda values: 1.0 + 0.3 * values["x1"] ** 2, noise=0.01, repeats=2
            )
        ],
        n_formulations=9,
        seed=5,
    )
    dataset = _with_duplicate_measurements(synthetic.bundle)
    response_ids = [synthetic.response_ids["y"]]
    engine = RegressionEngine(StaticDatasetSource(dataset))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    split = diagnostics["split"]
    assert set(split["train_formulation_ids"]) & set(split["validation_formulation_ids"]) == set()
    assert split["overlap"] == 0
    assert split["method"] == "group_by_formulation"
    assert diagnostics["rows"]["duplicate_measurements_averaged"] > 0
    # repeated measurement records are averaged into one row per formulation
    assert diagnostics["rows"]["final_fit_formulations"] == 9


def test_recorded_degree_errors_match_a_train_only_reference_on_the_same_split() -> None:
    dataset = quadratic_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_ids = [dataset.response_ids["yq"]]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    train_ids = set(diagnostics["split"]["train_formulation_ids"])
    validation_ids = set(diagnostics["split"]["validation_formulation_ids"])
    assert train_ids and validation_ids and not (train_ids & validation_ids)

    reference = {
        degree: _reference_error(dataset, model, degree, validation_ids, train_ids, response_ids)
        for degree in (1, 2)
    }
    comparison = model.degree_comparison
    assert comparison is not None
    for degree in (1, 2):
        assert comparison.validation_error[str(degree)] == pytest.approx(
            reference[degree], rel=1e-6, abs=1e-9
        )
    assert comparison.selected_degree == 2
    # adopting degree 2 is decided by exactly these numbers, no hidden threshold
    assert comparison.validation_error["2"] < comparison.validation_error["1"]
    assert diagnostics["degree"]["comparison"]["overlap"] == 0


def test_insufficient_validation_keeps_degree_1_with_a_reason() -> None:
    from backend.modules.regression.dataset import TrainingRow
    from backend.modules.regression.degree import compare_degrees
    from backend.modules.regression.features import FactorSpec
    from backend.core.contracts.entities import NumericRange
    from backend.core.contracts.enums import AlgorithmName, FactorType

    specs = [
        FactorSpec(
            factor_id="fct_00000000000000000001",
            name="a",
            display_name="a",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=10.0),
        )
    ]
    rows = [
        TrainingRow("cmb_00000000000000000001", {"fct_00000000000000000001": 1.0}, {"rsp_00000000000000000001": 2.0}),
        TrainingRow("cmb_00000000000000000002", {"fct_00000000000000000001": 4.0}, {"rsp_00000000000000000001": 5.0}),
    ]
    config = PreprocessingConfig(polynomial_degree=2)
    outcome = compare_degrees(
        specs=specs,
        rows=rows,
        response_ids=["rsp_00000000000000000001"],
        config=config,
        algorithm=AlgorithmName.OLS,
        hyperparameters={},
        test_size=0.5,
        seed=42,
    )
    comparison = outcome.comparison
    assert comparison.decision is PolynomialDegreeDecision.RETAINED
    assert comparison.selected_degree == 1
    assert comparison.reason
    assert comparison.validation_error == {"1": None, "2": None}
    assert outcome.effective_degree == 1
