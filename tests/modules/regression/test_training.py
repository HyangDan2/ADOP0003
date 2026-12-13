"""R03 training: snapshots, multi-response, reproducibility, record contents."""

from __future__ import annotations

import numpy as np
import pytest

from backend.core.contracts.dto import FitModelRequest, PredictRequest, PreprocessingRequestInput
from backend.modules.regression.dataset import DatasetBundle
from backend.core.contracts.errors import ValidationError
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"
SNAPSHOT = "snp_00000000000000000001"


def _raw_slopes(model, response_id: str) -> dict[str, float]:
    stats = {stat.column: stat for stat in model.feature_stats}
    values = {}
    for term in model.coefficients.terms:
        if term.response_id != response_id:
            continue
        stat = stats.get(term.term)
        scale = stat.std if stat is not None and abs(stat.std) > 1e-12 else 1.0
        values[term.term] = term.coefficient / scale
    return values


def test_multi_response_training_records_each_response(linear_engine) -> None:
    dataset, engine = linear_engine
    responses = [dataset.response_ids["viscosity"], dataset.response_ids["haze"]]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=responses)
    )
    assert [entry.response_id for entry in model.response_schema] == responses
    assert set(model.coefficients.intercept) == set(responses)
    for response_id in responses:
        assert any(term.response_id == response_id for term in model.coefficients.terms)
    assert set(model.evaluation_metrics.response_metrics) == set(responses)
    record = engine.predict(
        model.model_version_id,
        PredictRequest(combination_id=dataset.bundle.combinations[0].combination_id),
    )
    assert set(record.predicted_values) == set(responses)


def test_snapshot_based_training_uses_the_snapshot_payload() -> None:
    live = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=6)],
        responses=[SyntheticResponse("y", lambda values: 2.0 * values["x1"])],
        n_formulations=6,
        seed=9,
    )
    later = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=6)],
        responses=[SyntheticResponse("y", lambda values: 5.0 * values["x1"])],
        n_formulations=6,
        seed=9,
    )
    snapshot_bundle = DatasetBundle(
        project_id=later.bundle.project_id,
        factors=later.bundle.factors,
        responses=later.bundle.responses,
        combinations=later.bundle.combinations,
        measurements=later.bundle.measurements,
        snapshot_id=SNAPSHOT,
        snapshot_label="frozen",
    )
    engine = RegressionEngine(StaticDatasetSource([live.bundle, snapshot_bundle]))
    response_id = live.response_ids["y"]

    live_model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    snapshot_model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], snapshot_id=SNAPSHOT),
    )
    assert _raw_slopes(live_model, response_id)["x1"] == pytest.approx(2.0, abs=1e-8)
    assert _raw_slopes(snapshot_model, response_id)["x1"] == pytest.approx(5.0, abs=1e-8)
    assert live_model.snapshot_id is None
    assert snapshot_model.snapshot_id == SNAPSHOT


def test_fit_is_reproducible_for_the_same_data_and_settings(linear_dataset) -> None:
    engine = RegressionEngine(StaticDatasetSource(linear_dataset.bundle))
    request = FitModelRequest(
        algorithm="ridge",
        response_ids=list(linear_dataset.response_ids.values()),
        hyperparameters={"alpha": 2.5},
    )
    first = engine.fit_model(PROJECT, request)
    second = engine.fit_model(PROJECT, request)
    assert first.model_version_id != second.model_version_id
    assert [term.coefficient for term in first.coefficients.terms] == [
        term.coefficient for term in second.coefficients.terms
    ]
    assert first.evaluation_metrics.rmse_macro == second.evaluation_metrics.rmse_macro
    first_split = engine.get_training_diagnostics(first.model_version_id)["split"]
    second_split = engine.get_training_diagnostics(second.model_version_id)["split"]
    assert first_split["train_formulation_ids"] == second_split["train_formulation_ids"]
    assert first_split["validation_formulation_ids"] == second_split["validation_formulation_ids"]


