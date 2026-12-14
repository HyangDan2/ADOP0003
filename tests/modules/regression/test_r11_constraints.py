"""WO-R11-0002 (1) — configurable constraint enforcement and constraint-aware validation.

The Gate A criteria covered here (``PICKLE-R11-GATE-A-CONTRACT-DIFF`` §6.3):

* #11 — ``sum_100_group`` predictions sum to 100 with ``|Σ - 100| <= 1e-6`` and
  ``nonnegative``/``bounded``/``percentage_0_100`` predictions violate no bound.
* #12 — missing, zero and invalid constraint inputs each produce a defined
  error/warning/token; nothing passes silently.

Everything is synthetic and offline. The unconstrained (``report``) behaviour and the
OLS/Ridge/Lasso baselines must stay exactly as they were.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.core.contracts.dto import EvaluateModelRequest, FitModelRequest, PredictRequest
from backend.core.contracts.enums import ConstraintType
from backend.core.contracts.errors import ValidationError
from backend.modules.regression import (
    CategoricalFactor,
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from backend.modules.regression.constraints import (
    ConstraintPolicy,
    bounded_simplex_projection,
    check_constraints,
    project_constraints,
)

PROJECT = "prj_00000000000000000001"


# ---------------------------------------------------------------------------
# fixtures: one design exercising every constraint family
# ---------------------------------------------------------------------------


def _mixed_project(*, noise: float = 0.0, seed: int = 4):
    """nonnegative, bounded, percentage, sum-100 group (2 members) + unconstrained."""

    return build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 10.0, steps=6),
            ContinuousFactor("x2", 0.5, 3.0, steps=3),
            CategoricalFactor("cat", ("A", "B")),
        ],
        responses=[
            SyntheticResponse(
                "viscosity",
                lambda values: 950.0 + 90.0 * values["x1"] + 40.0 * values["x2"],
                constraint_type=ConstraintType.CONTINUOUS,
                min_value=0.0,
                noise=noise,
            ),
            SyntheticResponse(
                "adhesion",
                lambda values: 2.4 + 0.45 * values["x1"],
                constraint_type=ConstraintType.BOUNDED,
                min_value=0.0,
                max_value=5.0,
                noise=noise,
            ),
            SyntheticResponse(
                "haze",
                lambda values: 20.0 + 9.0 * values["x1"],
                constraint_type=ConstraintType.PERCENTAGE_0_100,
                noise=noise,
            ),
            SyntheticResponse(
                "organic_phase",
                lambda values: 40.0 + 6.0 * values["x1"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
                noise=noise,
            ),
            SyntheticResponse(
                "inorganic_phase",
                lambda values: 45.0 - 4.0 * values["x1"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
                noise=noise,
            ),
            SyntheticResponse(
                "cost_index",
                lambda values: 4000.0 - 120.0 * values["x1"] + 90.0 * values["x2"],
                noise=noise,
            ),
        ],
        seed=seed,
        n_formulations=36,
    )


def _engine(dataset, directory):
    return RegressionEngine(
        StaticDatasetSource(dataset.bundle), artifact_dir=directory / "artifacts"
    )


def _fit(engine, dataset, *, algorithm: str = "ols", constraints=None, responses=None):
    request = FitModelRequest(
        algorithm=algorithm,
        response_ids=responses or list(dataset.response_ids.values()),
        hyperparameters={"constraints": constraints} if constraints else {},
    )
    return engine.fit_model(PROJECT, request)


def _ad_hoc(dataset, x1: float, x2: float = 1.5, cat: str = "A") -> dict:
    return {
        dataset.factor_ids["x1"]: x1,
        dataset.factor_ids["x2"]: x2,
        dataset.factor_ids["cat"]: dataset.level_ids["cat"][cat],
    }


def _sum100_entries(dataset, tmp_path):
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset)
    return [
        entry
        for entry in model.response_schema
        if entry.constraint_type is ConstraintType.SUM_100_GROUP
    ]


# ---------------------------------------------------------------------------
# 1. The unconstrained baseline is untouched
# ---------------------------------------------------------------------------


def test_report_policy_leaves_predictions_unconstrained(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"sum_100_correction": "report"})
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 10.0))
    )
    organic = dataset.response_ids["organic_phase"]
    inorganic = dataset.response_ids["inorganic_phase"]
    # The raw model values are delivered (the truth sums to 101 at x1=10 by design).
    assert record.predicted_values[organic] == pytest.approx(100.0, abs=1e-8)
    assert record.predicted_values[inorganic] == pytest.approx(5.0, abs=1e-8)
    assert record.constraint_applied is None
    assert any(
        violation.constraint_type is ConstraintType.SUM_100_GROUP
        for violation in record.constraint_violation
    )
    assert record.prediction_interval_lower is not None


def test_report_policy_still_surfaces_every_violation(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset)
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 10.0))
    )
    kinds = {violation.constraint_type for violation in record.constraint_violation}
    assert ConstraintType.BOUNDED in kinds
    assert ConstraintType.PERCENTAGE_0_100 in kinds
    assert ConstraintType.SUM_100_GROUP in kinds


def test_ols_ridge_lasso_baselines_are_unchanged_by_the_new_defaults(tmp_path) -> None:
    """Default fit/predict still reproduces the plain linear model exactly."""

    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    cost = dataset.response_ids["cost_index"]
    for algorithm, hyperparameters in (
        ("ols", {}),
        ("ridge", {"alpha": 2.0}),
        ("lasso", {"alpha": 0.01}),
    ):
        model = engine.fit_model(
            PROJECT,
            FitModelRequest(
                algorithm=algorithm,
                response_ids=[cost],
                hyperparameters=hyperparameters,
            ),
        )
        if algorithm == "ols":
            raw = engine.get_coefficient_analysis(model.model_version_id).responses[0]
            slope_x1 = next(entry.raw for entry in raw.entries if entry.term == "x1")
            assert slope_x1 == pytest.approx(-120.0, abs=1e-8)
            assert raw.intercept_raw == pytest.approx(4000.0, abs=1e-8)
        record = engine.predict(
            model.model_version_id,
            PredictRequest(factor_values=_ad_hoc(dataset, 4.0)),
        )
        expected = 4000.0 - 120.0 * 4.0 + 90.0 * 1.5
        if algorithm == "ols":
            assert record.predicted_values[cost] == pytest.approx(expected, abs=1e-6)
        else:
            # Regularization shrinks the coefficients; the point is that the default
            # constraint policy leaves the prediction exactly as the algorithm made it.
            assert record.predicted_values[cost] == pytest.approx(expected, rel=0.02)
        assert record.constraint_applied is None


# ---------------------------------------------------------------------------
# 2. sum_100_group — Gate A criterion #11
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("x1", [0.0, 1.5, 4.0, 7.25, 10.0])
def test_bounded_sum_100_hits_the_exact_sum_and_stays_inside_the_bounds(tmp_path, x1) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(
        engine, dataset, constraints={"sum_100_correction": "bounded", "bounds": "clip"}
    )
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, x1))
    )
    organic = dataset.response_ids["organic_phase"]
    inorganic = dataset.response_ids["inorganic_phase"]
    total = record.predicted_values[organic] + record.predicted_values[inorganic]
    assert abs(total - 100.0) <= 1e-6, total
    for response_id in (organic, inorganic):
        assert 0.0 <= record.predicted_values[response_id] <= 100.0
    assert record.constraint_violation == []
    assert record.constraint_applied[organic] == "sum_100_bounded"
    assert record.constraint_applied[inorganic] == "sum_100_bounded"


def test_bounded_sum_100_handles_negative_predictions_by_clipping(tmp_path) -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "a",
                lambda values: 120.0 + 2.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="g",
            ),
            SyntheticResponse(
                "b",
                lambda values: -20.0 - 2.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="g",
            ),
        ],
        n_formulations=6,
    )
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"sum_100_correction": "bounded"})
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values={dataset.factor_ids["x"]: 10.0})
    )
    assert list(record.predicted_values.values()) == pytest.approx([100.0, 0.0], abs=1e-9)
    assert record.constraint_violation == []


def test_proportional_policy_is_still_available_and_audited(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"sum_100_correction": "proportional"})
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 10.0))
    )
    organic = dataset.response_ids["organic_phase"]
    inorganic = dataset.response_ids["inorganic_phase"]
    assert record.predicted_values[organic] + record.predicted_values[inorganic] == pytest.approx(
        100.0, abs=1e-9
    )
    assert record.constraint_applied == {
        organic: "sum_100_proportional",
        inorganic: "sum_100_proportional",
    }
    explanation = engine.explain_prediction(record.prediction_id)
    assert explanation.adjustments
    assert explanation.group_sums["cured"] == pytest.approx(100.0, abs=1e-9)


@pytest.mark.parametrize("seed", range(6))
def test_bounded_simplex_projection_is_exact_and_feasible(seed: int) -> None:
    rng = np.random.default_rng(seed)
    members = int(rng.integers(1, 6))
    values = [float(value) for value in rng.uniform(-60.0, 220.0, size=members)]
    projected = bounded_simplex_projection(values, [0.0] * members, [100.0] * members)
    assert projected is not None
    assert abs(sum(projected) - 100.0) <= 1e-9
    assert all(0.0 <= value <= 100.0 for value in projected)


def test_bounded_projection_reports_infeasible_bounds_instead_of_guessing() -> None:
    # Two members capped at 40 can never sum to 100.
    assert bounded_simplex_projection([10.0, 10.0], [0.0, 0.0], [40.0, 40.0]) is None


def test_unbounded_group_members_are_projected_onto_the_sum_plane() -> None:
    projected = bounded_simplex_projection(
        [10.0, 20.0, 30.0], [-math.inf] * 3, [math.inf] * 3
    )
    assert projected is not None
    assert sum(projected) == pytest.approx(100.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 3. nonnegative / bounded / percentage_0_100 bounds
# ---------------------------------------------------------------------------


def test_bounds_clip_respects_every_declared_bound(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"bounds": "clip"})
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 10.0))
    )
    adhesion = dataset.response_ids["adhesion"]
    haze = dataset.response_ids["haze"]
    viscosity = dataset.response_ids["viscosity"]
    assert record.predicted_values[adhesion] == pytest.approx(5.0, abs=1e-12)
    assert record.predicted_values[haze] == pytest.approx(100.0, abs=1e-12)
    assert record.predicted_values[viscosity] >= 0.0
    assert record.constraint_applied[adhesion] == "bounds_clip"
    assert record.constraint_applied[haze] == "percentage_clip"
    # Bounds are respected; the group sum is *not* part of this policy, so its
    # violation is still reported (nothing is silently fixed).
    assert not [
        violation
        for violation in record.constraint_violation
        if violation.constraint_type is not ConstraintType.SUM_100_GROUP
    ]


def test_nonnegative_clip_token_for_a_min_only_response(tmp_path) -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "shrink",
                lambda values: -5.0 + 3.0 * values["x"],
                constraint_type=ConstraintType.CONTINUOUS,
                min_value=0.0,
            )
        ],
        n_formulations=6,
    )
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"bounds": "clip"})
    response_id = dataset.response_ids["shrink"]
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values={dataset.factor_ids["x"]: 0.0})
    )
    assert record.predicted_values[response_id] == pytest.approx(0.0, abs=1e-12)
    assert record.constraint_applied == {response_id: "nonnegative_clip"}
    assert record.constraint_violation == []


def test_unconstrained_response_is_never_modified_by_enforcement(tmp_path) -> None:
    dataset = _mixed_project()
    engine_strict = _engine(dataset, tmp_path / "strict")
    engine_plain = _engine(dataset, tmp_path / "plain")
    strict = _fit(
        engine_strict,
        dataset,
        constraints={"sum_100_correction": "bounded", "bounds": "clip"},
    )
    plain = _fit(engine_plain, dataset)
    cost = dataset.response_ids["cost_index"]
    first = engine_strict.predict(
        strict.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 3.0))
    )
    second = engine_plain.predict(
        plain.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 3.0))
    )
    assert first.predicted_values[cost] == pytest.approx(
        second.predicted_values[cost], abs=1e-12
    )


# ---------------------------------------------------------------------------
# 4. missing / zero / invalid constraint inputs — Gate A criterion #12
# ---------------------------------------------------------------------------


def test_zero_group_total_is_reported_not_silently_scaled(tmp_path) -> None:
    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "a",
                lambda values: 0.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="g",
            ),
            SyntheticResponse(
                "b",
                lambda values: 0.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="g",
            ),
        ],
        n_formulations=6,
    )
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"sum_100_correction": "proportional"})
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values={dataset.factor_ids["x"]: 5.0})
    )
    assert set(record.constraint_applied.values()) == {"sum_100_zero_total"}
    assert any(
        violation.constraint_type is ConstraintType.SUM_100_GROUP
        for violation in record.constraint_violation
    )


def test_partial_group_request_is_flagged_not_summed(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    organic = dataset.response_ids["organic_phase"]
    model = _fit(
        engine, dataset, constraints={"sum_100_correction": "bounded"}, responses=[organic]
    )
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 4.0))
    )
    assert record.constraint_applied == {organic: "sum_100_incomplete_group"}
    # The model covers one member of a two-member group: the sum check stays visible.
    assert any(
        violation.constraint_type is ConstraintType.SUM_100_GROUP
        for violation in record.constraint_violation
    )


def test_non_finite_group_member_is_reported(tmp_path) -> None:
    dataset = _mixed_project()
    entries = _sum100_entries(dataset, tmp_path)
    values = {entries[0].response_id: 40.0, entries[1].response_id: float("nan")}
    violations = check_constraints(entries, values)
    assert any(
        violation.constraint_type is ConstraintType.SUM_100_GROUP
        for violation in violations
    )
    assert any("non-finite" in violation.message for violation in violations)


def test_missing_factor_input_is_a_defined_error(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset)
    factor_values = _ad_hoc(dataset, 1.0)
    factor_values.pop(dataset.factor_ids["x2"])
    with pytest.raises(ValidationError):
        engine.predict(model.model_version_id, PredictRequest(factor_values=factor_values))


def test_projection_reports_that_it_could_not_project(tmp_path) -> None:
    dataset = _mixed_project()
    entries = _sum100_entries(dataset, tmp_path)
    outcome = project_constraints(
        entries,
        {entries[0].response_id: 0.0, entries[1].response_id: 0.0},
        ConstraintPolicy(sum_100_correction="proportional"),
    )
    assert set(outcome.applied.values()) == {"sum_100_zero_total"}
    assert outcome.notes


# ---------------------------------------------------------------------------
# 5. constraint-aware validation metrics (EvaluationMetrics fields)
# ---------------------------------------------------------------------------


def test_constraint_violation_rate_is_measured_on_evaluation(tmp_path) -> None:
    dataset = _mixed_project()
    loose = _engine(dataset, tmp_path / "loose")
    strict = _engine(dataset, tmp_path / "strict")
    plain_model = _fit(loose, dataset)
    strict_model = _fit(
        strict,
        dataset,
        constraints={"sum_100_correction": "bounded", "bounds": "clip"},
    )
    plain_report = loose.evaluate_model(plain_model.model_version_id, EvaluateModelRequest())
    strict_report = strict.evaluate_model(strict_model.model_version_id, EvaluateModelRequest())
    assert plain_report.constraint_violation_rate > 0.0
    assert strict_report.constraint_violation_rate == 0.0
    assert plain_report.metrics.constraint_violation_rate == pytest.approx(
        plain_report.constraint_violation_rate
    )


def test_fit_records_the_constraint_policy_with_the_model(tmp_path) -> None:
    dataset = _mixed_project()
    engine = _engine(dataset, tmp_path)
    model = _fit(engine, dataset, constraints={"sum_100_correction": "bounded"})
    assert model.hyperparameters["constraints"] == {"sum_100_correction": "bounded"}
    assert model.training_diagnostics["constraints"]["sum_100_correction"] == "bounded"
    replay = engine.predict(
        model.model_version_id, PredictRequest(factor_values=_ad_hoc(dataset, 10.0))
    )
    organic = dataset.response_ids["organic_phase"]
    inorganic = dataset.response_ids["inorganic_phase"]
    assert replay.predicted_values[organic] + replay.predicted_values[inorganic] == pytest.approx(
        100.0, abs=1e-9
    )
