"""Durable adaptive state: atomic writes, backup recovery and pruning."""

from __future__ import annotations

import json

from backend.core.contracts.dto import UpdateRequest
from backend.modules.adaptive import AdaptiveLearningEngine, EngineSettings
from backend.modules.adaptive.state import STATE_SCHEMA, AdaptiveState, StateRepository

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def test_state_repository_round_trips(state_path) -> None:
    repository = StateRepository(state_path)
    state = AdaptiveState(sequence=3)
    state.active["prj_x"] = "mdl_y"
    state.active_initialized.add("prj_x")
    state.append_event(project_id="prj_x", event_type="TEST", message="hello")
    repository.save(state)

    loaded = repository.load()
    assert loaded.sequence == state.sequence
    assert loaded.active == {"prj_x": "mdl_y"}
    assert loaded.active_initialized == {"prj_x"}
    assert loaded.change_events[0].event_type == "TEST"
    document = json.loads(state_path.read_text(encoding="utf-8"))
    assert document["schema"] == STATE_SCHEMA


def test_state_save_is_atomic_and_keeps_a_backup(state_path) -> None:
    repository = StateRepository(state_path)
    repository.save(AdaptiveState(sequence=1))
    repository.save(AdaptiveState(sequence=2))
    assert state_path.exists()
    backup = state_path.with_suffix(state_path.suffix + ".bak")
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8"))["sequence"] == 1
    assert repository.load().sequence == 2


def test_corrupt_state_falls_back_to_the_backup(state_path) -> None:
    repository = StateRepository(state_path)
    repository.save(AdaptiveState(sequence=1))
    repository.save(AdaptiveState(sequence=2))
    state_path.write_text("{not json", encoding="utf-8")
    recovered = repository.load()
    assert recovered.sequence == 1  # the backup written before the last save
    assert any(".corrupt-" in item.name for item in state_path.parent.iterdir())


def test_corrupt_state_without_backup_starts_empty(state_path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("garbage", encoding="utf-8")
    assert StateRepository(state_path).load().jobs == {}


def test_memory_only_repository_is_not_durable() -> None:
    repository = StateRepository(None)
    assert repository.durable is False
    repository.save(AdaptiveState(sequence=9))
    assert repository.load().sequence == 0


def test_state_serialises_jobs_models_and_snapshots(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(
        PROJECT, UpdateRequest(trigger_type="manual", strategy="full_retrain")
    )
    engine.train_candidate(job.job_id)
    document = engine.state.to_dict()
    assert document["schema"] == STATE_SCHEMA
    assert job.job_id in document["jobs"]
    reloaded = AdaptiveState.from_dict(json.loads(json.dumps(document)))
    assert reloaded.jobs[job.job_id].status.value == "SUCCEEDED"
    assert reloaded.jobs[job.job_id].candidate_model_id is not None
    assert set(reloaded.models) == set(engine.state.models)
    assert set(reloaded.prediction_snapshots) == set(engine.state.prediction_snapshots)
    assert set(reloaded.impacts) == set(engine.state.impacts)


def test_job_pruning_keeps_the_newest_terminal_jobs(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    data, regression = parts
    settings = EngineSettings(state_path=state_path, max_jobs_per_project=2)
    engine = AdaptiveLearningEngine(data, regression, settings=settings)
    ids = []
    for index in range(4):
        job = engine.request_update(
            PROJECT,
            UpdateRequest(
                trigger_type="manual",
                strategy="full_retrain",
                notes=f"run {index}",
                base_model_version_id=MODEL_V1,
            ),
        )
        engine.train_candidate(job.job_id)
        ids.append(job.job_id)
    engine._save()
    remaining = set(engine.state.jobs)
    assert len(remaining) == 2
    assert ids[-1] in remaining and ids[-2] in remaining
    for value in engine.state.idempotency.values():
        assert value in remaining
