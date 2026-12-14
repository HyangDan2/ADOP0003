"""A01 update triggers, duplicate-execution prevention and job intake."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    FitModelRequest,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    UpdateRequest,
)
from backend.core.contracts.enums import JobStatus, UpdateStrategy, UpdateTriggerType
from backend.core.contracts.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from backend.modules.adaptive import AdaptiveLearningEngine
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
MODEL_V2 = "mdl_00000000000000000002"


def test_manual_request_creates_a_queued_job(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(
        PROJECT, UpdateRequest(trigger_type=UpdateTriggerType.MANUAL, notes="nightly")
    )
    assert job.status is JobStatus.QUEUED
    assert job.progress == 0.0
    assert job.base_model_version_id == MODEL_V1
    assert job.candidate_model_id is None
    assert job.steps == []
    assert engine.get_job_status(job.job_id).job_id == job.job_id
    assert engine.get_job_trace(job.job_id)["stages"][0]["status"] == "PENDING"


@pytest.mark.parametrize("strategy", [UpdateStrategy.INCREMENTAL, UpdateStrategy.WINDOWED])
def test_streaming_strategies_are_accepted(
    engine: AdaptiveLearningEngine, strategy: UpdateStrategy
) -> None:
    """Re-pin for R1.1 (Gate A contract diff §4 f).

    R1.0 refused ``incremental``/``windowed`` with a 422 that pointed at ADR-0003-01.
    WO-R11-0001 implements both, so the request is now accepted and the job records the
    strategy. The explicit-rejection path itself is still exercised by
    ``test_a_parameter_of_another_strategy_is_rejected`` and
    ``test_a_rejected_verdict_blocks_the_request``.
    """

    job = engine.request_update(PROJECT, UpdateRequest(strategy=strategy))
    assert job.strategy is strategy
    assert job.status is JobStatus.QUEUED
    assert engine.get_update_history(PROJECT).total == 1


def test_a_parameter_of_another_strategy_is_rejected(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(ValidationError) as error:
        engine.request_update(
            PROJECT, UpdateRequest(strategy=UpdateStrategy.FULL_RETRAIN, window_size=5)
        )
    assert "window_size" in str(error.value)
    events = [item["event_type"] for item in engine.get_change_history(PROJECT)]
    assert "UPDATE_STRATEGY_REJECTED" in events
    assert engine.get_update_history(PROJECT).total == 0


def test_a_rejected_verdict_blocks_the_request(engine: AdaptiveLearningEngine) -> None:
    engine.state.strategy_verdicts["rls"] = {
        "status": "rejected",
        "reasons": ["a controlled run diverged"],
    }
    with pytest.raises(ValidationError) as error:
        engine.request_update(PROJECT, UpdateRequest(strategy=UpdateStrategy.RLS))
    assert "rejected by the controlled comparison" in str(error.value)
    events = [item["event_type"] for item in engine.get_change_history(PROJECT)]
    assert "UPDATE_STRATEGY_REJECTED" in events
    assert engine.get_update_history(PROJECT).total == 0


def test_challenger_is_accepted_as_the_full_retrain_alias(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(PROJECT, UpdateRequest(strategy=UpdateStrategy.CHALLENGER))
    assert job.strategy is UpdateStrategy.CHALLENGER
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.SUCCEEDED


def test_unknown_project_is_not_found(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(NotFoundError):
        engine.request_update("prj_0000000000000000000f", UpdateRequest())


def test_base_model_from_another_project_is_rejected(
    engine: AdaptiveLearningEngine, parts, sabotaged  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    other = build_linear_project(data, name="other")
    model = sabotaged.inner.fit_model(
        other.project.project_id,
        FitModelRequest(response_ids=[other.responses[0].response_id]),
    )
    with pytest.raises(ValidationError):
        engine.request_update(
            PROJECT, UpdateRequest(base_model_version_id=model.model_version_id)
        )


def test_duplicate_event_returns_the_same_job_before_and_after_execution(
    engine: AdaptiveLearningEngine,
) -> None:
    payload = UpdateRequest(
        trigger_type=UpdateTriggerType.API, base_model_version_id=MODEL_V1, notes="same event"
    )
    first = engine.request_update(PROJECT, payload)
    second = engine.request_update(PROJECT, payload)
    assert second.job_id == first.job_id
    assert engine.get_update_history(PROJECT).total == 1

    finished = engine.train_candidate(first.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    third = engine.request_update(PROJECT, payload)
    assert third.job_id == first.job_id
    assert third.status is JobStatus.SUCCEEDED
    assert engine.get_update_history(PROJECT).total == 1
    assert "UPDATE_DEDUPLICATED" in [item["event_type"] for item in engine.get_change_history(PROJECT)]


def test_dedupe_window_is_configurable(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    from backend.modules.adaptive import AdaptiveLearningEngine, EngineSettings

    data, regression = parts
    engine = AdaptiveLearningEngine(
        data, regression, settings=EngineSettings(state_path=state_path, dedupe_window_seconds=0)
    )
    payload = UpdateRequest(trigger_type=UpdateTriggerType.MANUAL, notes="repeat me")
    first = engine.request_update(PROJECT, payload)
    engine.train_candidate(first.job_id)
    second = engine.request_update(PROJECT, payload)
    assert second.job_id != first.job_id
    assert second.status is JobStatus.QUEUED


def test_a_new_measurement_is_a_new_event(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="growth", measure_limit=12)
    project_id = synthetic.project.project_id
    payload = UpdateRequest(trigger_type=UpdateTriggerType.API)
    first = engine.request_update(project_id, payload)
    engine.train_candidate(first.job_id)

    measured = {
        measurement.combination_id
        for measurement in data.query_measurements(
            project_id, MeasurementQuery(limit=1000)
        ).items
    }
    target = next(item for item in synthetic.combination_ids if item not in measured)
    data.register_measurement(
        target,
        MeasurementCreate(response_id=synthetic.responses[0].response_id, value=1234.0),
    )
    second = engine.request_update(project_id, payload)
    assert second.job_id != first.job_id
    engine.train_candidate(second.job_id)
    trace = engine.get_job_trace(second.job_id)
    assert trace["stages"][0]["detail"]["delta"]["new_measurements"] == 1
    assert "new actual measurement" in trace["stages"][0]["detail"]["update_reason"]


def test_edited_and_deleted_measurements_trigger_a_new_job(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="edits", measure_limit=12)
    project_id = synthetic.project.project_id
    payload = UpdateRequest(trigger_type=UpdateTriggerType.API, notes="edit")
    first = engine.request_update(project_id, payload)
    engine.train_candidate(first.job_id)

    measurements = data.query_measurements(
        project_id,
        MeasurementQuery(response_id=synthetic.responses[0].response_id, limit=1000),
    ).items
    edited = measurements[0]
    data.update_measurement(edited.measurement_id, MeasurementUpdate(value=999.0))

    second = engine.request_update(project_id, payload)
    assert second.job_id != first.job_id
    engine.train_candidate(second.job_id)
    delta = engine.get_job_trace(second.job_id)["stages"][0]["detail"]["delta"]
    assert (
        delta["new_measurements"],
        delta["removed_measurements"],
        delta["changed_measurements"],
    ) == (0, 0, 1)

    data.delete_measurement(edited.measurement_id)
    third = engine.request_update(project_id, payload)
    engine.train_candidate(third.job_id)
    delta = engine.get_job_trace(third.job_id)["stages"][0]["detail"]["delta"]
    assert (delta["removed_measurements"], delta["changed_measurements"]) == (1, 0)


def test_a_failed_job_can_be_requested_again(
    engine: AdaptiveLearningEngine, parts, sabotage_engine  # type: ignore[no-untyped-def]
) -> None:
    sabotage, stub = sabotage_engine
    stub.fail_fit = True
    payload = UpdateRequest(trigger_type=UpdateTriggerType.API, notes="retry")
    first = sabotage.request_update(PROJECT, payload)
    failed = sabotage.train_candidate(first.job_id)
    assert failed.status is JobStatus.FAILED

    stub.fail_fit = False
    second = sabotage.request_update(PROJECT, payload)
    assert second.job_id != first.job_id
    assert sabotage.train_candidate(second.job_id).status is JobStatus.SUCCEEDED


def test_training_a_job_twice_is_a_state_conflict(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(PROJECT, UpdateRequest())
    engine.train_candidate(job.job_id)
    with pytest.raises(Exception) as error:
        engine.train_candidate(job.job_id)
    assert "QUEUED" in str(error.value)


def test_a_second_running_job_for_the_same_project_conflicts(
    engine: AdaptiveLearningEngine,
) -> None:
    first = engine.request_update(PROJECT, UpdateRequest(notes="first"))
    second = engine.request_update(PROJECT, UpdateRequest(notes="second"))
    engine.state.running[PROJECT] = first.job_id
    with pytest.raises(ConflictError):
        engine.train_candidate(second.job_id)


def test_job_status_of_an_unknown_job_is_not_found(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(NotFoundError):
        engine.get_job_status("job_0000000000000000000f")


def test_update_history_is_newest_first_and_paged(engine: AdaptiveLearningEngine) -> None:
    for index in range(3):
        engine.request_update(PROJECT, UpdateRequest(notes=f"job {index}"))
    page = engine.get_update_history(PROJECT, limit=2, offset=0)
    assert page.total == 3
    assert len(page.items) == 2
    assert page.items[0].notes == "job 2"
    assert engine.get_update_history(PROJECT, limit=2, offset=2).items[0].notes == "job 0"


def test_project_without_responses_fails_honestly(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    from backend.core.contracts.dto import FactorCreate, ProjectCreate
    from backend.core.contracts.entities import NumericRange
    from backend.core.contracts.enums import FactorType

    data, _ = parts
    project = data.create_project(ProjectCreate(name="no-response"))
    data.define_factor(
        project.project_id,
        FactorCreate(
            name="x",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=1.0),
        ),
    )
    job = engine.request_update(project.project_id, UpdateRequest())
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.FAILED
    assert finished.error.code == "INSUFFICIENT_DATA"


def test_measures_of_a_project_with_no_measurement_cannot_be_updated(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="unmeasured", measure=False)
    job = engine.request_update(synthetic.project.project_id, UpdateRequest())
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.FAILED
    assert "no combination has ACTUAL values" in finished.error.message
