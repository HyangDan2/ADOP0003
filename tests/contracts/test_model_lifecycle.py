"""Model lifecycle, snapshot immutability and update-job consistency."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from backend.core.contracts.entities import (
    DatasetSnapshot,
    FeatureSchemaEntry,
    ModelVersion,
    OutOfDomainWarning,
    PredictionRecord,
    SnapshotCounts,
    UpdateJob,
    assert_transition,
    can_transition,
)
from backend.core.contracts.enums import (
    AlgorithmName,
    ConstraintType,
    DataValueType,
    FactorType,
    JobStatus,
    ModelLifecycleStatus,
    UpdateStrategy,
    UpdateTriggerType,
)
from backend.core.contracts.errors import InvalidStateTransitionError

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def model(**overrides):  # type: ignore[no-untyped-def]
    data = dict(
        model_version_id="mdl_00000000000000000001",
        project_id="prj_00000000000000000001",
        version_label="v1",
        algorithm=AlgorithmName.OLS,
        feature_schema=[
            FeatureSchemaEntry(
                factor_id="fct_00000000000000000001",
                name="resin",
                display_name="Resin",
                factor_type=FactorType.CONTINUOUS,
                columns=["resin"],
            )
        ],
        response_schema=[
            {
                "response_id": "rsp_00000000000000000001",
                "name": "strength",
                "display_name": "Strength",
                "constraint_type": ConstraintType.CONTINUOUS,
            }
        ],
        created_at=NOW,
        updated_at=NOW,
    )
    data.update(overrides)
    return ModelVersion(**data)


class TestTransitions:
    def test_candidate_path(self) -> None:
        assert can_transition(ModelLifecycleStatus.CANDIDATE, ModelLifecycleStatus.VALIDATED)
        assert can_transition(ModelLifecycleStatus.VALIDATED, ModelLifecycleStatus.ACTIVE)
        assert can_transition(ModelLifecycleStatus.ACTIVE, ModelLifecycleStatus.ARCHIVED)
        assert can_transition(ModelLifecycleStatus.ARCHIVED, ModelLifecycleStatus.ACTIVE)

    def test_forbidden(self) -> None:
        assert not can_transition(ModelLifecycleStatus.REJECTED, ModelLifecycleStatus.ACTIVE)
        assert not can_transition(ModelLifecycleStatus.ACTIVE, ModelLifecycleStatus.CANDIDATE)
        assert not can_transition(ModelLifecycleStatus.CANDIDATE, ModelLifecycleStatus.ACTIVE)

    def test_assert_raises_contract_error(self) -> None:
        with pytest.raises(InvalidStateTransitionError):
            assert_transition(ModelLifecycleStatus.REJECTED, ModelLifecycleStatus.ACTIVE)


class TestModelVersion:
    def test_requires_feature_schema(self) -> None:
        with pytest.raises(ValidationError):
            model(feature_schema=[])

    def test_requires_response_schema(self) -> None:
        with pytest.raises(ValidationError):
            model(response_schema=[])

    def test_version_label_pattern(self) -> None:
        with pytest.raises(ValidationError):
            model(version_label="1")

    def test_duplicate_response_schema(self) -> None:
        entry = {
            "response_id": "rsp_00000000000000000001",
            "name": "strength",
            "display_name": "Strength",
            "constraint_type": ConstraintType.CONTINUOUS,
        }
        with pytest.raises(ValidationError):
            model(response_schema=[entry, entry])

    def test_default_status_is_candidate(self) -> None:
        assert model().status is ModelLifecycleStatus.CANDIDATE


class TestSnapshot:
    def test_frozen(self) -> None:
        snapshot = DatasetSnapshot(
            snapshot_id="snp_00000000000000000001",
            project_id="prj_00000000000000000001",
            created_at=NOW,
            content_hash="a" * 64,
            counts=SnapshotCounts(
                combination_count=1,
                included_combination_count=1,
                measurement_total=0,
            ),
        )
        with pytest.raises(ValidationError):
            snapshot.label = "changed"

    def test_counts_must_add_up(self) -> None:
        with pytest.raises(ValidationError):
            SnapshotCounts(
                measurement_total=5,
                measurement_actual=2,
                measurement_predicted=1,
                measurement_missing=1,
            )

    def test_hash_must_be_sha256_hex(self) -> None:
        with pytest.raises(ValidationError):
            DatasetSnapshot(
                snapshot_id="snp_00000000000000000001",
                project_id="prj_00000000000000000001",
                created_at=NOW,
                content_hash="not-a-hash",
                counts=SnapshotCounts(),
            )


class TestPredictionRecord:
    def test_requires_predicted_value(self) -> None:
        with pytest.raises(ValidationError):
            PredictionRecord(
                prediction_id="prd_00000000000000000001",
                project_id="prj_00000000000000000001",
                model_version_id="mdl_00000000000000000001",
                input_values={"fct_00000000000000000001": 1.0},
                predicted_values={},
                predicted_at=NOW,
            )

    def test_adhoc_requires_input(self) -> None:
        with pytest.raises(ValidationError):
            PredictionRecord(
                prediction_id="prd_00000000000000000001",
                project_id="prj_00000000000000000001",
                model_version_id="mdl_00000000000000000001",
                input_values={},
                predicted_values={"rsp_00000000000000000001": 1.0},
                predicted_at=NOW,
            )

    def test_warning_shape(self) -> None:
        warning = OutOfDomainWarning(
            is_out_of_domain=True,
            factor_ids=["fct_00000000000000000001"],
            max_relative_distance=0.25,
        )
        assert warning.is_out_of_domain


class TestUpdateJob:
    def job(self, **overrides):  # type: ignore[no-untyped-def]
        data = dict(
            job_id="job_00000000000000000001",
            project_id="prj_00000000000000000001",
            trigger_type=UpdateTriggerType.MANUAL,
            strategy=UpdateStrategy.FULL_RETRAIN,
            requested_at=NOW,
        )
        data.update(overrides)
        return UpdateJob(**data)

    def test_queued_defaults(self) -> None:
        assert self.job().status is JobStatus.QUEUED

    def test_running_requires_started_at(self) -> None:
        with pytest.raises(ValidationError):
            self.job(status=JobStatus.RUNNING)

    def test_succeeded_requires_progress_and_finish(self) -> None:
        with pytest.raises(ValidationError):
            self.job(status=JobStatus.SUCCEEDED)

    def test_succeeded_valid(self) -> None:
        job = self.job(
            status=JobStatus.SUCCEEDED,
            started_at=NOW,
            finished_at=NOW + timedelta(minutes=1),
            progress=100.0,
        )
        assert job.finished_at is not None

    def test_failed_requires_error(self) -> None:
        with pytest.raises(ValidationError):
            self.job(
                status=JobStatus.FAILED,
                started_at=NOW,
                finished_at=NOW + timedelta(minutes=1),
            )

    def test_progress_bounds(self) -> None:
        with pytest.raises(ValidationError):
            self.job(progress=101.0)


class TestValueTypeEnum:
    def test_wire_values(self) -> None:
        assert {item.value for item in DataValueType} == {"ACTUAL", "PREDICTED", "MISSING"}
