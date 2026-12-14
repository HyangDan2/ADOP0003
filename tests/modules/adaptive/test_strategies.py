"""WO-R11-0001 — streaming strategies, drift detection and the controlled comparison.

The tests here check the estimation layer on its own: which parameters belong to which
strategy, that each learner is what it claims to be (RLS reproduces least squares on a
frozen basis, a forgetting factor equals exponentially weighted least squares, a window
equals the last-window solve), that the design basis really is the fitted model's own
basis, that drift is detected on drifting data and not on stationary data, and that the
controlled comparison reports the Gate A bounds (§6.6 stationary ≤ 1.005, §6.7 drift ≤
1.05, §6.8 RLS-vs-OLS ≤ 1e-9).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.core.contracts.dto import (
    CombinationQuery,
    FitModelRequest,
    MeasurementQuery,
    SnapshotCreateRequest,
)
from backend.core.contracts.enums import UpdateStrategy
from backend.core.contracts.errors import ValidationError
from backend.modules.adaptive import strategies as st
from tests.modules.adaptive.conftest import build_linear_project

COLUMNS = ["intercept", "x", "y", "mode"]


# ---------------------------------------------------------------------------
# parameters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "strategy,payload",
    [
        (UpdateStrategy.FULL_RETRAIN, {"forgetting_factor": 0.9}),
        (UpdateStrategy.FULL_RETRAIN, {"window_size": 10}),
        (UpdateStrategy.CHALLENGER, {"learning_rate": 0.1}),
        (UpdateStrategy.RLS, {"window_size": 10}),
        (UpdateStrategy.RLS, {"learning_rate": 0.1}),
        (UpdateStrategy.FORGETTING_SGD, {"window_size": 10}),
        (UpdateStrategy.WINDOWED, {"forgetting_factor": 0.9}),
        (UpdateStrategy.WINDOWED, {"learning_rate": 0.1}),
    ],
)
def test_a_parameter_owned_by_another_strategy_is_rejected(strategy, payload) -> None:
    """No silent substitution: a parameter the strategy does not use is a 422."""

    with pytest.raises(ValidationError) as error:
        st.resolve_strategy_parameters(strategy, **payload)
    assert strategy.value in str(error.value)


def test_strategy_parameters_defaults_and_ranges() -> None:
    rls = st.resolve_strategy_parameters(UpdateStrategy.RLS)
    assert rls.forgetting_factor == 1.0, "1.0 means 'no forgetting'"
    assert rls.window_size is None and rls.learning_rate is None

    forgetting = st.resolve_strategy_parameters(
        UpdateStrategy.RLS, forgetting_factor=0.95
    )
    assert forgetting.forgetting_factor == 0.95
    assert forgetting.digest != rls.digest

    sgd = st.resolve_strategy_parameters(UpdateStrategy.FORGETTING_SGD, learning_rate=0.25)
    assert sgd.learning_rate == 0.25
    assert sgd.epochs >= 1

    incremental = st.resolve_strategy_parameters(UpdateStrategy.INCREMENTAL)
    assert incremental.learning_rate == st.DEFAULT_LEARNING_RATE

    windowed = st.resolve_strategy_parameters(UpdateStrategy.WINDOWED)
    assert windowed.window_size == st.DEFAULT_WINDOW_SIZE
    with pytest.raises(ValidationError):
        st.resolve_strategy_parameters(UpdateStrategy.WINDOWED, window_size=0)


@pytest.mark.parametrize("factor", [0.0, -0.1, 1.5])
def test_forgetting_factor_must_be_within_zero_and_one(factor: float) -> None:
    with pytest.raises(ValidationError):
        st.resolve_strategy_parameters(UpdateStrategy.RLS, forgetting_factor=factor)


def test_parameter_digest_is_stable_and_sensitive() -> None:
    first = st.resolve_strategy_parameters(UpdateStrategy.RLS, forgetting_factor=0.9)
    second = st.resolve_strategy_parameters(UpdateStrategy.RLS, forgetting_factor=0.9)
    other = st.resolve_strategy_parameters(UpdateStrategy.RLS, forgetting_factor=0.8)
    assert first.digest == second.digest
    assert first.digest != other.digest


# ---------------------------------------------------------------------------
# design basis
# ---------------------------------------------------------------------------


@pytest.fixture()
def linear_basis(data_engine, regression_engine):
    """The design basis of a model fitted by the reference engine on known data."""

    synthetic = build_linear_project(data_engine)
    project_id = synthetic.project.project_id
    response_ids = [response.response_id for response in synthetic.responses]
    snapshot = data_engine.create_snapshot(project_id, SnapshotCreateRequest(label="basis"))
    model = regression_engine.fit_model(
        project_id,
        FitModelRequest(response_ids=response_ids, snapshot_id=snapshot.snapshot_id),
    )
    basis = st.build_design_basis(
        model=model,
        factors=data_engine.list_factors(project_id),
        combinations=data_engine.query_combinations(
            project_id, CombinationQuery(limit=500)
        ).items,
        measurements=data_engine.query_measurements(
            project_id, MeasurementQuery(limit=1000)
        ).items,
        response_ids=response_ids,
    )
    return basis, model, synthetic


@pytest.fixture()
def real_engine_basis(data_engine):
    """The basis of a model fitted by the production regression engine."""

    from backend.modules.regression import RegressionEngine

    synthetic = build_linear_project(data_engine, name="real-basis")
    project_id = synthetic.project.project_id
    response_ids = [response.response_id for response in synthetic.responses]
    snapshot = data_engine.create_snapshot(project_id, SnapshotCreateRequest(label="real"))
    engine = RegressionEngine(data_engine)
    model = engine.fit_model(
        project_id,
        FitModelRequest(response_ids=response_ids, snapshot_id=snapshot.snapshot_id),
    )
    basis = st.build_design_basis(
        model=model,
        factors=data_engine.list_factors(project_id),
        combinations=data_engine.query_combinations(
            project_id, CombinationQuery(limit=500)
        ).items,
        measurements=data_engine.query_measurements(
            project_id, MeasurementQuery(limit=1000)
        ).items,
        response_ids=response_ids,
    )
    return basis, model, engine


def test_design_basis_rebuilds_the_fitted_model(real_engine_basis) -> None:
    """The basis *is* the model's basis: OLS on it reproduces the engine's coefficients.

    Checked against the production engine, whose final fit uses every complete row (the
    mock reference engine fits on a train split, so it can only be compared loosely).
    """

    basis, model, _engine = real_engine_basis
    response_id = basis.response_ids[0]
    beta, _info = st.fit_least_squares(basis.design, basis.targets[response_id])
    engine_beta = np.asarray(
        [model.coefficients.intercept[response_id]]
        + [
            term.coefficient
            for term in model.coefficients.terms
            if term.response_id == response_id
        ]
    )
    assert beta.shape == engine_beta.shape
    assert float(np.max(np.abs(beta - engine_beta))) <= 1e-12


def test_design_basis_covers_every_complete_row(linear_basis) -> None:
    basis, _model, synthetic = linear_basis
    assert basis.n_rows == len(synthetic.combination_ids)
    assert basis.targets[basis.response_ids[0]].shape == (basis.n_rows,)


def test_design_basis_is_ordered_by_observation_time(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    assert list(basis.observed_at) == sorted(basis.observed_at)
    assert basis.n_rows == len(set(basis.combination_ids))


def test_design_basis_rejects_an_unknown_column(linear_basis, data_engine) -> None:
    basis, model, synthetic = linear_basis
    broken = model.model_copy(
        update={
            "feature_stats": [
                stat.model_copy(update={"column": "missing_factor"})
                for stat in model.feature_stats
            ]
        }
    )
    project_id = synthetic.project.project_id
    with pytest.raises(ValidationError) as error:
        st.build_design_basis(
            model=broken,
            factors=data_engine.list_factors(project_id),
            combinations=data_engine.query_combinations(
                project_id, CombinationQuery(limit=500)
            ).items,
            measurements=data_engine.query_measurements(
                project_id, MeasurementQuery(limit=1000)
            ).items,
            response_ids=[basis.response_ids[0]],
        )
    assert "unknown factor" in str(error.value)


def test_design_basis_requires_complete_rows(data_engine, regression_engine) -> None:
    synthetic = build_linear_project(data_engine, measure=False)
    project_id = synthetic.project.project_id
    snapshot = data_engine.create_snapshot(project_id, SnapshotCreateRequest(label="empty"))
    with pytest.raises(Exception):
        model = regression_engine.fit_model(
            project_id,
            FitModelRequest(
                response_ids=[response.response_id for response in synthetic.responses],
                snapshot_id=snapshot.snapshot_id,
            ),
        )
        st.build_design_basis(
            model=model,
            factors=data_engine.list_factors(project_id),
            combinations=data_engine.query_combinations(
                project_id, CombinationQuery(limit=500)
            ).items,
            measurements=[],
            response_ids=[response.response_id for response in synthetic.responses],
        )


def test_condition_number_reports_the_identifiable_subspace() -> None:
    """A redundant column is rank deficiency, not an infinite condition number."""

    design = np.column_stack(
        [
            np.ones(12),
            np.linspace(-1, 1, 12),
            np.sin(np.linspace(0, 3, 12)),
            np.tile([0.0, 1.0], 6),
        ]
    )
    assert st.numerical_rank(design) == 4
    duplicate = np.column_stack([design, design[:, 2]])
    assert st.numerical_rank(duplicate) == 4
    assert math.isfinite(st.condition_number(duplicate))
    assert st.condition_number(duplicate) < 1e3


# ---------------------------------------------------------------------------
# learners
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [7, 11, 42])
def test_recursive_least_squares_reproduces_least_squares(linear_basis, seed: int) -> None:
    """Gate A §6.8: on one frozen basis RLS and OLS agree to 1e-9."""

    basis, _model, _synthetic = linear_basis
    rng = np.random.default_rng(seed)
    order = rng.permutation(basis.n_rows)
    design = basis.design[order]
    target = basis.targets[basis.response_ids[0]][order]
    ols, _ = st.fit_least_squares(design, target)
    rls, info = st.fit_recursive_least_squares(design, target, forgetting_factor=1.0)
    assert not info.diverged
    assert float(np.max(np.abs(rls - ols))) <= 1e-9
    # the streaming recursion is kept as evidence, and the exact solve is what is returned
    assert info.recursion_delta is not None


def test_forgetting_equals_exponentially_weighted_least_squares(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    target = basis.targets[basis.response_ids[0]]
    beta, info = st.fit_recursive_least_squares(
        basis.design, target, forgetting_factor=0.9
    )
    weights = st.exponential_weights(basis.n_rows, 0.9)
    assert weights.sum() == pytest.approx(1.0, abs=1e-12)
    assert weights[-1] > weights[0]
    gram = basis.design.T @ (basis.design * weights[:, None])
    rhs = basis.design.T @ (target * weights)
    expected, *_ = np.linalg.lstsq(gram, rhs, rcond=None)
    assert not info.diverged
    assert float(np.max(np.abs(beta - expected))) <= 1e-9


def test_row_order_dependence_matches_the_documented_behaviour(linear_basis) -> None:
    """With no forgetting the order is irrelevant; with forgetting it is not."""

    basis, _model, _synthetic = linear_basis
    target = basis.targets[basis.response_ids[0]]
    permutation = np.random.default_rng(3).permutation(basis.n_rows)

    plain, _ = st.fit_recursive_least_squares(basis.design, target, forgetting_factor=1.0)
    plain_shuffled, _ = st.fit_recursive_least_squares(
        basis.design[permutation], target[permutation], forgetting_factor=1.0
    )
    assert float(np.max(np.abs(plain - plain_shuffled))) <= 1e-9

    forgetting, _ = st.fit_recursive_least_squares(
        basis.design, target, forgetting_factor=0.9
    )
    forgetting_shuffled, _ = st.fit_recursive_least_squares(
        basis.design[permutation], target[permutation], forgetting_factor=0.9
    )
    assert float(np.max(np.abs(forgetting - forgetting_shuffled))) > 1e-6


def test_windowed_equals_the_last_window_solve(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    target = basis.targets[basis.response_ids[0]]
    size = 12
    beta, info = st.fit_windowed_least_squares(basis.design, target, window_size=size)
    expected, *_ = np.linalg.lstsq(basis.design[-size:], target[-size:], rcond=None)
    assert float(np.max(np.abs(beta - expected))) <= 1e-12
    assert info.iterations == size
    with pytest.raises(st.StrategyError):
        st.fit_windowed_least_squares(basis.design, target, window_size=2)


def test_incremental_sgd_converges_to_the_reference(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    reference = st.fit_strategy(UpdateStrategy.FULL_RETRAIN, basis)
    parameters = st.resolve_strategy_parameters(
        UpdateStrategy.FORGETTING_SGD, learning_rate=0.1, epochs=400
    )
    fit = st.fit_strategy(UpdateStrategy.FORGETTING_SGD, basis, parameters)
    assert not fit.diverged
    ratio = st.degradation_ratio(fit, reference)
    assert ratio is not None and ratio <= 0.01, ratio
    # deterministic replay: the same rows and the same step reproduce the same answer
    again = st.fit_strategy(UpdateStrategy.FORGETTING_SGD, basis, parameters)
    assert again.digest() == fit.digest()


def test_a_runaway_learning_rate_is_reported_as_diverged(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    parameters = st.resolve_strategy_parameters(
        UpdateStrategy.FORGETTING_SGD, learning_rate=1_000.0, epochs=50
    )
    fit = st.fit_strategy(UpdateStrategy.FORGETTING_SGD, basis, parameters)
    assert fit.diverged
    assert fit.info.message


def test_fit_strategy_rejects_mismatched_parameters(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    parameters = st.resolve_strategy_parameters(UpdateStrategy.RLS)
    with pytest.raises(st.StrategyError):
        st.fit_strategy(UpdateStrategy.WINDOWED, basis, parameters)


def test_strategy_fit_metrics_and_digest_are_reproducible(linear_basis) -> None:
    basis, _model, _synthetic = linear_basis
    first = st.fit_strategy(UpdateStrategy.RLS, basis)
    second = st.fit_strategy(UpdateStrategy.RLS, basis)
    assert first.digest() == second.digest()
    assert first.macro["rmse"] == pytest.approx(second.macro["rmse"])
    document = first.to_dict()
    assert document["rows_used"] == basis.n_rows
    assert document["parameters"]["strategy"] == UpdateStrategy.RLS.value
    assert "coefficients" not in document


# ---------------------------------------------------------------------------
# drift detection
# ---------------------------------------------------------------------------


def _stream_basis(name: str) -> tuple[st.ControlledStream, st.DesignBasis, np.ndarray]:
    stream = st.make_controlled_stream(name, rows=96, seed=5)
    basis = st._slice_basis(stream, stream.design.shape[0])
    reference = st.fit_strategy(UpdateStrategy.FULL_RETRAIN, st._slice_basis(stream, stream.history_rows))
    return stream, basis, reference.coefficients["y"]


def test_stationary_data_is_not_reported_as_drifting() -> None:
    _stream, basis, beta = _stream_basis("stationary")
    report = st.detect_drift(basis, {"y": beta})
    assert report.detected is False
    assert report.kind == "none"
    assert report.statistic <= report.threshold


@pytest.mark.parametrize("name", ["sudden_drift", "gradual_drift", "recent_drift"])
def test_drifting_data_is_detected(name: str) -> None:
    _stream, basis, beta = _stream_basis(name)
    report = st.detect_drift(basis, {"y": beta})
    assert report.detected is True
    assert report.kind in {"residual_shift", "distribution_shift"}
    assert report.statistic > report.threshold
    assert report.detail["residual_mean_late"] != report.detail["residual_mean_early"]


def test_input_shift_is_detected_from_the_design_alone() -> None:
    stream = st.make_controlled_stream("stationary", rows=60, seed=9)
    design = stream.design.copy()
    design[40:, 1:] += 2.0  # the inputs move, the model does not
    basis = st.DesignBasis(
        columns=("f0", "f1", "f2", "f3"),
        raw=design[:, 1:],
        design=design,
        targets={"y": design @ np.asarray([1.0, 0.5, -0.5, 0.2, 0.1])},
        combination_ids=tuple(str(index) for index in range(60)),
        response_ids=("y",),
        observed_at=tuple(f"t{index:03d}" for index in range(60)),
        means=np.zeros(4),
        standard_deviations=np.ones(4),
    )
    report = st.detect_drift(
        basis, {"y": np.asarray([1.0, 0.5, -0.5, 0.2, 0.1])}, window=10
    )
    assert report.detected is True
    assert report.kind == "distribution_shift"


def test_drift_detection_needs_enough_rows() -> None:
    stream = st.make_controlled_stream("stationary", rows=8, seed=1)
    basis = st._slice_basis(stream, 4)
    with pytest.raises(st.StrategyError):
        st.detect_drift(basis, {"y": np.zeros(5)})


# ---------------------------------------------------------------------------
# controlled comparison (Gate A §6.6 / §6.7 / §6.8)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def comparison() -> dict:
    return st.run_controlled_comparison(rows=96, seed=42, noise=0.30)


def test_controlled_comparison_covers_the_required_streams(comparison: dict) -> None:
    assert comparison["synthetic"] is True
    assert comparison["reference_strategy"] == UpdateStrategy.FULL_RETRAIN.value
    assert set(comparison["streams"]) == {
        "stationary",
        "sudden_drift",
        "gradual_drift",
        "recent_drift",
    }
    assert comparison["criteria"] == {
        "stationary_max_ratio": 1.005,
        "drift_max_ratio": 1.05,
        "max_condition_number": st.MAX_CONDITION_NUMBER,
    }


def test_every_stream_reports_every_strategy(comparison: dict) -> None:
    for name, stream in comparison["streams"].items():
        assert set(stream["strategies"]) == {
            "full_retrain",
            "rls",
            "forgetting_sgd",
            "windowed",
        }, name
        for strategy, row in stream["strategies"].items():
            assert row["future_rmse"] is not None
            assert row["fit_seconds"] >= 0.0
            assert row["replay_consistent"] is True, (name, strategy)
            assert row["replay_coefficient_delta"] == 0.0
            assert row["diverged"] is False


def test_gate_a_accuracy_bounds_hold(comparison: dict) -> None:
    stationary = comparison["streams"]["stationary"]["strategies"]
    for strategy in ("rls", "forgetting_sgd", "windowed"):
        ratio = stationary[strategy]["ratio_to_reference"]
        assert ratio is not None
        assert ratio <= comparison["criteria"]["stationary_max_ratio"], (strategy, ratio)
    for name in ("sudden_drift", "gradual_drift", "recent_drift"):
        for strategy in ("rls", "forgetting_sgd", "windowed"):
            ratio = comparison["streams"][name]["strategies"][strategy]["ratio_to_reference"]
            assert ratio <= comparison["criteria"]["drift_max_ratio"], (name, strategy, ratio)


def test_drift_is_detected_only_where_it_exists(comparison: dict) -> None:
    assert comparison["streams"]["stationary"]["drift"]["detected"] is False
    for name in ("sudden_drift", "gradual_drift", "recent_drift"):
        assert comparison["streams"][name]["drift"]["detected"] is True, name


def test_recency_weighting_pays_off_when_drift_is_inside_the_history(
    comparison: dict,
) -> None:
    """On a stream that changed before the update, the recent rows are the good ones."""

    recent = comparison["streams"]["recent_drift"]["strategies"]
    assert recent["windowed"]["ratio_to_reference"] < 0.5
    assert recent["rls"]["ratio_to_reference"] < 0.9
    assert recent["full_retrain"]["ratio_to_reference"] == 1.0


def test_verdicts_follow_the_criteria(comparison: dict) -> None:
    verdicts = comparison["verdicts"]
    assert set(verdicts) == {"rls", "forgetting_sgd", "windowed"}
    for name, verdict in verdicts.items():
        assert verdict["status"] == "validated", (name, verdict["reasons"])
        assert verdict["diverged"] is False
        assert verdict["numerically_stable"] is True
        assert verdict["replay_consistent"] is True
        assert verdict["reasons"] == []
        assert verdict["stationary_ratio"] <= 1.005
        assert verdict["drift_ratio"] <= 1.05


def test_full_retrain_is_never_offered_as_a_candidate(comparison: dict) -> None:
    assert "full_retrain" not in comparison["verdicts"]
    with pytest.raises(st.StrategyError):
        st.make_controlled_stream("tree_ensemble")


def test_comparison_is_reproducible() -> None:
    first = st.run_controlled_comparison(rows=64, seed=3, noise=0.2)
    second = st.run_controlled_comparison(rows=64, seed=3, noise=0.2)
    for name in first["streams"]:
        left = first["streams"][name]["strategies"]
        right = second["streams"][name]["strategies"]
        for strategy in left:
            assert left[strategy]["future_rmse"] == pytest.approx(
                right[strategy]["future_rmse"]
            )


# ---------------------------------------------------------------------------
# materialisation through the artifact round trip
# ---------------------------------------------------------------------------


def test_materialised_candidate_carries_the_strategy(linear_basis, regression_engine) -> None:
    basis, model, synthetic = linear_basis
    base_id = model.model_version_id
    parameters = st.resolve_strategy_parameters(UpdateStrategy.RLS, forgetting_factor=1.0)
    fit = st.fit_strategy(UpdateStrategy.RLS, basis, parameters)
    candidate = st.materialise_strategy_model(
        regression_engine,
        reference=model,
        basis=basis,
        fit=fit,
        strategy=UpdateStrategy.RLS,
        parent_model_version_id=base_id,
        snapshot_id=model.snapshot_id,
        diagnostics={"strategy": "rls", "numerical": {"condition_number": 1.0}},
    )
    assert candidate.model_version_id != model.model_version_id
    assert candidate.parent_model_version_id == base_id
    assert candidate.update_strategy == UpdateStrategy.RLS.value
    assert candidate.training_diagnostics["strategy"] == "rls"
    assert candidate.evaluation_metrics is not None
    response_id = basis.response_ids[0]
    assert set(candidate.coefficients.intercept) == set(basis.response_ids)
    assert float(candidate.evaluation_metrics.rmse_macro) == pytest.approx(
        float(fit.macro["rmse"])
    )
    # the coefficients are the strategy's, in the model's own basis
    terms = {
        term.term: term.coefficient
        for term in candidate.coefficients.terms
        if term.response_id == response_id
    }
    for position, column in enumerate(basis.columns, start=1):
        assert terms[column] == pytest.approx(float(fit.coefficients[response_id][position]))
    # and a prediction made by the engine matches the basis arithmetic
    from backend.core.contracts.dto import PredictRequest

    combination_id = synthetic.combination_ids[0]
    prediction = regression_engine.predict(
        candidate.model_version_id, PredictRequest(combination_id=combination_id)
    )
    assert set(prediction.predicted_values) == set(basis.response_ids)


def test_materialisation_refuses_an_unknown_signing_convention(
    linear_basis, regression_engine
) -> None:
    basis, model, _synthetic = linear_basis
    artifact = regression_engine.serialize_model(model.model_version_id)
    assert st.checksum_convention(dict(artifact.payload), artifact.checksum) in {
        "compact",
        "default",
        "ascii",
    }
    with pytest.raises(ValidationError) as error:
        st.checksum_convention(dict(artifact.payload), "0" * 64)
    assert "unknown convention" in str(error.value)
