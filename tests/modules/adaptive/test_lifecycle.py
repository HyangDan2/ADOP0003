"""A06/A07 model lifecycle: validate, promote, reject, rollback and consistency."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    CombinationQuery,
    CombinationUpdate,
    PromoteModelRequest,
    RejectModelRequest,
    RollbackModelRequest,
    UpdateRequest,
)
from backend.core.contracts.enums import ExclusionStatus
from backend.core.contracts.errors import (
    ConflictError,
    InvalidStateTransitionError,
)
from backend.modules.adaptive import AdaptiveLearningEngine
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def _job(engine: AdaptiveLearningEngine, **payload):  # type: ignore[no-untyped-def]
    job = engine.request_update(PROJECT, UpdateRequest(**payload))
    return engine.train_candidate(job.job_id)


def _assert_consistent(engine: AdaptiveLearningEngine, project_id: str = PROJECT) -> None:
    active = engine.get_active_model(project_id)
    snapshot = engine.get_active_prediction_snapshot(project_id)
    if active is None:
        assert snapshot is None
        return
    assert snapshot is not None
    assert snapshot["model_version_id"] == active.model_version_id
    included = {
        combination.combination_id
        for combination in engine._list_combinations(project_id, included_only=True)
    }
    assert set(snapshot["predictions"]) <= included


def test_promotion_archives_the_previous_active_model(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    engine.validate_candidate(finished.candidate_model_id)
    promoted = engine.promote_model(
        finished.candidate_model_id,
        PromoteModelRequest(reason="better on the shared basis", expected_active_model_version_id=MODEL_V1),
    )
    assert promoted.status.value == "ACTIVE"
    assert promoted.promotion_decision.decision.value == "promoted"
    assert promoted.promotion_decision.compared_to_model_id == MODEL_V1
    assert engine._view(engine.regression.get_model(MODEL_V1)).status.value == "ARCHIVED"
    assert engine.get_active_model(PROJECT).model_version_id == finished.candidate_model_id
    _assert_consistent(engine)


def test_candidate_cannot_be_promoted_without_validation(engine: AdaptiveLearningEngine, parts) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import FitModelRequest

    data, _ = parts
    model = engine.regression.fit_model(
        PROJECT,
        FitModelRequest(
            response_ids=[entry.response_id for entry in engine.get_active_model(PROJECT).response_schema],
            snapshot_id=MODEL_V1 and "snp_00000000000000000001",
        ),
    )
    assert engine._view(model).status.value == "CANDIDATE"
    with pytest.raises(InvalidStateTransitionError):
        engine.promote_model(model.model_version_id, PromoteModelRequest(reason="skip"))
    # force is the documented break-glass route and records the bypass
    forced = engine.promote_model(
        model.model_version_id, PromoteModelRequest(reason="force", force=True)
    )
    assert forced.status.value == "ACTIVE"


def test_promotion_checks_the_expected_active_model(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    engine.validate_candidate(finished.candidate_model_id)
    with pytest.raises(ConflictError):
        engine.promote_model(
            finished.candidate_model_id,
            PromoteModelRequest(reason="race", expected_active_model_version_id=MODEL_V1.replace("1", "2")),
        )
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_promoting_an_active_model_is_idempotent(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=True)
    active = engine.get_active_model(PROJECT)
    again = engine.promote_model(active.model_version_id, PromoteModelRequest(reason="again"))
    assert again.model_version_id == finished.candidate_model_id
    assert again.status.value == "ACTIVE"


def test_stale_candidate_cannot_be_promoted(engine: AdaptiveLearningEngine) -> None:
    stale = _job(engine, auto_promote=False)
    engine.validate_candidate(stale.candidate_model_id)
    newer = _job(engine, auto_promote=True)
    assert engine.get_active_model(PROJECT).model_version_id == newer.candidate_model_id
    with pytest.raises(ConflictError) as error:
        engine.promote_model(stale.candidate_model_id, PromoteModelRequest(reason="stale"))
    assert "stale" in str(error.value)


def test_archived_model_is_not_promoted_but_rolled_back(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=True)
    with pytest.raises(ConflictError):
        engine.promote_model(MODEL_V1, PromoteModelRequest(reason="wrong tool"))
    assert engine.get_active_model(PROJECT).model_version_id == finished.candidate_model_id


def test_rejection_is_terminal_and_audited(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    rejected = engine.reject_model(
        finished.candidate_model_id, RejectModelRequest(reason="domain review")
    )
    assert rejected.status.value == "REJECTED"
    assert rejected.promotion_decision.reason == "domain review"
    with pytest.raises(InvalidStateTransitionError):
        engine.promote_model(finished.candidate_model_id, PromoteModelRequest(reason="later"))
    with pytest.raises(InvalidStateTransitionError):
        engine.reject_model(finished.candidate_model_id, RejectModelRequest(reason="again"))
    events = [item["event_type"] for item in engine.get_change_history(PROJECT)]
    assert events.count("MODEL_REJECTED") == 1
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_validated_candidate_can_be_rejected(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    engine.validate_candidate(finished.candidate_model_id)
    rejected = engine.reject_model(
        finished.candidate_model_id, RejectModelRequest(reason="not for production")
    )
    assert rejected.status.value == "REJECTED"


def test_candidate_with_insufficient_evidence_cannot_be_validated(
    parts, state_path  # type: ignore[no-untyped-def]
) -> None:
    from backend.modules.adaptive import PromotionPolicy

    data, regression = parts
    strict = AdaptiveLearningEngine(
        data,
        regression,
        state_path=state_path,
        policy=PromotionPolicy(min_complete_rows=10_000).validate(),
    )
    finished = _job(strict, auto_promote=False)
    with pytest.raises(Exception):
        strict.validate_candidate(finished.candidate_model_id)
    assert strict.state.models[finished.candidate_model_id].status == "CANDIDATE"


def test_rollback_restores_the_previous_model_and_its_predictions(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    from backend.core.contracts.dto import MeasurementQuery

    data, _ = parts
    finished = _job(engine, auto_promote=True)
    snapshot_of_new = engine.get_active_prediction_snapshot(PROJECT)
    measurements_before = data.query_measurements(
        PROJECT, MeasurementQuery(limit=1000)
    ).total

    result = engine.rollback_model(
        PROJECT,
        RollbackModelRequest(target_model_version_id=MODEL_V1, reason="regression on new data"),
    )
    assert result.previous_active_model_version_id == finished.candidate_model_id
    assert result.active_model_version_id == MODEL_V1
    assert result.archived_model_ids == [finished.candidate_model_id]
    active = engine.get_active_model(PROJECT)
    assert active.model_version_id == MODEL_V1
    assert active.status.value == "ACTIVE"
    assert active.promotion_decision.decision.value == "promoted"
    assert engine._view(
        engine.regression.get_model(finished.candidate_model_id)
    ).status.value == "ARCHIVED"
    restored = engine.get_active_prediction_snapshot(PROJECT)
    assert restored["model_version_id"] == MODEL_V1
    assert restored["prediction_snapshot_id"] != snapshot_of_new["prediction_snapshot_id"]
    assert set(restored["predictions"]) == set(snapshot_of_new["predictions"])
    _assert_consistent(engine)
    # rollback never deletes the new actual data
    assert data.query_measurements(PROJECT, MeasurementQuery(limit=1000)).total == measurements_before
    event = [
        item
        for item in engine.get_change_history(PROJECT)
        if item["event_type"] == "MODEL_ROLLED_BACK"
    ][-1]
    assert event["detail"]["restored_stored_prediction_snapshot"] is True
    assert event["detail"]["actual_measurements_retained"] is True


def test_rollback_to_an_active_model_is_a_conflict(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(ConflictError):
        engine.rollback_model(
            PROJECT,
            RollbackModelRequest(target_model_version_id=MODEL_V1, reason="already active"),
        )


def test_rollback_to_a_candidate_is_a_state_error(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    with pytest.raises(InvalidStateTransitionError):
        engine.rollback_model(
            PROJECT,
            RollbackModelRequest(target_model_version_id=finished.candidate_model_id, reason="never active"),
        )


def test_rollback_to_a_rejected_model_is_a_state_error(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=False)
    engine.reject_model(finished.candidate_model_id, RejectModelRequest(reason="bad"))
    with pytest.raises(InvalidStateTransitionError):
        engine.rollback_model(
            PROJECT,
            RollbackModelRequest(target_model_version_id=finished.candidate_model_id, reason="x"),
        )


def test_rollback_rederives_predictions_when_the_design_changed(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    _job(engine, auto_promote=True)
    combination = data.query_combinations(
        PROJECT, CombinationQuery(exclusion_status=ExclusionStatus.INCLUDED, limit=1)
    ).items[0]
    data.update_combination(
        combination.combination_id,
        CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="test exclusion"),
    )
    engine.rollback_model(
        PROJECT,
        RollbackModelRequest(target_model_version_id=MODEL_V1, reason="design changed"),
    )
    snapshot = engine.get_active_prediction_snapshot(PROJECT)
    assert combination.combination_id not in snapshot["predictions"]
    event = [
        item
        for item in engine.get_change_history(PROJECT)
        if item["event_type"] == "MODEL_ROLLED_BACK"
    ][-1]
    assert event["detail"]["restored_stored_prediction_snapshot"] is False
    _assert_consistent(engine)


def test_active_model_is_none_for_a_project_without_models(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="no-model-yet")
    assert engine.get_active_model(synthetic.project.project_id) is None
    assert engine.get_active_prediction_snapshot(synthetic.project.project_id) is None


def test_lifecycle_record_carries_the_a06_metadata(engine: AdaptiveLearningEngine) -> None:
    finished = _job(engine, auto_promote=True)
    record = engine.state.models[finished.candidate_model_id]
    assert record.version_label.startswith("v")
    assert record.parent_model_version_id == MODEL_V1
    assert record.dataset_snapshot_id == finished.snapshot_id
    assert record.update_strategy == "full_retrain"
    assert record.update_reason
    assert record.coefficient_delta is not None
    assert record.evaluation is not None
    assert record.promotion_decision["decision"] == "promoted"
    assert record.prediction_snapshot_id is not None
    assert record.trained_at and record.created_at and record.updated_at
    assert record.status == "ACTIVE"


def test_validate_promote_rollback_cycle_keeps_model_and_predictions_aligned(
    engine: AdaptiveLearningEngine,
) -> None:
    for index in range(2):
        finished = _job(engine, auto_promote=True, notes=f"cycle {index}")
        _assert_consistent(engine)
        assert engine.get_active_model(PROJECT).model_version_id == finished.candidate_model_id
        engine.rollback_model(
            PROJECT,
            RollbackModelRequest(target_model_version_id=MODEL_V1, reason="cycle"),
        )
        _assert_consistent(engine)
        assert engine.get_active_model(PROJECT).model_version_id == MODEL_V1
