"""R05 evaluation: holdout/CV, R²/MAE/RMSE, adjusted R², residuals, leakage guards."""

from __future__ import annotations

import numpy as np
import pytest
from sklearn.linear_model import LinearRegression

from backend.core.contracts.dto import EvaluateModelRequest, FitModelRequest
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


def _noisy_project(seed: int = 21, noise: float = 0.4):
    return build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 10.0, steps=6),
            ContinuousFactor("x2", 0.0, 5.0, steps=4),
        ],
        responses=[
            SyntheticResponse(
                "y", lambda values: 4.0 + 1.5 * values["x1"] - 0.8 * values["x2"], noise=noise
            )
        ],
        n_formulations=24,
        seed=seed,
    )


def test_holdout_metrics_match_an_independent_sklearn_reference() -> None:
    dataset = _noisy_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id], test_size=0.25)
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    split = diagnostics["split"]
    train_ids = set(split["train_formulation_ids"])
    validation_ids = set(split["validation_formulation_ids"])

    rows = list(prepare_training_rows(dataset.bundle, [response_id]).rows)
    layout = FeatureLayout.build(
        factor_specs(dataset.bundle.factors), model.preprocessing_config
    )
    raw = {row.combination_id: layout.raw_row(row.factor_values).values for row in rows}
    columns = layout.column_names
    train = [row for row in rows if row.combination_id in train_ids]
    validation = [row for row in rows if row.combination_id in validation_ids]
    matrix_train = np.asarray([[raw[row.combination_id][column] for column in columns] for row in train])
    matrix_validation = np.asarray(
        [[raw[row.combination_id][column] for column in columns] for row in validation]
    )
    mean = matrix_train.mean(axis=0)
    std = matrix_train.std(axis=0)
    std[std <= 1e-12] = 1.0
    reference = LinearRegression().fit(
        (matrix_train - mean) / std, [row.values[response_id] for row in train]
    )
    predicted = reference.predict((matrix_validation - mean) / std)
    actual = np.asarray([row.values[response_id] for row in validation])
    rmse = float(np.sqrt(np.mean((actual - predicted) ** 2)))
    mae = float(np.mean(np.abs(actual - predicted)))

    recorded = model.evaluation_metrics.response_metrics[response_id]
    assert recorded.rmse == pytest.approx(rmse, rel=1e-8, abs=1e-10)
    assert recorded.mae == pytest.approx(mae, rel=1e-8, abs=1e-10)
    assert recorded.n_test == len(validation)
    assert recorded.n_train == len(train)
    assert recorded.n_train + recorded.n_test == len(rows)


def test_adjusted_r2_is_reported_and_uses_the_recorded_counts() -> None:
    dataset = _noisy_project(seed=22)
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    metrics = model.evaluation_metrics.response_metrics[response_id]
    predictors = diagnostics["preprocessing"]["feature_count"]
    expected = 1.0 - (1.0 - metrics.r2) * (metrics.n_test - 1) / (
        metrics.n_test - predictors - 1
    )
    assert diagnostics["holdout"]["adjusted_r2_macro"] == pytest.approx(expected, rel=1e-9)


def test_grouped_cross_validation_folds_are_disjoint() -> None:
    dataset = _noisy_project(seed=23)
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], cv_folds=4),
    )
    cv = engine.get_training_diagnostics(model.model_version_id)["cross_validation"]
    assert cv["status"] == "ok"
    assert cv["folds"] == 4
    assert len(cv["splits"]) == 4
    for split in cv["splits"]:
        assert split["overlap"] == 0
        assert split["train_formulations"] + split["validation_formulations"] == 24
    assert cv["cv_rmse_mean"] is not None and cv["cv_r2_mean"] is not None
    assert model.evaluation_metrics.cv_folds == 4
    assert len(model.evaluation_metrics.fold_scores) == 4


def test_cross_validation_is_skipped_when_there_are_too_few_formulations() -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x1", 0.0, 10.0, steps=6)],
        responses=[SyntheticResponse("y", lambda values: values["x1"])],
        n_formulations=6,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols", response_ids=[dataset.response_ids["y"]], cv_folds=5
        ),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    assert diagnostics["cross_validation"]["status"] == "unavailable"
    assert any("교차검증" in message for message in diagnostics["warnings"])
    assert model.evaluation_metrics.cv_folds is None


def test_evaluate_model_reports_in_sample_metrics_and_rates() -> None:
    dataset = _noisy_project(seed=24)
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    report = engine.evaluate_model(model.model_version_id, EvaluateModelRequest())
    assert report.model_version_id == model.model_version_id
    metrics = report.metrics.response_metrics[response_id]
    assert metrics.n_train == 24 and metrics.n_test == 24
    assert metrics.r2 is not None and metrics.rmse > 0
    assert report.out_of_domain_rate == 0.0
    residuals = engine.analyze_residuals(model.model_version_id).responses[0]
    assert residuals.summary.rmse == pytest.approx(metrics.rmse, rel=1e-9)
    assert residuals.summary.count == 24


def test_residual_analysis_orders_the_worst_formulations() -> None:
    dataset = _noisy_project(seed=25, noise=1.5)
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    analysis = engine.analyze_residuals(model.model_version_id)
    report = analysis.responses[0]
    magnitudes = [abs(point.residual) for point in report.worst]
    assert magnitudes == sorted(magnitudes, reverse=True)
    assert report.summary.max_abs == pytest.approx(magnitudes[0], rel=1e-9)
    assert report.summary.durbin_watson is not None


def test_adjusted_r2_is_null_when_it_is_undefined_for_the_split() -> None:
    dataset = build_dataset(
        factors=[
            ContinuousFactor("a", 0.0, 10.0, steps=3),
            ContinuousFactor("b", 0.0, 10.0, steps=3),
            ContinuousFactor("c", 0.0, 10.0, steps=3),
            ContinuousFactor("d", 0.0, 10.0, steps=3),
        ],
        responses=[SyntheticResponse("y", lambda values: values["a"] + values["b"] + values["c"] + values["d"])],
        n_formulations=12,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]]),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    recorded = model.evaluation_metrics.response_metrics[dataset.response_ids["y"]]
    assert recorded.r2 is not None
    assert recorded.n_test <= diagnostics["preprocessing"]["feature_count"] + 1
    assert diagnostics["holdout"]["adjusted_r2_macro"] is None
