"""A07 recovery: restart, interrupted jobs, queued jobs and durability."""

from __future__ import annotations

import json

from backend.core.contracts.dto import UpdateRequest
from backend.core.contracts.enums import JobStatus, ModelLifecycleStatus
from backend.modules.adaptive import AdaptiveLearningEngine
from backend.core.contracts.ids import new_id

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def test_active_model_and_history_survive_a_restart(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    job = engine.request_update(PROJECT, UpdateRequest(auto_promote=True, notes="restart"))
    finished = engine.train_candidate(job.job_id)
    active_before = engine.get_active_model(PROJECT)
    snapshot_before = engine.get_active_prediction_snapshot(PROJECT)
    events_before = len(engine.get_change_history(PROJECT))

    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    assert reloaded.state.recovered_jobs == []
    active_after = reloaded.get_active_model(PROJECT)
    assert active_after.model_version_id == active_before.model_version_id
    assert active_after.status is ModelLifecycleStatus.ACTIVE
    assert reloaded.get_active_prediction_snapshot(PROJECT) == snapshot_before
    assert len(reloaded.get_change_history(PROJECT)) == events_before
    assert reloaded.get_job_status(job.job_id).candidate_model_id == finished.candidate_model_id
    assert len(reloaded.get_job_trace(job.job_id)["stages"]) == 11


def test_queued_job_survives_and_can_be_trained_after_a_restart(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    job = engine.request_update(PROJECT, UpdateRequest(notes="queued"))
    assert job.status is JobStatus.QUEUED

    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    recovered = reloaded.get_job_status(job.job_id)
    assert recovered.status is JobStatus.QUEUED
    assert reloaded.train_candidate(job.job_id).status is JobStatus.SUCCEEDED


def test_running_job_is_recovered_as_failed_without_touching_the_active_model(
    parts, state_path  # type: ignore[no-untyped-def]
) -> None:
    data, regression = parts
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    job = engine.request_update(PROJECT, UpdateRequest(auto_promote=True, notes="crash me"))
    assert engine.get_active_model(PROJECT).model_version_id == MODEL_V1
    # simulate a hard stop in the middle of the run
    document = json.loads(state_path.read_text(encoding="utf-8"))
    stored = document["jobs"][job.job_id]
    stored["status"] = "RUNNING"
    stored["started_at"] = stored["requested_at"]
    stored["progress"] = 40.0
    stored["finished_at"] = None
    document["running"] = {PROJECT: job.job_id}
    state_path.write_text(json.dumps(document), encoding="utf-8")

    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    recovered = reloaded.get_job_status(job.job_id)
    assert recovered.status is JobStatus.FAILED
    assert recovered.error is not None
    assert recovered.error.code == "INTERRUPTED"
    assert recovered.finished_at is not None
    assert recovered.steps[-1].status.value == "FAILED"
    trace = reloaded.get_job_trace(job.job_id)["stages"]
    assert any(stage["status"] == "FAILED" for stage in trace)
    assert all(stage["status"] != "RUNNING" for stage in trace)
    assert reloaded.state.running == {}
    assert reloaded.get_active_model(PROJECT).model_version_id == MODEL_V1
    assert reloaded.get_active_prediction_snapshot(PROJECT) is None
    events = [item["event_type"] for item in reloaded.get_change_history(PROJECT)]
    assert "JOB_INTERRUPTED" in events
    assert job.job_id in reloaded.state.recovered_jobs


def test_a_job_marked_running_without_a_running_marker_is_recovered(
    parts, state_path  # type: ignore[no-untyped-def]
) -> None:
    data, regression = parts
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    job = engine.request_update(PROJECT, UpdateRequest(notes="orphan"))
    document = json.loads(state_path.read_text(encoding="utf-8"))
    document["jobs"][job.job_id]["status"] = "RUNNING"
    document["jobs"][job.job_id]["started_at"] = document["jobs"][job.job_id]["requested_at"]
    document["running"] = {}
    state_path.write_text(json.dumps(document), encoding="utf-8")
    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    assert reloaded.get_job_status(job.job_id).status is JobStatus.FAILED


def test_failed_job_survives_a_restart_with_its_error(parts, state_path, sabotage_engine) -> None:  # type: ignore[no-untyped-def]
    engine, stub = sabotage_engine
    stub.fail_fit = True
    job = engine.request_update(PROJECT, UpdateRequest(notes="will fail"))
    failed = engine.train_candidate(job.job_id)
    assert failed.status is JobStatus.FAILED
    reloaded = AdaptiveLearningEngine(engine.data, engine.regression, state_path=state_path)
    recovered = reloaded.get_job_status(job.job_id)
    assert recovered.status is JobStatus.FAILED
    assert recovered.error.code == failed.error.code


def test_corrupt_state_does_not_stop_the_engine(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("this is not json", encoding="utf-8")
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    assert engine.state.jobs == {}
    job = engine.request_update(PROJECT, UpdateRequest())
    assert engine.train_candidate(job.job_id).status is JobStatus.SUCCEEDED
    assert any(".corrupt-" in item.name for item in state_path.parent.iterdir())


def test_new_job_ids_are_unique_across_restarts(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    first = engine.request_update(PROJECT, UpdateRequest(notes="one"))
    reloaded = AdaptiveLearningEngine(data, regression, state_path=state_path)
    second = reloaded.request_update(PROJECT, UpdateRequest(notes="two"))
    assert first.job_id != second.job_id
    assert set(reloaded.state.jobs) == {first.job_id, second.job_id}
    assert new_id("job") != new_id("job")
