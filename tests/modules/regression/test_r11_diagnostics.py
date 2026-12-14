"""WO-R11-0002 (3) — numerical diagnostics on the model record.

Gate A criteria covered (``PICKLE-R11-GATE-A-CONTRACT-DIFF`` §6.3):

* #15 — VIF and the condition number are reported for every fitted model (when the
  condition number is below the warning threshold), and the outlier set is reproducible:
  the same input names the same formulations twice.

Also covered: ``raw_terms`` replay the standardized model on the original factor scale
(Gate B §6 b), ``adjusted_r2_macro`` on ``EvaluationMetrics``, and the residual /
studentized-residual / Cook's-distance / leverage diagnostics.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from backend.core.contracts.dto import FitModelRequest, PredictRequest, PreprocessingRequestInput
from backend.modules.regression import (
    CategoricalFactor,
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from backend.modules.regression.diagnostics import (
    cook_distances,
    leverage_diagonal,
    studentized_residuals,
)
from backend.modules.regression.metrics import metric_set

PROJECT = "prj_00000000000000000001"


def _engine(dataset, directory):
    return RegressionEngine(
        StaticDatasetSource(dataset.bundle), artifact_dir=directory / "artifacts"
    )


def _linear_project(*, noise: float = 0.4, seed: int = 21):
    return build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 10.0, steps=6),
            ContinuousFactor("x2", 0.0, 5.0, steps=5),
            CategoricalFactor("cat", ("A", "B", "C")),
        ],
        responses=[
            SyntheticResponse(
                "viscosity",
                lambda values: 10.0 + 2.0 * values["x1"] - 1.5 * values["x2"] + 3.0 * (values["cat"] == "B"),
                noise=noise,
            ),
            SyntheticResponse(
                "haze",
                lambda values: 5.0 - 0.5 * values["x1"] + 4.0 * (values["cat"] == "C"),
                noise=noise,
            ),
        ],
        seed=seed,
    )


# ---------------------------------------------------------------------------
# 1. raw terms
# ---------------------------------------------------------------------------


def test_raw_terms_replay_the_standardized_model(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values()))
    )
    coefficients = model.coefficients
    assert coefficients is not None and coefficients.raw_terms
    stats = {stat.column: stat for stat in model.feature_stats}
    raw = {(entry["response_id"], entry["term"]): entry["coefficient"] for entry in coefficients.raw_terms}
    probe = {column: stat.mean + stat.std * 0.37 for column, stat in stats.items()}
    for response_id, intercept in coefficients.intercept.items():
        standardized = intercept + sum(
            term.coefficient
            * (probe[term.term] - stats[term.term].mean)
            / (stats[term.term].std or 1.0)
            for term in coefficients.terms
            if term.response_id == response_id
        )
        raw_scale = raw[(response_id, "intercept")] + sum(
            raw[(response_id, term.term)] * probe[term.term]
            for term in coefficients.terms
            if term.response_id == response_id
        )
        assert raw_scale == pytest.approx(standardized, rel=1e-9, abs=1e-9)


def test_raw_terms_are_the_physical_slopes(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    viscosity = dataset.response_ids["viscosity"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[viscosity]))
    assert model.coefficients is not None
    raw = {
        entry["term"]: entry["coefficient"]
        for entry in model.coefficients.raw_terms
        if entry["response_id"] == viscosity
    }
    assert raw["x1"] == pytest.approx(2.0, abs=0.05)
    assert raw["x2"] == pytest.approx(-1.5, abs=0.05)
    assert raw["intercept"] == pytest.approx(10.0 + 3.0 * 0.0, abs=0.5)


def test_raw_terms_equal_standardized_terms_when_standardization_is_off(tmp_path) -> None:
    dataset = _linear_project(noise=0.0)
    engine = _engine(dataset, tmp_path)
    viscosity = dataset.response_ids["viscosity"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=[viscosity],
            preprocessing=PreprocessingRequestInput(standardize=False),
        ),
    )
    assert model.coefficients is not None
    standardized = {(term.term): term.coefficient for term in model.coefficients.terms}
    raw = {
        entry["term"]: entry["coefficient"]
        for entry in model.coefficients.raw_terms
        if entry["response_id"] == viscosity
    }
    for column, value in standardized.items():
        assert raw[column] == pytest.approx(value, rel=1e-12, abs=1e-12)


# ---------------------------------------------------------------------------
# 2. VIF / condition number — Gate A criterion #15
# ---------------------------------------------------------------------------


def test_vif_and_condition_number_are_reported_for_every_model(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values()))
    )
    block = model.training_diagnostics["multicollinearity"]
    assert block["reported"] is True
    assert set(block["vif"]) == {stat.column for stat in model.feature_stats}
    assert all(value is not None for value in block["vif"].values())
    assert block["vif_max"] is not None and block["vif_max"] >= 1.0
    assert block["condition_number"] is not None and block["condition_number"] < 1e10
    assert block["rank"] == len(model.feature_stats)
    assert block["complete_collinearity"] is False


def test_collinear_design_reports_vif_as_undetermined(tmp_path) -> None:
    formulations = [{"a": value, "a2": value} for value in (0.0, 2.0, 4.0, 6.0, 8.0, 10.0)]
    dataset = build_dataset(
        factors=[ContinuousFactor("a", 0, 10), ContinuousFactor("a2", 0, 10)],
        responses=[SyntheticResponse("y", lambda values: 1.0 + 3.0 * values["a"])],
        formulations=formulations,
    )
    engine = _engine(dataset, tmp_path)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge",
            response_ids=[dataset.response_ids["y"]],
            hyperparameters={"alpha": 1.0},
        ),
    )
    block = model.training_diagnostics["multicollinearity"]
    assert block["complete_collinearity"] is True
    assert block["undetermined_columns"]
    assert block["vif_max"] is None or math.isinf(block["vif_max"]) is False


# ---------------------------------------------------------------------------
# 3. Residual and outlier diagnostics
# ---------------------------------------------------------------------------


def test_residual_diagnostics_are_computed_and_reproducible(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["viscosity"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    block = model.training_diagnostics["residuals"][response_id]
    assert block["sigma"] >= 0.0
    assert block["degrees_of_freedom"] > 0
    assert block["max_abs_studentized_residual"] is not None
    assert block["max_cooks_distance"] is not None
    assert 0.0 <= block["max_leverage"] <= 1.0
    assert isinstance(block["outliers"], list)

    # Same data + same settings -> the same diagnostics (ids and values).
    again = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    repeat = again.training_diagnostics["residuals"][response_id]
    assert [item["combination_id"] for item in repeat["outliers"]] == [
        item["combination_id"] for item in block["outliers"]
    ]
    assert repeat["outlier_count"] == block["outlier_count"]
    assert repeat["max_abs_studentized_residual"] == pytest.approx(
        block["max_abs_studentized_residual"], rel=1e-12
    )


def test_a_planted_outlier_is_identified(tmp_path) -> None:
    dataset = _linear_project(noise=0.2, seed=31)
    response_id = dataset.response_ids["viscosity"]
    # Plant a gross error on one formulation by rewriting its ACTUAL measurement.
    from backend.core.contracts.entities import Measurement

    measurements = list(dataset.bundle.measurements)
    target_index = next(
        index
        for index, measurement in enumerate(measurements)
        if measurement.response_id == response_id
    )
    contaminated = list(measurements)
    original = contaminated[target_index]
    contaminated[target_index] = Measurement.model_validate(
        {**original.model_dump(mode="json"), "value": float(original.value) + 40.0}
    )
    bundle = type(dataset.bundle)(
        project_id=dataset.bundle.project_id,
        factors=dataset.bundle.factors,
        responses=dataset.bundle.responses,
        combinations=dataset.bundle.combinations,
        measurements=tuple(contaminated),
        snapshot_id=dataset.bundle.snapshot_id,
        snapshot_label=dataset.bundle.snapshot_label,
    )
    engine = RegressionEngine(StaticDatasetSource(bundle), artifact_dir=tmp_path / "artifacts")
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    block = model.training_diagnostics["residuals"][response_id]
    flagged = [item["combination_id"] for item in block["outliers"]]
    assert original.combination_id in flagged
    top = block["outliers"][0]
    assert top["combination_id"] == original.combination_id
    assert abs(top["studentized_residual"]) > 3.0
    assert top["cooks_distance"] > 4.0 / block["degrees_of_freedom"]


def test_studentized_residual_and_cooks_distance_formulas() -> None:
    residual = np.array([1.0, -2.0, 0.5])
    leverage = np.array([0.2, 0.5, 0.1])
    sigma = 2.0
    studentized = studentized_residuals(residual, leverage, sigma)
    expected = residual / (sigma * np.sqrt(1.0 - leverage))
    assert studentized == pytest.approx(expected)
    cooks = cook_distances(residual, leverage, sigma, predictors=3)
    expected_cooks = residual**2 / (3 * sigma**2) * leverage / (1 - leverage) ** 2
    assert cooks == pytest.approx(expected_cooks)
    diagonal = leverage_diagonal(np.array([[1.0], [2.0]]), np.eye(2))
    assert diagonal.size == 2


# ---------------------------------------------------------------------------
# 4. adjusted R² and the metric record
# ---------------------------------------------------------------------------


def test_adjusted_r2_macro_matches_an_independent_calculation(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    response_ids = list(dataset.response_ids.values())
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=response_ids))
    metrics = model.evaluation_metrics
    assert metrics is not None and metrics.adjusted_r2_macro is not None
    # Recompute from the recorded per-response metrics.
    values = []
    for response_id, item in metrics.response_metrics.items():
        if item.r2 is None:
            continue
        n = item.n_test
        p = len(model.feature_stats)
        values.append(1.0 - (1.0 - item.r2) * (n - 1) / (n - p - 1))
    assert metrics.adjusted_r2_macro == pytest.approx(float(np.mean(values)), rel=1e-12)


def test_metric_set_adjusted_r2_matches_the_recorded_value() -> None:
    actual = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    predicted = [1.1, 2.05, 2.9, 4.2, 4.95, 6.1]
    scores = metric_set("rsp", actual, predicted, n_train=6, n_test=6, predictors=2)
    expected = 1.0 - (1.0 - scores.r2) * 5 / 3
    assert scores.adjusted_r2 == pytest.approx(expected)


# ---------------------------------------------------------------------------
# 5. The diagnostics stay wire-safe and follow the contract shape
# ---------------------------------------------------------------------------


def test_training_diagnostics_is_json_serialisable_and_has_the_documented_blocks(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values()))
    )
    payload = json.dumps(model.model_dump(mode="json"))
    assert len(payload) < 200_000
    document = model.training_diagnostics
    for key in (
        "algorithm",
        "n_train",
        "n_features",
        "adjusted_r2_macro",
        "raw_terms",
        "multicollinearity",
        "residuals",
        "uncertainty",
        "constraints",
    ):
        assert key in document, key
    assert document["measured"] is True
    assert document["raw_terms"]["location"] == "coefficients.raw_terms"
    # The Gram inverse belongs to the artifact, never to the model record.
    assert "gram_inverse" not in document["uncertainty"]


def test_diagnostics_are_reproducible_for_the_same_input(tmp_path) -> None:
    dataset = _linear_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["haze"]
    first = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    second = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    left = dict(first.training_diagnostics)
    right = dict(second.training_diagnostics)
    left.pop("computed_at")
    right.pop("computed_at")
    assert left == right