def test_hyperparameter_defaults_are_recorded(linear_dataset) -> None:
    engine = RegressionEngine(StaticDatasetSource(linear_dataset.bundle))
    response_id = linear_dataset.response_ids["viscosity"]
    ridge = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ridge", response_ids=[response_id])
    )
    assert ridge.hyperparameters["alpha"] == 1.0
    assert ridge.hyperparameters["constraints"] == {"sum_100_correction": "report"}
    lasso = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="lasso", response_ids=[response_id])
    )
    assert lasso.hyperparameters["alpha"] == 0.1
    assert lasso.hyperparameters["max_iter"] == 5000


def test_version_labels_and_parent(linear_dataset) -> None:
    engine = RegressionEngine(StaticDatasetSource(linear_dataset.bundle))
    response_id = linear_dataset.response_ids["viscosity"]
    first = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    second = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge",
            response_ids=[response_id],
            parent_model_version_id=first.model_version_id,
        ),
    )
    assert (first.version_label, second.version_label) == ("v1", "v2")
    assert second.parent_model_version_id == first.model_version_id
    page = engine.list_models(PROJECT)
    assert page.total == 2 and {item.version_label for item in page.items} == {"v1", "v2"}
    assert engine.list_models(PROJECT, status="CANDIDATE").total == 2


def test_excluded_and_incomplete_formulations_never_become_rows() -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=9)],
        responses=[
            SyntheticResponse("y", lambda values: 2.0 * values["x1"]),
            SyntheticResponse("z", lambda values: 1.0 + values["x1"]),
        ],
        n_formulations=9,
        seed=4,
        excluded_indices=[0],
        omit_targets={1: ["z"]},
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols", response_ids=list(dataset.response_ids.values())
        ),
    )
    rows = engine.get_training_diagnostics(model.model_version_id)["rows"]
    assert rows["complete_formulations"] == 7
    assert rows["excluded_formulations"] == 1
    assert rows["incomplete_formulations"] == 1


def test_prediction_replays_the_training_preprocessing_exactly(linear_engine) -> None:
    dataset, engine = linear_engine
    responses = list(dataset.response_ids.values())
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=responses,
            preprocessing=PreprocessingRequestInput(
                polynomial_degree=1, include_interactions=True
            ),
        ),
    )
    stats = {stat.column: stat for stat in model.feature_stats}
    combination = next(
        combo
        for combo in dataset.bundle.combinations
        if combo.exclusion_status.value == "included"
    )
    # independent design reconstruction from the stored record
    values: dict[str, float] = {}
    continuous: list[str] = []
    for entry in model.feature_schema:
        value = combination.factor_values[entry.factor_id]
        if entry.factor_type.value == "categorical":
            for level in entry.levels:
                for column in entry.columns:
                    if column == f"{entry.name}={level.label}":
                        values[column] = 1.0 if value == level.level_id else 0.0
        else:
            number = float(value)
            continuous.append(entry.name)
            values[entry.name] = number
            for column in entry.columns:
                if "^" in column:
                    values[column] = number ** int(column.rsplit("^", 1)[1])
    for index, first in enumerate(continuous):
        for second in continuous[index + 1 :]:
            values[f"{first}*{second}"] = values[first] * values[second]
    record = engine.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )
    for response in model.response_schema:
        total = model.coefficients.intercept[response.response_id]
        for term in model.coefficients.terms:
            if term.response_id != response.response_id:
                continue
            stat = stats[term.term]
            scaled = (values[term.term] - stat.mean) / (stat.std or 1.0)
            total += term.coefficient * scaled
        assert record.predicted_values[response.response_id] == pytest.approx(total, abs=1e-9)
    assert np.isfinite(record.predicted_values[responses[0]])
    # the recorded statistics are the ones used at prediction time
    assert {stat.column for stat in model.feature_stats} == set(values)


def test_response_subset_prediction_and_unknown_response(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols", response_ids=list(dataset.response_ids.values())
        ),
    )
    combination = dataset.bundle.combinations[0]
    record = engine.predict(
        model.model_version_id,
        PredictRequest(
            combination_id=combination.combination_id,
            response_ids=[dataset.response_ids["haze"]],
        ),
    )
    assert set(record.predicted_values) == {dataset.response_ids["haze"]}
    with pytest.raises(ValidationError, match="does not predict"):
        engine.predict(
            model.model_version_id,
            PredictRequest(
                combination_id=combination.combination_id,
                response_ids=["rsp_00000000000000000099"],
            ),
        )
