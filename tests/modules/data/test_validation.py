"""Dataset validation report (WO-0001 D03/D04/D05)."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    CombinationUpdate,
    MeasurementCreate,
    ResponseCreate,
    SnapshotCreateRequest,
)
from backend.core.contracts.enums import ConstraintType, DataValueType, ExclusionStatus
from backend.core.contracts.errors import NotFoundError, SnapshotMismatchError, ValidationError


class TestCleanDataset:
    def test_empty_project_is_invalid_but_not_duplicated(self, engine) -> None:
        from backend.core.contracts.dto import ProjectCreate

        project = engine.create_project(ProjectCreate(name="empty"))
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is False
        codes = {issue.code for issue in report.issues}
        assert codes == {"no_factors", "no_responses"}
        assert report.coverage.combination_count == 0

    def test_fully_measured_design_is_valid(self, engine, project, design) -> None:
        for index, combination in enumerate(design):
            for offset, name in enumerate(("strength", "purity")):
                engine.register_measurement(
                    combination.combination_id,
                    MeasurementCreate(
                        response_id=project.responses[name].response_id, value=float(50 + index + offset)
                    ),
                )
            engine.register_measurement(
                combination.combination_id,
                MeasurementCreate(response_id=project.responses["part_a"].response_id, value=60.0),
            )
            engine.register_measurement(
                combination.combination_id,
                MeasurementCreate(response_id=project.responses["part_b"].response_id, value=40.0),
            )
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is True
        assert report.error_count == 0
        assert report.coverage.actual_measurements == 48
        assert report.coverage.measured_combinations == 12
        assert report.coverage.missing_combinations == 0
        assert report.coverage.responses_with_data == 4


class TestConstraintChecks:
    def test_percentage_out_of_bounds_is_an_error(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["purity"].response_id, value=150.0),
        )
        report = engine.validate_dataset(project.project_id)
        assert report.is_valid is False
        assert "above_maximum" in {issue.code for issue in report.issues}

    def test_negative_percentage_is_an_error(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["purity"].response_id, value=-1.0),
        )
        assert "below_minimum" in {issue.code for issue in engine.validate_dataset(project.project_id).issues}

    def test_sum_100_mismatch_is_an_error(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["part_a"].response_id, value=60.0),
        )
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["part_b"].response_id, value=30.0),
        )
        report = engine.validate_dataset(project.project_id)
        codes = {issue.code for issue in report.issues}
        assert "sum_100_group_mismatch" in codes
        assert report.is_valid is False

    def test_sum_100_incomplete_is_info(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["part_a"].response_id, value=60.0),
        )
        report = engine.validate_dataset(project.project_id)
        issues = [issue for issue in report.issues if issue.code == "sum_100_group_incomplete"]
        assert issues and issues[0].severity.value == "info"
        assert report.is_valid is True

    def test_excluded_combination_with_actual_is_a_warning(self, engine, project, design) -> None:
        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        report = engine.validate_dataset(project.project_id)
        warnings = [issue for issue in report.issues if issue.code == "excluded_combination_measured"]
        assert warnings and warnings[0].severity.value == "warning"
        assert report.is_valid is True

    def test_unmeasured_and_all_missing(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=DataValueType.MISSING,
            ),
        )
        report = engine.validate_dataset(project.project_id)
        codes = {issue.code for issue in report.issues}
        assert "unmeasured_combination" in codes
        assert "all_missing" in codes
        assert report.is_valid is True

    def test_predicted_values_are_reported_and_not_counted_as_actual(
        self, engine, project, design
    ) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=DataValueType.PREDICTED,
                value=5.0,
                model_version_id="mdl_00000000000000000041",
            ),
        )
        report = engine.validate_dataset(project.project_id)
        assert "predicted_values_present" in {issue.code for issue in report.issues}
        assert report.coverage.predicted_measurements == 1
        assert report.coverage.actual_measurements == 0
        assert report.coverage.measured_combinations == 0

    def test_bounded_response_violation(self, engine, project) -> None:
        bounded = engine.define_response(
            project.project_id,
            ResponseCreate(
                name="elongation",
                constraint_type=ConstraintType.BOUNDED,
                min_value=0.0,
                max_value=10.0,
            ),
        )
        combination = engine.add_combination(project.project_id, project.values())
        engine.register_measurement(
            combination.combination_id,
            MeasurementCreate(response_id=bounded.response_id, value=11.0),
        )
        report = engine.validate_dataset(project.project_id)
        assert "above_maximum" in {issue.code for issue in report.issues}


class TestSnapshotValidation:
    def test_snapshot_validation_matches_live_validation(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        live = engine.validate_dataset(project.project_id)
        frozen = engine.validate_dataset(project.project_id, snapshot_id=snapshot.snapshot_id)
        assert frozen.snapshot_id == snapshot.snapshot_id
        assert frozen.is_valid == live.is_valid
        assert frozen.coverage == live.coverage
        assert frozen.error_count == live.error_count

    def test_snapshot_validation_is_isolated_from_later_writes(self, engine, project, design) -> None:
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="empty"))
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        frozen = engine.validate_dataset(project.project_id, snapshot_id=snapshot.snapshot_id)
        assert frozen.coverage.actual_measurements == 0
        live = engine.validate_dataset(project.project_id)
        assert live.coverage.actual_measurements == 1

    def test_unknown_snapshot_is_not_found(self, engine, project) -> None:
        with pytest.raises(NotFoundError):
            engine.validate_dataset(project.project_id, snapshot_id="snp_00000000000000000009")

    def test_snapshot_from_another_project_is_rejected(self, engine, project) -> None:
        from backend.core.contracts.dto import ProjectCreate

        other = engine.create_project(ProjectCreate(name="other"))
        engine.define_factor(
            other.project_id,
            __import__("backend.core.contracts.dto", fromlist=["FactorCreate"]).FactorCreate(
                name="x",
                factor_type=__import__("backend.core.contracts.enums", fromlist=["FactorType"]).FactorType.CONTINUOUS,
                range={"min": 0, "max": 1},
            ),
        )
        engine.define_response(other.project_id, ResponseCreate(name="y"))
        snapshot = engine.create_snapshot(other.project_id, SnapshotCreateRequest())
        with pytest.raises(ValidationError):
            engine.validate_dataset(project.project_id, snapshot_id=snapshot.snapshot_id)

    def test_tampered_snapshot_payload_is_detected(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        with engine.db.write() as conn:
            conn.execute("DROP TRIGGER trg_snapshots_immutable")
            conn.execute(
                "UPDATE dataset_snapshots SET payload_json = ? WHERE snapshot_id = ?",
                ('{"project": {}, "factors": [], "responses": [], "combinations": [], "measurements": []}', snapshot.snapshot_id),
            )
            conn.execute(
                "CREATE TRIGGER trg_snapshots_immutable BEFORE UPDATE ON dataset_snapshots "
                "BEGIN SELECT RAISE(ABORT, 'dataset snapshots are immutable'); END"
            )
        with pytest.raises(SnapshotMismatchError):
            engine.get_snapshot_payload(snapshot.snapshot_id)
        report = engine.validate_dataset(project.project_id, snapshot_id=snapshot.snapshot_id)
        assert "snapshot_content_hash_mismatch" in {issue.code for issue in report.issues}
