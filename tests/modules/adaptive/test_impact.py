"""A04 combination impact: deltas, actual values, residuals, violations, scope."""

from __future__ import annotations

import math

import pytest

from backend.core.contracts.dto import UpdateRequest
from backend.core.contracts.errors import NotFoundError
from backend.modules.adaptive import AdaptiveLearningEngine, PromotionPolicy

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def _impact_for(engine: AdaptiveLearningEngine, **payload):
    job = engine.request_update(PROJECT, UpdateRequest(**payload))
    finished = engine.train_candidate(job.job_id)
    return finished, engine.get_update_impact(finished.candidate_model_id)


def test_impact_rows_recompute_from_the_stored_snapshots(engine: AdaptiveLearningEngine) -> None:
    finished, impact = _impact_for(engine, auto_promote=False)
    base_snapshot = engine.get_prediction_snapshot(impact["base_prediction_snapshot_id"])
    candidate_snapshot = engine.get_prediction_snapshot(impact["candidate_prediction_snapshot_id"])
    assert base_snapshot["model_version_id"] == MODEL_V1
    assert candidate_snapshot["model_version_id"] == finished.candidate_model_id
    assert impact["rows"]
    for row in impact["rows"]:
        combination_id = row["combination_id"]
        response_id = row["response_id"]
        previous = base_snapshot["predictions"][combination_id][response_id]
        updated = candidate_snapshot["predictions"][combination_id][response_id]
        assert row["previous_prediction"] == pytest.approx(previous, abs=1e-12)
        assert row["updated_prediction"] == pytest.approx(updated, abs=1e-12)
        assert row["absolute_delta"] == pytest.approx(updated - previous, abs=1e-12)
        if abs(previous) > 1e-12:
            assert row["relative_delta"] == pytest.approx(
                (updated - previous) / abs(previous), abs=1e-9
            )


def test_actual_values_and_predictions_stay_separate(engine: AdaptiveLearningEngine, parts) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import MeasurementQuery

    data, _ = parts
    finished, impact = _impact_for(engine, auto_promote=False)
    actual_by_pair = {
        (measurement.combination_id, measurement.response_id): measurement.effective_value
        for measurement in data.query_measurements(PROJECT, MeasurementQuery(limit=1000)).items
    }
    with_actual = 0
    without_actual = 0
    for row in impact["rows"]:
        key = (row["combination_id"], row["response_id"])
        actual = actual_by_pair.get(key)
        if actual is None:
            without_actual += 1
            assert row["actual_value"] is None
            assert row["previous_residual"] is None
            assert row["updated_residual"] is None
        else:
            with_actual += 1
            assert row["actual_value"] == pytest.approx(actual, abs=1e-12)
            assert row["previous_residual"] == pytest.approx(
                actual - row["previous_prediction"], abs=1e-12
            )
            assert row["updated_residual"] == pytest.approx(
                actual - row["updated_prediction"], abs=1e-12
            )
    assert with_actual > 0


def test_affected_count_and_max_change_match_the_rows(engine: AdaptiveLearningEngine) -> None:
    _, impact = _impact_for(engine, auto_promote=False)
    tolerance = impact["tolerance"]
    candidate_snapshot = engine.get_prediction_snapshot(impact["candidate_prediction_snapshot_id"])
    base_snapshot = engine.get_prediction_snapshot(impact["base_prediction_snapshot_id"])
    affected = set()
    best = None
    for combination_id, values in candidate_snapshot["predictions"].items():
        previous_values = base_snapshot["predictions"].get(combination_id, {})
        for response_id, updated in values.items():
            previous = previous_values.get(response_id)
            if previous is None:
                continue
            delta = updated - previous
            if abs(delta) > tolerance:
                affected.add(combination_id)
            if best is None or abs(delta) > abs(best["absolute_delta"]):
                best = {
                    "combination_id": combination_id,
                    "response_id": response_id,
                    "absolute_delta": delta,
                }
    assert impact["affected_count"] == len(affected)
    assert impact["compared_combination_count"] == len(
        set(candidate_snapshot["predictions"]) & set(base_snapshot["predictions"])
    )
    assert impact["affected_count"] <= impact["compared_combination_count"]
    assert impact["max_change"]["combination_id"] == best["combination_id"]
    assert impact["max_change"]["response_id"] == best["response_id"]
    assert impact["max_change"]["absolute_delta"] == pytest.approx(best["absolute_delta"])
    assert impact["combination_count"] == len(candidate_snapshot["predictions"])


def test_impact_reports_constraint_violations_of_updated_predictions(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    stub.prediction_scale = 6.0  # pushes values far outside the response bounds
    _, impact = _impact_for(engine, auto_promote=False)
    candidate_snapshot = engine.get_prediction_snapshot(impact["candidate_prediction_snapshot_id"])
    assert impact["constraint_violations"]
    combination_ids = {item["combination_id"] for item in impact["constraint_violations"]}
    assert combination_ids <= set(candidate_snapshot["predictions"])
    assert all(item["value"] is not None for item in impact["constraint_violations"])


def test_impact_marks_combinations_the_candidate_cannot_predict(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    from backend.core.contracts.dto import CombinationQuery
    from backend.core.contracts.enums import ExclusionStatus

    engine, stub = sabotage_engine
    target = engine.data.query_combinations(
        PROJECT, CombinationQuery(exclusion_status=ExclusionStatus.INCLUDED, limit=1)
    ).items[0].combination_id
    original = stub.fit_model

    def fit_and_scope(project_id, payload):  # type: ignore[no-untyped-def]
        model = original(project_id, payload)
        stub.fail_predict = {target}
        return model

    stub.fit_model = fit_and_scope  # type: ignore[assignment]
    _, impact = _impact_for(engine, auto_promote=False)
    assert target in impact["out_of_scope"]


def test_impact_is_persisted_and_queryable(engine: AdaptiveLearningEngine) -> None:
    finished, impact = _impact_for(engine, auto_promote=False)
    stored = engine.get_update_impact(finished.candidate_model_id)
    assert stored["candidate_model_id"] == impact["candidate_model_id"]
    assert stored["generated_at"] == impact["generated_at"]
    with pytest.raises(NotFoundError):
        engine.get_update_impact("mdl_0000000000000000000f")


def test_impact_tolerance_is_configurable(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    loose = AdaptiveLearningEngine(
        data,
        regression,
        state_path=state_path,
        policy=PromotionPolicy(impact_absolute_tolerance=1e9).validate(),
    )
    job = loose.request_update(PROJECT, UpdateRequest(auto_promote=False))
    finished = loose.train_candidate(job.job_id)
    impact = loose.get_update_impact(finished.candidate_model_id)
    assert impact["affected_count"] == 0
    assert impact["tolerance"] == 1e9
    assert math.isfinite(impact["max_change"]["absolute_delta"])


def test_residual_improvement_is_reported_per_response(engine: AdaptiveLearningEngine) -> None:
    _, impact = _impact_for(engine, auto_promote=False)
    for response_id, values in impact["residual_improvement"].items():
        assert set(values) == {
            "mean_absolute_previous_residual",
            "mean_absolute_updated_residual",
            "compared",
        }
        if values["compared"]:
            assert values["mean_absolute_previous_residual"] is not None
            assert values["mean_absolute_updated_residual"] is not None
