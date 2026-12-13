"""Measurement provenance: ACTUAL / PREDICTED / MISSING separation, repeats, history (D03)."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    MeasurementBulkCreate,
    MeasurementBulkRow,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    ProjectCreate,
    ResponseCreate,
    SnapshotCreateRequest,
)
from backend.core.contracts.enums import DataValueType
from backend.core.contracts.errors import ConflictError, NotFoundError, ValidationError
from backend.modules.data import EngineHooks, SqliteDataEngine
from backend.modules.data.datatypes import ModelScope


class TestActual:
    def test_actual_value_and_effective_mean(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value=10.0,
                repeats=[9.0, 10.0, 11.0],
            ),
        )
        assert measurement.value_type is DataValueType.ACTUAL
        assert measurement.repeats == [9.0, 10.0, 11.0]
        assert measurement.effective_value == pytest.approx(10.0)

    def test_repeats_only_derives_value(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                repeats=[4.0, 6.0],
            ),
        )
        assert measurement.value == 5.0

    def test_value_must_equal_repeat_mean(self, engine, project, design) -> None:
        with pytest.raises(ValidationError):
            engine.register_measurement(
                design[0].combination_id,
                MeasurementCreate(
                    response_id=project.responses["strength"].response_id,
                    value=20.0,
                    repeats=[1.0, 2.0],
                ),
            )

    def test_duplicate_actual_is_conflict(self, engine, project, design) -> None:
        payload = MeasurementCreate(
            response_id=project.responses["strength"].response_id, value=12.0
        )
        engine.register_measurement(design[0].combination_id, payload)
        with pytest.raises(ConflictError):
            engine.register_measurement(design[0].combination_id, payload)
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 1

    def test_actual_cannot_carry_model_reference(self) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            MeasurementCreate(
                response_id="rsp_00000000000000000001",
                value=1.0,
                model_version_id="mdl_00000000000000000001",
            )

    def test_actual_never_requires_a_model(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        assert measurement.model_version_id is None
        assert measurement.missing_reason is None


class TestPredicted:
    def test_predicted_requires_a_model_id(self) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            MeasurementCreate(
                response_id="rsp_00000000000000000001",
                value_type=DataValueType.PREDICTED,
                value=1.0,
            )

    def test_predicted_is_stored_separately(self, engine, project, design) -> None:
        model_id = "mdl_00000000000000000001"
        predicted = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=DataValueType.PREDICTED,
                value=99.0,
                model_version_id=model_id,
            ),
        )
        assert predicted.value_type is DataValueType.PREDICTED
        assert predicted.model_version_id == model_id
        actual = engine.query_measurements(
            project.project_id, MeasurementQuery(value_type=DataValueType.ACTUAL)
        )
        assert actual.total == 0
        predicted_page = engine.query_measurements(
            project.project_id, MeasurementQuery(value_type=DataValueType.PREDICTED)
        )
        assert predicted_page.total == 1

    def test_actual_and_predicted_coexist_for_one_cell(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=response_id, value=10.0),
        )
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=11.0,
                model_version_id="mdl_00000000000000000002",
            ),
        )
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 2

    def test_malformed_model_id_is_rejected(self, engine, project, design) -> None:
        with pytest.raises(ValidationError):
            engine.register_measurement(
                design[0].combination_id,
                MeasurementCreate(
                    response_id=project.responses["strength"].response_id,
                    value_type=DataValueType.PREDICTED,
                    value=1.0,
                    model_version_id="msr_00000000000000000001",
                ),
            )

    def test_hooks_validate_model_scope(self, engine, new_engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        scopes = {
            "mdl_00000000000000000011": ModelScope(
                project_id=project.project_id, response_ids=frozenset({response_id})
            ),
            "mdl_00000000000000000012": ModelScope(
                project_id="prj_00000000000000000009", response_ids=frozenset({response_id})
            ),
            "mdl_00000000000000000013": ModelScope(
                project_id=project.project_id, response_ids=frozenset()
            ),
        }
        hooked = new_engine(EngineHooks(model_scope=lambda model_id: scopes.get(model_id)))
        combination_id = design[0].combination_id

        with pytest.raises(NotFoundError):
            hooked.register_measurement(
                combination_id,
                MeasurementCreate(
                    response_id=response_id,
                    value_type=DataValueType.PREDICTED,
                    value=1.0,
                    model_version_id="mdl_00000000000000000014",
                ),
            )
        with pytest.raises(ValidationError):
            hooked.register_measurement(
                combination_id,
                MeasurementCreate(
                    response_id=response_id,
                    value_type=DataValueType.PREDICTED,
                    value=1.0,
                    model_version_id="mdl_00000000000000000012",
                ),
            )
        with pytest.raises(ValidationError):
            hooked.register_measurement(
                combination_id,
                MeasurementCreate(
                    response_id=response_id,
                    value_type=DataValueType.PREDICTED,
                    value=1.0,
                    model_version_id="mdl_00000000000000000013",
                ),
            )
        accepted = hooked.register_measurement(
            combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=1.0,
                model_version_id="mdl_00000000000000000011",
            ),
        )
        assert accepted.model_version_id == "mdl_00000000000000000011"

    def test_predicted_cannot_become_actual(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        predicted = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=5.0,
                model_version_id="mdl_00000000000000000003",
            ),
        )
        updated = engine.update_measurement(
            predicted.measurement_id, MeasurementUpdate(value=6.0)
        )
        assert updated.value_type is DataValueType.PREDICTED
        assert updated.model_version_id == "mdl_00000000000000000003"
        assert updated.value == 6.0


class TestMissing:
    def test_missing_records_reason_without_value(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=DataValueType.MISSING,
                missing_reason="sample lost",
            ),
        )
        assert measurement.value is None
        assert measurement.missing_reason == "sample lost"

    def test_missing_cannot_accept_a_value_on_update(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=DataValueType.MISSING,
            ),
        )
        with pytest.raises(ValidationError):
            engine.update_measurement(measurement.measurement_id, MeasurementUpdate(value=1.0))


class TestHistoryAndBulk:
    def test_update_records_before_and_after(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=10.0),
        )
        engine.update_measurement(
            measurement.measurement_id,
            MeasurementUpdate(value=12.0, source_note="re-check"),
        )
        page = engine.get_measurement_history(measurement.measurement_id)
        actions = [entry.action for entry in page.items]
        assert actions == ["update", "create"]
        update_entry = page.items[0]
        assert update_entry.before["value"] == 10.0
        assert update_entry.after["value"] == 12.0
        assert update_entry.after["source_note"] == "re-check"

    def test_delete_measurement_keeps_history(self, engine, project, design) -> None:
        measurement = engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        engine.delete_measurement(measurement.measurement_id)
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 0
        history = engine.get_measurement_history(measurement.measurement_id)
        assert [entry.action for entry in history.items] == ["delete", "create"]

    def test_measurement_history_unknown_is_not_found(self, engine) -> None:
        with pytest.raises(NotFoundError):
            engine.get_measurement_history("msr_00000000000000000009")

    def test_bulk_create_is_atomic_by_default(self, engine, project, design) -> None:
        rows = [
            MeasurementBulkRow(
                combination_id=design[0].combination_id,
                response_id=project.responses["strength"].response_id,
                value=1.0,
            ),
            MeasurementBulkRow(
                combination_id="cmb_00000000000000000000",
                response_id=project.responses["strength"].response_id,
                value=2.0,
            ),
        ]
        with pytest.raises(NotFoundError):
            engine.register_measurements(
                project.project_id, MeasurementBulkCreate(rows=rows)
            )
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 0

    def test_bulk_create_continue_on_error_reports_rows(self, engine, project, design) -> None:
        rows = [
            MeasurementBulkRow(
                combination_id=design[0].combination_id,
                response_id=project.responses["strength"].response_id,
                value=1.0,
            ),
            MeasurementBulkRow(
                combination_id="cmb_00000000000000000000",
                response_id=project.responses["strength"].response_id,
                value=2.0,
            ),
            MeasurementBulkRow(
                combination_id=design[1].combination_id,
                response_id=project.responses["strength"].response_id,
                value=3.0,
            ),
        ]
        result = engine.register_measurements(
            project.project_id,
            MeasurementBulkCreate(rows=rows, continue_on_error=True),
        )
        assert result.committed == 2
        assert len(result.errors) == 1
        assert result.errors[0].row_index == 1
        assert result.errors[0].code == "NOT_FOUND"
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 2

    def test_bulk_create_duplicate_actual_is_reported(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.register_measurement(
            design[0].combination_id, MeasurementCreate(response_id=response_id, value=1.0)
        )
        result = engine.register_measurements(
            project.project_id,
            MeasurementBulkCreate(
                rows=[
                    MeasurementBulkRow(
                        combination_id=design[0].combination_id,
                        response_id=response_id,
                        value=2.0,
                    )
                ],
                continue_on_error=True,
            ),
        )
        assert result.committed == 0
        assert result.errors[0].code == "CONFLICT"

    def test_response_from_another_project_is_rejected(self, engine, project, design) -> None:
        other = engine.create_project(ProjectCreate(name="other"))
        foreign = engine.define_response(other.project_id, ResponseCreate(name="foreign"))
        with pytest.raises(ValidationError):
            engine.register_measurement(
                design[0].combination_id,
                MeasurementCreate(response_id=foreign.response_id, value=1.0),
            )

    def test_query_filters_and_pagination(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        for combination in design[:3]:
            engine.register_measurement(
                combination.combination_id,
                MeasurementCreate(response_id=response_id, value=1.0),
            )
        filtered = engine.query_measurements(
            project.project_id, MeasurementQuery(response_id=response_id, limit=2)
        )
        assert filtered.total == 3
        assert len(filtered.items) == 2


class TestTrainingFrame:
    def test_training_frame_contains_actual_only(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=response_id, value=10.0),
        )
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=999.0,
                model_version_id="mdl_00000000000000000004",
            ),
        )
        frame = engine.build_training_frame(project.project_id)
        assert frame.predicted_measurements_ignored == 1
        row = next(row for row in frame.rows if row.combination_id == design[0].combination_id)
        assert row.responses[response_id] == 10.0
        assert row.measurement_ids[response_id].startswith("msr_")

    def test_training_frame_excludes_excluded_combinations(self, engine, project, design) -> None:
        from backend.core.contracts.dto import CombinationUpdate
        from backend.core.contracts.enums import ExclusionStatus

        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        frame = engine.build_training_frame(project.project_id)
        assert design[0].combination_id in frame.excluded_combination_ids
        assert design[0].combination_id not in {row.combination_id for row in frame.rows}
        with_excluded = engine.build_training_frame(project.project_id, include_excluded=True)
        assert design[0].combination_id in {row.combination_id for row in with_excluded.rows}

    def test_snapshot_without_predicted_excludes_them(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=response_id, value=10.0),
        )
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=11.0,
                model_version_id="mdl_00000000000000000005",
            ),
        )
        snapshot = engine.create_snapshot(
            project.project_id, SnapshotCreateRequest(include_predicted=False)
        )
        assert snapshot.counts.measurement_predicted == 0
        assert snapshot.counts.measurement_actual == 1
        frame = engine.build_training_frame(project.project_id, snapshot_id=snapshot.snapshot_id)
        assert frame.predicted_measurements_ignored == 0
