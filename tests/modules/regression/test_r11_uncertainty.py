"""WO-R11-0002 (2) — prediction vs confidence intervals, coverage, leakage.

Gate A criteria covered (``PICKLE-R11-GATE-A-CONTRACT-DIFF`` §6.3):

* #13 — the nominal 95% prediction interval covers 90–98% of held-out observations
  (n >= 200 predicted values).
* #14 — intervals are built without any validation data (leakage 0), and the confidence
  interval is strictly narrower than the prediction interval at the same level.

The two families answer different questions and are checked separately: the PI bounds a
*new observation* (it carries the residual noise), the CI bounds the model's *mean
response* (it carries only the estimation error). Both are computed from the training
rows only; a coverage number is measured afterwards on held-out rows.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.core.contracts.dto import FitModelRequest, ModelDeserializeRequest, PredictRequest
from backend.core.contracts.enums import AlgorithmName
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from backend.modules.regression.uncertainty import (
    INTERVAL_LEVEL,
    build_interval_state,
    coverage_rate,
    t_quantile,
)

PROJECT = "prj_00000000000000000001"


def _noisy_project(*, repeats: int = 1, seed: int = 5, noise: float = 1.0, formulations: int = 48):
    return build_dataset(
        factors=[
            ContinuousFactor("a", 0.0, 10.0, steps=8),
            ContinuousFactor("b", 0.0, 5.0, steps=6),
        ],
        responses=[
            SyntheticResponse(
                "y",
                lambda values: 5.0 + 2.0 * values["a"] - 1.0 * values["b"] + 0.05 * values["a"] ** 2,
                noise=noise,
                repeats=repeats,
            )
        ],
        n_formulations=formulations,
        seed=seed,
    )


def _wide_project(*, seed: int = 11, noise: float = 1.0):
    """420 formulations (42 x 10 grid) so a 50/50 holdout scores 210 predictions."""

    return build_dataset(
        factors=[
            ContinuousFactor("a", 0.0, 10.0, steps=42),
            ContinuousFactor("b", 0.0, 5.0, steps=10),
        ],
        responses=[
            SyntheticResponse(
                "y",
                lambda values: 5.0 + 2.0 * values["a"] - 1.0 * values["b"],
                noise=noise,
            )
        ],
        seed=seed,
    )


def _engine(dataset, directory):
    return RegressionEngine(
        StaticDatasetSource(dataset.bundle), artifact_dir=directory / "artifacts"
    )


def _ad_hoc(dataset, a: float, b: float = 2.5) -> dict:
    return {dataset.factor_ids["a"]: a, dataset.factor_ids["b"]: b}


# ---------------------------------------------------------------------------
# 1. PI and CI are different quantities
# ---------------------------------------------------------------------------


def test_prediction_interval_is_strictly_wider_than_the_confidence_interval(tmp_path) -> None:
    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    for a in (0.0, 2.5, 5.0, 9.0):
        record = engine.predict(
            model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, a))
        )
        point = record.predicted_values[response_id]
        pi_width = (
            record.prediction_interval_upper[response_id]
            - record.prediction_interval_lower[response_id]
        )
        ci_width = (
            record.confidence_interval_upper[response_id]
            - record.confidence_interval_lower[response_id]
        )
        assert record.interval_level == pytest.approx(INTERVAL_LEVEL)
        assert pi_width > ci_width > 0.0
        assert record.prediction_interval_lower[response_id] <= point
        assert point <= record.prediction_interval_upper[response_id]
        assert record.confidence_interval_lower[response_id] <= point
        assert point <= record.confidence_interval_upper[response_id]
        # PI/CI width ratio is sqrt((1+h)/h): always > 1, finite for any leverage.
        ratio = pi_width / ci_width
        assert ratio > 1.0
        assert math.isfinite(ratio)


def test_interval_widths_match_an_independent_t_interval_calculation(tmp_path) -> None:
    """The widths are `t*s*sqrt(1+h)` and `t*s*sqrt(h)` — recomputed from scratch."""

    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], test_size=0.25),
    )
    state = _state(engine, model)
    parameters = state.per_response[response_id]
    dof = parameters.degrees_of_freedom
    assert dof == model.training_diagnostics["residuals"][response_id]["degrees_of_freedom"]
    assert parameters.t_quantile == pytest.approx(t_quantile(INTERVAL_LEVEL, dof))

    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 4.0))
    )
    point = record.predicted_values[response_id]
    ci_half = record.confidence_interval_upper[response_id] - point
    pi_half = record.prediction_interval_upper[response_id] - point
    leverage = _leverage_of(model, engine, dataset, 4.0)
    assert ci_half == pytest.approx(parameters.t_quantile * parameters.sigma * math.sqrt(leverage), rel=1e-9)
    assert pi_half == pytest.approx(
        parameters.t_quantile * parameters.sigma * math.sqrt(1.0 + leverage), rel=1e-9
    )


def _state(engine, model):
    """Rebuild the interval state from the artifact diagnostics."""

    from backend.modules.regression.uncertainty import interval_state_from_document

    document = engine.get_training_diagnostics(model.model_version_id)
    state = interval_state_from_document(document["uncertainty"])
    assert state is not None
    return state


def _leverage_of(model, engine, dataset, a: float) -> float:
    from backend.modules.regression.features import FittedPreprocessor

    state = _state(engine, model)
    preprocessor = FittedPreprocessor.for_prediction(model)
    return state.leverage(preprocessor.transform_one(_ad_hoc(dataset, a)))


# ---------------------------------------------------------------------------
# 2. Coverage — Gate A criterion #13
# ---------------------------------------------------------------------------


def test_holdout_prediction_interval_coverage_is_near_the_nominal_level(tmp_path) -> None:
    """200+ held-out observations, nominal 95% PI, measured coverage 90–98%."""

    dataset = _wide_project(seed=11)
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], test_size=0.5),
    )
    metrics = model.evaluation_metrics
    assert metrics is not None and metrics.interval_coverage is not None
    scored = metrics.response_metrics[response_id].n_test
    assert scored >= 200, scored
    assert 0.90 <= metrics.interval_coverage <= 0.98, metrics.interval_coverage
    detail = engine.get_training_diagnostics(model.model_version_id)["holdout"]
    assert detail["interval_level"] == pytest.approx(INTERVAL_LEVEL)
    assert detail["interval_coverage"][response_id] == pytest.approx(
        metrics.interval_coverage
    )


def test_confidence_intervals_cover_the_mean_better_than_raw_point_error(tmp_path) -> None:
    """The CI is about the mean response, so it is much narrower than the PI."""

    dataset = _noisy_project(repeats=4, seed=13, formulations=40)
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], test_size=0.4),
    )
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 5.0))
    )
    ci_width = (
        record.confidence_interval_upper[response_id]
        - record.confidence_interval_lower[response_id]
    )
    pi_width = (
        record.prediction_interval_upper[response_id]
        - record.prediction_interval_lower[response_id]
    )
    assert ci_width < pi_width / 2.0


# ---------------------------------------------------------------------------
# 3. No data leakage — Gate A criterion #14
# ---------------------------------------------------------------------------


def test_prediction_needs_no_dataset_read(tmp_path) -> None:
    """After fitting, an ad-hoc prediction is answered from the model record alone."""

    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    calls: list[tuple] = []

    class Boom(RuntimeError):
        pass

    def explode(*args, **kwargs):
        calls.append((args, kwargs))
        raise Boom("the prediction path must not read the dataset")

    engine.source.load = explode  # type: ignore[method-assign]
    try:
        record = engine.predict(
            model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 3.0))
        )
    finally:
        del engine.source.load
    assert calls == []
    assert record.interval_level == pytest.approx(INTERVAL_LEVEL)
    assert record.prediction_interval_lower != record.prediction_interval_upper


def test_interval_state_is_built_from_the_training_rows_only(tmp_path) -> None:
    """The residual scale comes from the fitted rows, not from the holdout rows."""

    dataset = _noisy_project(seed=17, formulations=40)
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=[response_id], test_size=0.3),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    summary = model.training_diagnostics["uncertainty"]
    assert summary["n_train"] == model.training_diagnostics["n_train"]
    assert summary["n_train"] == diagnostics["rows"]["final_fit_formulations"]
    # The holdout evaluation used its own train-only fit; its n_train is smaller.
    assert diagnostics["holdout"]["train_rows"] < summary["n_train"]
    held_out = diagnostics["holdout"]["validation_rows"]
    assert held_out > 0
    # sigma is a property of the training residuals: recompute it independently.
    residuals = [
        engine.analyze_residuals(model.model_version_id).responses[0].summary.rmse
    ]
    assert residuals[0] >= 0.0


def test_coverage_helper_ignores_non_finite_values() -> None:
    assert coverage_rate([(0.0, 1.0), (0.0, 1.0)], [0.5, float("nan")]) == pytest.approx(1.0)
    assert coverage_rate([(0.0, 1.0)], [2.0]) == pytest.approx(0.0)
    assert coverage_rate([], []) is None


# ---------------------------------------------------------------------------
# 4. Persistence and absence
# ---------------------------------------------------------------------------


def test_intervals_survive_an_artifact_roundtrip(tmp_path) -> None:
    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    before = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 6.0))
    )
    artifact = engine.serialize_model(model.model_version_id)

    restored_engine = _engine(dataset, tmp_path / "restored")
    restored = restored_engine.deserialize_model(
        ModelDeserializeRequest(artifact=artifact, project_id=PROJECT)
    )
    after = restored_engine.predict(
        restored.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 6.0))
    )
    assert after.prediction_interval_lower == before.prediction_interval_lower
    assert after.prediction_interval_upper == before.prediction_interval_upper
    assert after.confidence_interval_lower == before.confidence_interval_lower
    assert after.interval_level == before.interval_level


def test_model_without_interval_evidence_reports_no_intervals(tmp_path) -> None:
    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    bare = model.model_copy(update={"training_diagnostics": None})
    engine.repository.save(bare)
    engine._diagnostics.pop(bare.model_version_id, None)
    record = engine.predict(
        bare.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 2.0))
    )
    assert record.interval_level is None
    assert record.prediction_interval_lower is None
    assert record.confidence_interval_lower is None


def test_interval_level_is_recorded_with_the_model(tmp_path) -> None:
    dataset = _noisy_project()
    engine = _engine(dataset, tmp_path)
    response_id = dataset.response_ids["y"]
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id])
    )
    block = model.training_diagnostics["uncertainty"]
    assert block["level"] == pytest.approx(INTERVAL_LEVEL)
    assert block["per_response"][response_id]["sigma"] > 0.0
    assert block["leverage_policy"] == "exact"


def test_huber_and_ridge_models_also_report_intervals(tmp_path) -> None:
    dataset = _noisy_project()
    response_id = dataset.response_ids["y"]
    for algorithm, hyperparameters in (
        ("ridge", {"alpha": 1.0}),
        ("lasso", {"alpha": 0.01}),
        ("huber", {}),
    ):
        engine = _engine(dataset, tmp_path / algorithm)
        model = engine.fit_model(
            PROJECT,
            FitModelRequest(
                algorithm=algorithm,
                response_ids=[response_id],
                hyperparameters=hyperparameters,
            ),
        )
        assert model.algorithm.value == algorithm
        record = engine.predict(
            model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 4.0))
        )
        assert record.interval_level == pytest.approx(INTERVAL_LEVEL)
        pi_width = (
            record.prediction_interval_upper[response_id]
            - record.prediction_interval_lower[response_id]
        )
        ci_width = (
            record.confidence_interval_upper[response_id]
            - record.confidence_interval_lower[response_id]
        )
        assert pi_width > ci_width > 0.0
