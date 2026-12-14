"""A01 automatic update policy: activation, evaluation and the off switch."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import MeasurementCreate, UpdateRequest
from backend.core.contracts.enums import JobStatus, UpdateTriggerType
from backend.modules.adaptive import AdaptiveLearningEngine
from backend.modules.adaptive.config import AutoUpdatePolicy, PolicyError
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"


def test_policy_is_disabled_by_default(engine: AdaptiveLearningEngine) -> None:
    policy = engine.get_auto_update_policy(PROJECT)
    assert policy.enabled is False
    decision = engine.evaluate_auto_update(PROJECT)
    assert decision["should_update"] is False
    assert "disabled" in decision["reason"]
    assert engine.apply_auto_update(PROJECT) is None


def test_enabling_the_policy_updates_once_new_data_arrives(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="auto", measure_limit=12)
    project_id = synthetic.project.project_id
    first = engine.request_update(project_id, UpdateRequest(notes="seed model"))
    engine.train_candidate(first.job_id)

    policy = engine.set_auto_update_policy(
        project_id,
        AutoUpdatePolicy(enabled=True, min_new_actual_measurements=2, auto_promote=False),
    )
    assert policy.enabled is True
    assert engine.get_auto_update_policy(project_id).enabled is True
    assert engine.evaluate_auto_update(project_id)["should_update"] is False

    measured = {
        measurement.combination_id
        for measurement in data.query_measurements(
            project_id,
            __import__("backend.core.contracts.dto", fromlist=["MeasurementQuery"]).MeasurementQuery(limit=1000),
        ).items
    }
    fresh = [item for item in synthetic.combination_ids if item not in measured][:2]
    for combination_id in fresh:
        data.register_measurement(
            combination_id,
            MeasurementCreate(response_id=synthetic.responses[0].response_id, value=20.0),
        )
    decision = engine.evaluate_auto_update(project_id)
    assert decision["should_update"] is True
    assert decision["trigger_type"] == UpdateTriggerType.DATA_THRESHOLD.value

    job = engine.apply_auto_update(project_id)
    assert job is not None
    assert job.status is JobStatus.SUCCEEDED
    assert job.trigger_type is UpdateTriggerType.DATA_THRESHOLD
    assert job.notes.startswith("auto update:")


def test_disabling_the_policy_stops_automatic_updates(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="auto-off", measure_limit=10)
    project_id = synthetic.project.project_id
    engine.set_auto_update_policy(project_id, AutoUpdatePolicy(enabled=True))
    data.register_measurement(
        synthetic.combination_ids[10],
        MeasurementCreate(response_id=synthetic.responses[0].response_id, value=25.0),
    )
    assert engine.evaluate_auto_update(project_id)["should_update"] is True
    engine.set_auto_update_policy(project_id, AutoUpdatePolicy(enabled=False))
    assert engine.evaluate_auto_update(project_id)["should_update"] is False
    assert engine.apply_auto_update(project_id) is None
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert events.count("AUTO_UPDATE_POLICY_CHANGED") == 2


def test_scheduled_policy_triggers_when_an_update_is_overdue(engine: AdaptiveLearningEngine) -> None:
    engine.set_auto_update_policy(
        PROJECT, AutoUpdatePolicy(enabled=True, max_interval_hours=0.5, min_new_actual_measurements=10_000)
    )
    decision = engine.evaluate_auto_update(PROJECT)
    assert decision["should_update"] is True
    assert decision["trigger_type"] == UpdateTriggerType.SCHEDULED.value


def test_performance_degradation_policy_uses_current_error(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, noise=0.0, name="degrade")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    # corrupt every measured value: the active model's error on current data explodes
    for measurement in data.query_measurements(
        project_id,
        __import__("backend.core.contracts.dto", fromlist=["MeasurementQuery"]).MeasurementQuery(limit=1000),
    ).items:
        data.update_measurement(
            measurement.measurement_id,
            __import__("backend.core.contracts.dto", fromlist=["MeasurementUpdate"]).MeasurementUpdate(
                value=float(measurement.value) * 3.0
            ),
        )
    engine.set_auto_update_policy(
        project_id,
        AutoUpdatePolicy(
            enabled=True,
            trigger_type=UpdateTriggerType.PERFORMANCE_DEGRADATION,
            min_new_actual_measurements=10_000,
            max_metric_degradation_ratio=0.05,
        ),
    )
    decision = engine.evaluate_auto_update(project_id)
    assert decision["should_update"] is True
    assert decision["trigger_type"] == UpdateTriggerType.PERFORMANCE_DEGRADATION.value
    assert decision["evidence"]["active_model_degradation_ratio"] > 0.05


def test_policy_accepts_every_executable_strategy() -> None:
    """Re-pin for R1.1 (Gate A contract diff §4 f): the streaming strategies run now."""

    from backend.core.contracts.enums import UpdateStrategy, UpdateTriggerType

    from backend.modules.adaptive.config import SUPPORTED_STRATEGIES

    for strategy in SUPPORTED_STRATEGIES:
        assert AutoUpdatePolicy(enabled=True, strategy=strategy).validate().strategy is strategy
    with pytest.raises(PolicyError):
        AutoUpdatePolicy(enabled=True, min_new_actual_measurements=0).validate()
    with pytest.raises(PolicyError):
        AutoUpdatePolicy(enabled=True, max_interval_hours=0).validate()
    with pytest.raises(PolicyError) as error:
        AutoUpdatePolicy(enabled=True, trigger_type=UpdateTriggerType.DRIFT_DETECTED).validate()
    assert "no detector" in str(error.value)


def test_policy_round_trips_through_the_state(engine: AdaptiveLearningEngine, parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    policy = AutoUpdatePolicy(
        enabled=True, min_new_actual_measurements=3, max_interval_hours=24.0, auto_promote=True
    )
    engine.set_auto_update_policy(PROJECT, policy)
    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    assert reloaded.get_auto_update_policy(PROJECT) == policy
