"""R06 explainability: coefficients, factor/interaction impact, importance, comparison."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import FitModelRequest, PredictRequest, PreprocessingRequestInput
from backend.core.contracts.enums import ImportanceMethod, MetricName
from backend.core.contracts.errors import ValidationError
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"


def test_coefficient_analysis_separates_raw_and_standardized_values(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]),
    )
    analysis = engine.get_coefficient_analysis(model.model_version_id)
    response = analysis.responses[0]
    raw = {entry.term: entry.raw for entry in response.entries}
    assert response.intercept_raw == pytest.approx(10.0, abs=1e-8)
    assert raw["x1"] == pytest.approx(2.0, abs=1e-8)
    mean_response = float(
        sum(
            row.values[dataset.response_ids["viscosity"]]
            for row in __import__("backend.modules.regression.dataset", fromlist=["prepare_training_rows"]).prepare_training_rows(
                dataset.bundle, [dataset.response_ids["viscosity"]]
            ).rows
        )
        / 27
    )
    assert response.intercept_standardized == pytest.approx(mean_response, abs=1e-8)
    for entry in response.entries:
        assert entry.standardized is not None
        assert entry.std_error is not None and entry.std_error >= 0


def test_factor_impact_reports_main_effects(linear_engine) -> None:
    dataset, engine = linear_engine
    response_id = dataset.response_ids["viscosity"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    report = engine.get_factor_impact(model.model_version_id, response_id)
    effects = {factor.name: factor.effect for factor in report.factors}
    assert effects["x1"] == pytest.approx(20.0, abs=1e-6)
    assert effects["x2"] == pytest.approx(7.5, abs=1e-6)
    assert effects["cat"] == pytest.approx(3.0, abs=1e-6)
    assert [factor.name for factor in report.factors] == ["x1", "x2", "cat"]
    assert "causation" in report.note


def test_interaction_terms_have_their_own_impact_entry() -> None:
    dataset = build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 4.0, steps=5),
            ContinuousFactor("x2", 0.0, 4.0, steps=5),
        ],
        responses=[SyntheticResponse("y", lambda values: 1.0 + 0.5 * values["x1"] * values["x2"])],
        n_formulations=25,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=[response_id],
            preprocessing=PreprocessingRequestInput(include_interactions=True),
        ),
    )
    analysis = engine.get_coefficient_analysis(model.model_version_id)
    raw = {entry.term: entry.raw for entry in analysis.responses[0].entries}
    assert raw["x1*x2"] == pytest.approx(0.5, abs=1e-8)
    report = engine.get_factor_impact(model.model_version_id, response_id)
    terms = {item.term: item for item in report.interactions}
    assert "x1*x2" in terms
    assert terms["x1*x2"].raw_coefficient == pytest.approx(0.5, rel=1e-6)
    importance = engine.get_feature_importance(model.model_version_id)
    assert any(entry.feature_name == "x1*x2" for entry in importance.entries)


def test_permutation_importance_ranks_the_influential_factor_first() -> None:
    dataset = build_dataset(
        factors=[
            ContinuousFactor("strong", 0.0, 10.0, steps=6),
            ContinuousFactor("weak", 0.0, 10.0, steps=6),
        ],
        responses=[
            SyntheticResponse(
                "y", lambda values: 5.0 * values["strong"] + 0.01 * values["weak"], noise=0.01
            )
        ],
        n_formulations=36,
        seed=8,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    report = engine.get_feature_importance(model.model_version_id, ImportanceMethod.PERMUTATION)
    assert report.method is ImportanceMethod.PERMUTATION
    assert report.entries[0].feature_name == "strong"
    assert report.entries[0].importance > report.entries[1].importance
    coefficient_report = engine.get_feature_importance(model.model_version_id)
    assert any("standardized coefficient" in coefficient_report.note for _ in [0])
    with pytest.raises(ValidationError, match="tree-based"):
        engine.get_feature_importance(model.model_version_id, ImportanceMethod.IMPURITY)


def test_model_comparison_ranks_by_the_requested_metric(linear_engine) -> None:
    dataset, engine = linear_engine
    responses = list(dataset.response_ids.values())
    ols = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=responses))
    ridge = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge", response_ids=responses, hyperparameters={"alpha": 200.0}
        ),
    )
    comparison = engine.compare_models([ols.model_version_id, ridge.model_version_id])
    assert len(comparison.rows) == 2
    assert comparison.rows[0].rank == 1
    assert comparison.rows[0].metric_value <= comparison.rows[1].metric_value
    assert comparison.rows[0].delta_to_best == pytest.approx(0.0)
    assert comparison.winner_model_id in {ols.model_version_id, ridge.model_version_id}
    by_r2 = engine.compare_models(
        [ols.model_version_id, ridge.model_version_id], MetricName.R2
    )
    assert by_r2.metric is MetricName.R2
    assert by_r2.rows[0].metric_value >= by_r2.rows[1].metric_value


def test_prediction_explanation_adds_up_to_the_raw_prediction(linear_engine) -> None:
    dataset, engine = linear_engine
    response_id = dataset.response_ids["viscosity"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    combination = dataset.bundle.combinations[3]
    record = engine.predict(model.model_version_id, PredictRequest(combination_id=combination.combination_id))
    explanation = engine.explain_prediction(record.prediction_id)
    response = explanation.responses[0]
    total = response.intercept + sum(term.contribution for term in response.terms)
    assert total == pytest.approx(response.raw_prediction, abs=1e-9)
    assert response.delivered_prediction == pytest.approx(
        record.predicted_values[response_id], abs=1e-12
    )
    assert explanation.adjustments == ()
