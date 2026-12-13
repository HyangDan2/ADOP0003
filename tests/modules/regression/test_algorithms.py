"""R02/R03 algorithm behaviour: OLS, Ridge, Lasso, identifiability, multicollinearity."""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.core.contracts.dto import FitModelRequest
from backend.core.contracts.errors import InsufficientDataError, ValidationError
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from backend.modules.regression.algorithms import (
    UnidentifiableRegressionError,
    fit_linear,
    resolve_algorithm,
    resolve_hyperparameters,
)

PROJECT = "prj_00000000000000000001"


def _slope_norm(model) -> float:
    values = [term.coefficient for term in model.coefficients.terms]
    return float(np.sqrt(sum(value**2 for value in values)))


def test_ols_recovers_known_coefficients_raw(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols", response_ids=[dataset.response_ids["viscosity"]]
        ),
    )
    analysis = engine.get_coefficient_analysis(model.model_version_id)
    response = analysis.responses[0]
    raw = {entry.term: entry.raw for entry in response.entries}
    assert response.intercept_raw == pytest.approx(10.0, abs=1e-8)
    assert raw["x1"] == pytest.approx(2.0, abs=1e-8)
    assert raw["x2"] == pytest.approx(-1.5, abs=1e-8)
    assert raw["cat=B"] == pytest.approx(3.0, abs=1e-8)
    assert raw["cat=C"] == pytest.approx(0.0, abs=1e-8)
    # standardized coefficients are a different quantity, as required by R06
    standardized = {entry.term: entry.standardized for entry in response.entries}
    assert standardized["x1"] != pytest.approx(raw["x1"])
    assert analysis.standardize is True


def test_ridge_shrinks_more_as_alpha_grows(linear_engine) -> None:
    dataset, engine = linear_engine
    responses = [dataset.response_ids["viscosity"], dataset.response_ids["haze"]]
    ols = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=responses))
    ridge_small = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge", response_ids=responses, hyperparameters={"alpha": 5.0}
        ),
    )
    ridge_large = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge", response_ids=responses, hyperparameters={"alpha": 250.0}
        ),
    )
    assert _slope_norm(ridge_small) < _slope_norm(ols)
    assert _slope_norm(ridge_large) < _slope_norm(ridge_small)
    assert ridge_small.hyperparameters["alpha"] == 5.0
    assert ridge_small.hyperparameters["constraints"] == {"sum_100_correction": "report"}


def test_lasso_sets_irrelevant_coefficients_to_zero() -> None:
    rng = np.random.default_rng(3)
    x1 = np.linspace(-1.0, 1.0, 24)
    x2 = rng.normal(size=24)
    design = np.column_stack([x1, x2])
    target = 3.0 * x1
    solution = fit_linear(
        "lasso",
        design,
        target,
        ["x1", "x2"],
        {"alpha": 0.05, "max_iter": 5000, "tol": 1e-10},
    )
    assert solution.coefficients[1] == pytest.approx(0.0, abs=1e-12)
    assert solution.coefficients[0] != pytest.approx(0.0, abs=1e-6)
    assert solution.nonzero_terms == 1
    assert solution.std_errors is None


def test_ols_rejects_a_rank_deficient_design() -> None:
    x1 = np.linspace(-1.0, 1.0, 12)
    design = np.column_stack([x1, x1])
    with pytest.raises(UnidentifiableRegressionError) as error:
        fit_linear("ols", design, 2.0 * x1, ["x1", "x1_dup"], {})
    assert error.value.code.value == "VALIDATION_ERROR"
    assert "not identifiable" in error.value.message


def test_ridge_fits_a_rank_deficient_design_and_says_so() -> None:
    x1 = np.linspace(-1.0, 1.0, 12)
    design = np.column_stack([x1, x1])
    solution = fit_linear(
        "ridge", design, 2.0 * x1, ["x1", "x1_dup"], {"alpha": 1.0}
    )
    assert np.all(np.isfinite(solution.coefficients))
    assert any("rank" in message for message in solution.warnings)
    assert all(math.isinf(value) for value in solution.vif.values())


def test_engine_multicollinearity_is_reported_not_hidden() -> None:
    formulations = [
        {"a": value, "a2": value} for value in (0.0, 2.0, 4.0, 6.0, 8.0, 10.0)
    ]
    dataset = build_dataset(
        factors=[ContinuousFactor("a", 0, 10), ContinuousFactor("a2", 0, 10)],
        responses=[SyntheticResponse("y", lambda values: 1.0 + 3.0 * values["a"])],
        formulations=formulations,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    with pytest.raises(UnidentifiableRegressionError):
        engine.fit_model(
            PROJECT,
            FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]]),
        )
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge",
            response_ids=[dataset.response_ids["y"]],
            hyperparameters={"alpha": 1.0},
        ),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    assert any("다중공선성" in message or "rank" in message for message in diagnostics["warnings"])
    assert diagnostics["multicollinearity"]["complete_collinearity"] is True


def test_unknown_hyperparameter_and_algorithm_are_rejected(linear_dataset) -> None:
    engine = RegressionEngine(StaticDatasetSource(linear_dataset.bundle))
    response_id = linear_dataset.response_ids["viscosity"]
    with pytest.raises(ValidationError, match="does not accept hyperparameters"):
        engine.fit_model(
            PROJECT,
            FitModelRequest(
                algorithm="ols", response_ids=[response_id], hyperparameters={"alpha": 1.0}
            ),
        )
    with pytest.raises(ValidationError, match="unsupported algorithm"):
        resolve_algorithm("elastic_net")
    with pytest.raises(ValidationError):
        resolve_hyperparameters("ridge", {"alpha": -1.0})
    with pytest.raises(ValidationError):
        resolve_hyperparameters("lasso", {"alpha": 0.0})
    with pytest.raises(ValidationError):
        resolve_hyperparameters("ols", {"constraints": {"sum_100_correction": "clip"}})


def test_too_little_data_is_an_explicit_error() -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("a", 0, 1, steps=2)],
        responses=[SyntheticResponse("y", lambda values: values["a"])],
        n_formulations=2,
    )
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    with pytest.raises(InsufficientDataError) as error:
        engine.fit_model(
            PROJECT,
            FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]]),
        )
    assert error.value.code.value == "INSUFFICIENT_DATA"
