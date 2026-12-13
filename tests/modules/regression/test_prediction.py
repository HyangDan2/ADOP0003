"""R04 prediction engine: single, batch, unmeasured, out-of-domain, re-prediction."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import BatchPredictRequest, FitModelRequest, PredictRequest
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.core.contracts.errors import (
    ModelNotActiveError,
    NotFoundError,
    OutOfDomainError,
)
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"


def _included(dataset):
    return [combo for combo in dataset.bundle.combinations if combo.exclusion_status.value == "included"]


def test_single_combination_prediction_matches_the_truth(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values())),
    )
    combination = dataset.bundle.combinations[0]
    record = engine.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )
    assert record.combination_id == combination.combination_id
    assert record.model_version_id == model.model_version_id
    assert record.input_values == combination.factor_values
    values = {
        dataset.bundle.factor_by_id[fid].name: value
        for fid, value in combination.factor_values.items()
    }
    values["cat"] = next(
        level.label
        for level in dataset.bundle.factor_by_id[dataset.factor_ids["cat"]].levels
        if level.level_id == values["cat"]
    )
    assert record.predicted_values[dataset.response_ids["viscosity"]] == pytest.approx(
        10.0 + 2.0 * values["x1"] - 1.5 * values["x2"] + 3.0 * (values["cat"] == "B"), abs=1e-8
    )
    assert record.predicted_values[dataset.response_ids["haze"]] == pytest.approx(
        5.0 - 0.5 * values["x1"] + 4.0 * (values["cat"] == "C"), abs=1e-8
    )


def test_adhoc_prediction_and_input_values(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    factor_values = {
        dataset.factor_ids["x1"]: 4.0,
        dataset.factor_ids["x2"]: 1.5,
        dataset.factor_ids["cat"]: dataset.level_ids["cat"]["B"],
    }
    record = engine.predict(model.model_version_id, PredictRequest(factor_values=factor_values))
    assert record.combination_id is None
    assert record.input_values == factor_values
    assert record.predicted_values[dataset.response_ids["viscosity"]] == pytest.approx(
        10.0 + 2.0 * 4.0 - 1.5 * 1.5 + 3.0, abs=1e-8
    )


def test_batch_prediction_keeps_every_item_and_the_batch_id(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    combinations = _included(dataset)[:2]
    request = BatchPredictRequest(
        batch_id="batch-regression-01",
        items=[
            PredictRequest(combination_id=combinations[0].combination_id),
            PredictRequest(combination_id=combinations[1].combination_id),
            PredictRequest(
                factor_values={
                    dataset.factor_ids["x1"]: 5.0,
                    dataset.factor_ids["x2"]: 2.0,
                    dataset.factor_ids["cat"]: dataset.level_ids["cat"]["A"],
                }
            ),
        ],
    )
    result = engine.batch_predict(model.model_version_id, request)
    assert result.batch_id == "batch-regression-01"
    assert len(result.records) == 3
    assert all(record.batch_id == "batch-regression-01" for record in result.records)
    assert result.out_of_domain_count == 0


def test_predict_all_covers_the_valid_design(linear_dataset) -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=6)],
        responses=[SyntheticResponse("y", lambda values: values["x1"])],
        n_formulations=6,
        excluded_indices=[0],
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]])
    )
    result = engine.predict_all(model.model_version_id)
    assert len(result.records) == 5
    assert all(record.combination_id for record in result.records)
    excluded = [combo for combo in dataset.bundle.combinations if combo.exclusion_status.value == "excluded"]
    assert excluded[0].combination_id not in {record.combination_id for record in result.records}
    with_excluded = engine.predict_all(model.model_version_id, include_excluded=True)
    assert len(with_excluded.records) == 6


def test_predict_unmeasured_only_returns_formulations_without_complete_targets() -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=8)],
        responses=[
            SyntheticResponse("y", lambda values: 2.0 * values["x1"]),
            SyntheticResponse("z", lambda values: values["x1"] - 1.0),
        ],
        n_formulations=8,
        seed=2,
        omit_targets={3: ["z"], 5: ["y"]},
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values())),
    )
    result = engine.predict_unmeasured(model.model_version_id)
    assert len(result.records) == 2
    measured = {record.combination_id for record in engine.predict_all(model.model_version_id).records}
    assert {record.combination_id for record in result.records} <= measured


def test_out_of_range_input_raises_a_warning_not_an_error(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    record = engine.predict(
        model.model_version_id,
        PredictRequest(
            factor_values={
                dataset.factor_ids["x1"]: 99.0,
                dataset.factor_ids["x2"]: 1.0,
                dataset.factor_ids["cat"]: dataset.level_ids["cat"]["A"],
            }
        ),
    )
    warning = record.out_of_domain_warning
    assert warning is not None and warning.is_out_of_domain
    assert dataset.factor_ids["x1"] in warning.factor_ids
    assert warning.max_relative_distance > 0
    assert "outside" in warning.message
    validation = engine.validate_prediction(record.prediction_id)
    assert validation.is_out_of_domain is True
    assert validation.within_specification is False


def test_in_range_input_has_no_out_of_domain_warning(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    record = engine.predict(
        model.model_version_id,
        PredictRequest(
            factor_values={
                dataset.factor_ids["x1"]: 5.0,
                dataset.factor_ids["x2"]: 2.5,
                dataset.factor_ids["cat"]: dataset.level_ids["cat"]["C"],
            }
        ),
    )
    assert record.out_of_domain_warning is None


def test_unknown_level_is_out_of_domain_at_prediction(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    with pytest.raises(OutOfDomainError) as error:
        engine.predict(
            model.model_version_id,
            PredictRequest(
                factor_values={
                    dataset.factor_ids["x1"]: 1.0,
                    dataset.factor_ids["x2"]: 1.0,
                    dataset.factor_ids["cat"]: "lvl_00000000000000000099",
                }
            ),
        )
    assert error.value.code.value == "OUT_OF_DOMAIN"


def test_archived_model_cannot_predict(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    archived = model.model_copy(update={"status": ModelLifecycleStatus.ARCHIVED})
    engine.repository.save(archived)
    with pytest.raises(ModelNotActiveError) as error:
        engine.predict(
            archived.model_version_id,
            PredictRequest(combination_id=dataset.bundle.combinations[0].combination_id),
        )
    assert error.value.code.value == "MODEL_NOT_ACTIVE"


def test_re_prediction_with_another_model_version_differs(linear_engine) -> None:
    dataset, engine = linear_engine
    response_id = dataset.response_ids["viscosity"]
    ols = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    ridge = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge",
            response_ids=[response_id],
            hyperparameters={"alpha": 400.0},
        ),
    )
    combination = dataset.bundle.combinations[0]
    first = engine.predict(ols.model_version_id, PredictRequest(combination_id=combination.combination_id))
    second = engine.predict(ridge.model_version_id, PredictRequest(combination_id=combination.combination_id))
    assert first.model_version_id != second.model_version_id
    assert first.predicted_values[response_id] != pytest.approx(
        second.predicted_values[response_id]
    )
    repeat = engine.predict(ols.model_version_id, PredictRequest(combination_id=combination.combination_id))
    assert repeat.predicted_values == first.predicted_values


def test_prediction_never_writes_actual_data(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    before = len(dataset.bundle.measurements)
    combination = dataset.bundle.combinations[0]
    record = engine.predict(model.model_version_id, PredictRequest(combination_id=combination.combination_id))
    assert len(dataset.bundle.measurements) == before
    assert record.model_version_id == model.model_version_id
    with pytest.raises(NotFoundError):
        engine.get_prediction("prd_00000000000000000099")
    assert engine.get_prediction(record.prediction_id) == record
