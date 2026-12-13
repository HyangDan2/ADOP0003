"""CSV / XLSX / JSON import and export (WO-0001 D04)."""

from __future__ import annotations

import base64
import json

import pytest

from backend.core.contracts.dto import (
    CombinationUpdate,
    DatasetExportRequest,
    DatasetImportRequest,
    MeasurementCreate,
    MeasurementQuery,
    ResponseCreate,
)
from backend.core.contracts.enums import DataValueType, DatasetFormat, ExclusionStatus
from backend.core.contracts.errors import ImportFormatError, ValidationError
from backend.modules.data import EngineHooks
from backend.modules.data.datatypes import ModelScope


def export_bytes(engine, project_id, fmt=DatasetFormat.CSV, **kwargs) -> tuple[bytes, object]:
    result = engine.export_dataset(project_id, DatasetExportRequest(format=fmt, **kwargs))
    return base64.b64decode(result.content_base64), result


def import_request(content: bytes, fmt=DatasetFormat.CSV, **kwargs) -> DatasetImportRequest:
    return DatasetImportRequest(
        format=fmt, data_base64=base64.b64encode(content).decode("ascii"), **kwargs
    )


def measured_project(engine, project, design):
    """Measure every response of every combination so a round trip is lossless."""
    for index, combination in enumerate(design):
        engine.register_measurement(
            combination.combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id, value=float(10 + index)
            ),
        )
        engine.register_measurement(
            combination.combination_id,
            MeasurementCreate(
                response_id=project.responses["purity"].response_id, value=float(50 + index)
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
    return project.responses["strength"].response_id


class TestExport:
    def test_csv_export_shape(self, engine, project, design) -> None:
        measured_project(engine, project, design)
        content, result = export_bytes(engine, project.project_id)
        lines = content.decode("utf-8").splitlines()
        header = lines[0].split(",")
        assert header[:3] == ["combination_id", "exclusion_status", "exclusion_reason"]
        assert header[3:6] == ["temp", "ratio", "grade"]
        for response_name in ("strength", "purity", "part_a", "part_b"):
            assert response_name in header
            assert f"{response_name}__type" in header
            assert f"{response_name}__model" in header
        assert len(lines) == 1 + 12
        assert result.row_count == 12
        assert len(result.sha256) == 64
        assert result.filename.endswith(".csv")
        # No BOM, per DATA_FORMAT §4.
        assert not content.startswith(b"\xef\xbb\xbf")

    def test_sha256_covers_file_bytes(self, engine, project, design) -> None:
        import hashlib

        content, result = export_bytes(engine, project.project_id)
        assert result.sha256 == hashlib.sha256(content).hexdigest()

    def test_excluded_and_predicted_are_optional(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        engine.register_measurement(
            design[1].combination_id,
            MeasurementCreate(
                response_id=response_id,
                value_type=DataValueType.PREDICTED,
                value=3.0,
                model_version_id="mdl_00000000000000000021",
            ),
        )
        default, default_result = export_bytes(engine, project.project_id)
        assert default_result.row_count == 11
        assert b"PREDICTED" not in default

        full, full_result = export_bytes(
            engine, project.project_id, include_excluded=True, include_predicted=True
        )
        assert full_result.row_count == 12
        assert b"PREDICTED" in full
        assert b"excluded" in full

    def test_actual_wins_over_predicted_in_one_cell(self, engine, project, design) -> None:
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
                value=99.0,
                model_version_id="mdl_00000000000000000022",
            ),
        )
        content, _ = export_bytes(engine, project.project_id, include_predicted=True)
        lines = content.decode("utf-8").splitlines()
        header = lines[0].split(",")
        rows = [dict(zip(header, line.split(","))) for line in lines[1:]]
        actual = [
            row
            for row in rows
            if row["strength__type"] == "ACTUAL" and row["strength"] == "10.0"
        ]
        assert actual, "the ACTUAL value must be the one exported for a dual-value cell"
        assert all(row["strength__model"] == "" for row in actual)
        assert not any(
            row["strength__type"] == "PREDICTED" and row["strength"] == "10.0" for row in rows
        )

    def test_xlsx_and_json_export(self, engine, project, design) -> None:
        xlsx, xlsx_result = export_bytes(engine, project.project_id, DatasetFormat.XLSX)
        assert xlsx[:2] == b"PK"
        assert xlsx_result.row_count == 12
        document, _ = export_bytes(engine, project.project_id, DatasetFormat.JSON)
        payload = json.loads(document)
        assert payload["schema_version"] == "1.0.0"
        assert payload["contract_version"] == "R1.0"
        assert len(payload["rows"]) == 12
        assert payload["rows"][0]["combination_id"].startswith("cmb_")


class TestImportRoundTrip:
    def test_csv_round_trip_into_same_project_stores_nothing_new(
        self, engine, project, design
    ) -> None:
        measured_project(engine, project, design)
        content, _ = export_bytes(engine, project.project_id)
        before = engine.query_measurements(project.project_id, MeasurementQuery()).total
        result = engine.import_dataset(project.project_id, import_request(content))
        assert result.dry_run is False
        assert result.imported_combinations == 12
        assert result.imported_measurements == 0
        assert result.skipped_rows == 48
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == before

    def test_dry_run_writes_nothing(self, engine, project, design) -> None:
        measured_project(engine, project, design)
        content, _ = export_bytes(engine, project.project_id)
        snapshots_before = engine.list_snapshots(project.project_id).total
        plan = engine.import_dataset(
            project.project_id, import_request(content, dry_run=True, create_snapshot=False)
        )
        assert plan.dry_run is True
        assert plan.snapshot is None
        assert engine.list_snapshots(project.project_id).total == snapshots_before

    def test_csv_round_trip_into_new_project(self, engine, project, design, clone) -> None:
        measured_project(engine, project, design)
        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        content, _ = export_bytes(engine, project.project_id, include_excluded=True)
        target = clone(project, name="csv target")
        result = engine.import_dataset(target.project_id, import_request(content))
        assert result.validation.error_count == 0
        assert result.imported_combinations == 12
        assert result.imported_measurements == 48
        assert engine.query_combinations(target.project_id, __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery()).total == 12
        # Provenance survives: exactly one ACTUAL measurement per cell.
        actual = engine.query_measurements(
            target.project_id, MeasurementQuery(value_type=DataValueType.ACTUAL)
        )
        assert actual.total == 48
        excluded = engine.get_combination(
            engine.query_combinations(
                target.project_id,
                __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(
                    exclusion_status=ExclusionStatus.EXCLUDED
                ),
            ).items[0].combination_id
        )
        assert excluded.exclusion_status is ExclusionStatus.EXCLUDED
        assert excluded.exclusion_reason == "x"

    def test_xlsx_round_trip_into_new_project(self, engine, project, design, clone) -> None:
        measured_project(engine, project, design)
        content, _ = export_bytes(engine, project.project_id, DatasetFormat.XLSX)
        target = clone(project, name="xlsx target")
        result = engine.import_dataset(target.project_id, import_request(content, DatasetFormat.XLSX))
        assert result.validation.error_count == 0
        assert result.imported_combinations == 12
        assert engine.query_measurements(
            target.project_id, MeasurementQuery(value_type=DataValueType.ACTUAL)
        ).total == 48

    def test_json_rows_round_trip(self, engine, project, design, clone) -> None:
        measured_project(engine, project, design)
        content, _ = export_bytes(engine, project.project_id, DatasetFormat.JSON)
        target = clone(project, name="json target")
        result = engine.import_dataset(target.project_id, import_request(content, DatasetFormat.JSON))
        assert result.validation.error_count == 0
        assert result.imported_combinations == 12

    def test_json_combinations_form(self, engine, project) -> None:
        document = {
            "combinations": [
                {
                    "factor_values": {"temp": 100.0, "ratio": 1.0, "grade": "B"},
                    "measurements": [
                        {"response": "strength", "value_type": "ACTUAL", "value": 7.5, "source_note": "batch"}
                    ],
                }
            ]
        }
        content = json.dumps(document).encode("utf-8")
        result = engine.import_dataset(project.project_id, import_request(content, DatasetFormat.JSON))
        assert result.imported_combinations == 1
        assert result.imported_measurements == 1
        measurement = engine.query_measurements(project.project_id, MeasurementQuery()).items[0]
        assert measurement.value == 7.5
        assert measurement.source_note == "batch"


class TestImportValidation:
    def test_missing_factor_column_is_rejected(self, engine, project) -> None:
        content = b"temp,ratio\n100,1\n"
        with pytest.raises(ValidationError):
            engine.import_dataset(project.project_id, import_request(content))

    def test_missing_factor_cell_identifies_the_row(self, engine, project) -> None:
        content = b"temp,ratio,grade\n100,1,A\n,2,B\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        errors = [issue for issue in result.validation.issues if issue.severity.value == "error"]
        assert errors and errors[0].row_index == 1
        assert errors[0].code == "missing_factor_value"
        assert result.skipped_rows == 1
        assert result.imported_combinations == 1

    def test_invalid_level_and_range_are_row_errors(self, engine, project) -> None:
        content = b"temp,ratio,grade\n100,1,A\n999,1,A\n100,1,Z\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        codes = {issue.code for issue in result.validation.issues}
        assert "invalid_factor_value" in codes
        assert result.skipped_rows == 2
        assert result.imported_combinations == 1

    def test_non_numeric_response_value_is_a_row_error(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength\n100,1,A,not-a-number\n120,2,B,12\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "invalid_response_value" in {issue.code for issue in result.validation.issues}
        assert result.imported_measurements == 1

    def test_blank_response_is_recorded_as_missing_with_warning(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength\n100,1,A,\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "missing_value" in {issue.code for issue in result.validation.issues}
        measurement = engine.query_measurements(project.project_id, MeasurementQuery()).items[0]
        assert measurement.value_type is DataValueType.MISSING

    def test_missing_state_cannot_carry_a_value(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength,strength__type\n100,1,A,5,MISSING\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "invalid_missing_value" in {issue.code for issue in result.validation.issues}
        assert result.imported_measurements == 0

    def test_unknown_value_type_is_an_error(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength,strength__type\n100,1,A,5,GUESS\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "invalid_value_type" in {issue.code for issue in result.validation.issues}

    def test_predicted_without_model_is_skipped_with_info(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength,strength__type\n100,1,A,5,PREDICTED\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "predicted_row_without_model" in {issue.code for issue in result.validation.issues}
        assert result.imported_measurements == 0
        assert result.skipped_rows == 1

    def test_predicted_with_model_is_accepted(self, engine, project) -> None:
        content = (
            b"temp,ratio,grade,strength,strength__type,strength__model\n"
            b"100,1,A,5,PREDICTED,mdl_00000000000000000031\n"
        )
        result = engine.import_dataset(project.project_id, import_request(content))
        assert result.validation.error_count == 0
        measurement = engine.query_measurements(project.project_id, MeasurementQuery()).items[0]
        assert measurement.value_type is DataValueType.PREDICTED
        assert measurement.model_version_id == "mdl_00000000000000000031"

    def test_predicted_with_disallowed_model_is_an_error(self, engine, project) -> None:
        engine.hooks = EngineHooks(model_scope=lambda model_id: None)
        content = (
            b"temp,ratio,grade,strength,strength__type,strength__model\n"
            b"100,1,A,5,PREDICTED,mdl_00000000000000000032\n"
        )
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "not_found" in {issue.code for issue in result.validation.issues}
        assert result.imported_measurements == 0

    def test_duplicate_actual_inside_one_file_is_stored_once(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength\n100,1,A,5\n100,1,A,6\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert result.imported_measurements == 1
        assert "duplicate_actual_skipped" in {issue.code for issue in result.validation.issues}
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 1

    def test_column_mapping(self, engine, project) -> None:
        content = b"Temperature,Ratio,Grade,Strength\n100,1,A,9\n"
        mapping = {"Temperature": "temp", "Ratio": "ratio", "Grade": "grade", "Strength": "strength"}
        result = engine.import_dataset(
            project.project_id, import_request(content, column_mapping=mapping)
        )
        assert result.validation.error_count == 0
        assert result.imported_combinations == 1
        assert engine.query_measurements(project.project_id, MeasurementQuery()).items[0].value == 9.0

    def test_exclusion_columns_are_applied(self, engine, project) -> None:
        content = (
            b"temp,ratio,grade,exclusion_status,exclusion_reason\n"
            b"100,1,A,excluded,not needed\n"
        )
        result = engine.import_dataset(project.project_id, import_request(content))
        combination = engine.get_combination(
            engine.query_combinations(
                project.project_id,
                __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(),
            ).items[0].combination_id
        )
        assert combination.exclusion_status is ExclusionStatus.EXCLUDED
        assert combination.exclusion_reason == "not needed"
        assert result.validation.error_count == 0

    def test_excluded_without_reason_warns_and_uses_placeholder(self, engine, project) -> None:
        content = b"temp,ratio,grade,exclusion_status\n100,1,A,excluded\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert "exclusion_reason_missing" in {issue.code for issue in result.validation.issues}
        combination = engine.query_combinations(
            project.project_id,
            __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(),
        ).items[0]
        assert combination.exclusion_reason


class TestImportGuards:
    def test_invalid_base64(self, engine, project) -> None:
        with pytest.raises(ImportFormatError):
            engine.import_dataset(
                project.project_id,
                DatasetImportRequest(format=DatasetFormat.CSV, data_base64="not base64!!"),
            )

    def test_empty_payload(self, engine, project) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            DatasetImportRequest(format=DatasetFormat.CSV, data_base64="")

    def test_oversized_payload(self, engine, project) -> None:
        oversized = base64.b64encode(b"x" * (20 * 1024 * 1024 + 1)).decode("ascii")
        with pytest.raises(ImportFormatError):
            engine.import_dataset(
                project.project_id,
                DatasetImportRequest(format=DatasetFormat.CSV, data_base64=oversized),
            )

    def test_csv_must_be_utf8(self, engine, project) -> None:
        content = b"temp,ratio,grade\n100,1,A\xff\xfe\n"
        with pytest.raises(ImportFormatError):
            engine.import_dataset(project.project_id, import_request(content))

    def test_bad_json_is_a_format_error(self, engine, project) -> None:
        with pytest.raises(ImportFormatError):
            engine.import_dataset(
                project.project_id, import_request(b"{not json", DatasetFormat.JSON)
            )

    def test_import_requires_schema(self, engine) -> None:
        from backend.core.contracts.dto import ProjectCreate

        empty = engine.create_project(ProjectCreate(name="empty"))
        with pytest.raises(ValidationError):
            engine.import_dataset(empty.project_id, import_request(b"a,b\n1,2\n"))

    def test_import_creates_a_snapshot_by_default(self, engine, project) -> None:
        content = b"temp,ratio,grade,strength\n100,1,A,5\n"
        result = engine.import_dataset(project.project_id, import_request(content))
        assert result.snapshot is not None
        assert result.snapshot.label.startswith("import ")
        assert engine.get_snapshot(result.snapshot.snapshot_id).counts.measurement_actual == 1


class TestTemplateAndPreview:
    def test_template_header_and_example_row(self, engine, project) -> None:
        template = engine.build_import_template(project.project_id).decode("utf-8")
        lines = template.splitlines()
        header = lines[0].split(",")
        assert header[:3] == ["combination_id", "exclusion_status", "exclusion_reason"]
        assert header[3:6] == ["temp", "ratio", "grade"]
        example = dict(zip(header, lines[1].split(",")))
        assert example["temp"] == "100.0"
        assert example["ratio"] == "1.0"
        assert example["grade"] == "A"
        assert example["strength"] == ""

    def test_header_only_template_imports_with_info(self, engine, project) -> None:
        template = engine.build_import_template(project.project_id, include_example_row=False)
        result = engine.import_dataset(project.project_id, import_request(template))
        assert result.imported_combinations == 0
        assert "empty_dataset" in {issue.code for issue in result.validation.issues}

    def test_xlsx_template(self, engine, project) -> None:
        template = engine.build_import_template(project.project_id, format=DatasetFormat.XLSX)
        assert template[:2] == b"PK"

    def test_example_row_imports_cleanly(self, engine, project) -> None:
        template = engine.build_import_template(project.project_id)
        result = engine.import_dataset(project.project_id, import_request(template))
        assert result.validation.error_count == 0
        assert result.imported_combinations == 1

    def test_preview_reports_new_existing_and_duplicates(self, engine, project, design) -> None:
        measured_project(engine, project, design)
        content, _ = export_bytes(engine, project.project_id)
        preview = engine.preview_import(project.project_id, import_request(content), row_limit=3)
        assert preview.total_rows == 12
        assert preview.new_combinations == 0
        assert preview.existing_combinations == 12
        assert preview.duplicate_actuals == 48
        assert preview.planned_measurements == 0
        assert preview.skipped_rows == 48
        assert len(preview.rows) == 3
        assert preview.rows[0].combination_id.startswith("cmb_")
        assert preview.rows[0].status == "ok"

    def test_preview_lists_unknown_columns(self, engine, project) -> None:
        content = b"temp,ratio,grade,extra_note\n100,1,A,hello\n"
        preview = engine.preview_import(project.project_id, import_request(content))
        assert preview.unknown_columns == ["extra_note"]

    def test_import_does_not_change_a_clean_dataset(self, engine, project, design) -> None:
        measured_project(engine, project, design)
        before = engine.validate_dataset(project.project_id)
        content, _ = export_bytes(engine, project.project_id, include_excluded=True, include_predicted=True)
        engine.import_dataset(project.project_id, import_request(content))
        after = engine.validate_dataset(project.project_id)
        assert after.coverage.actual_measurements == before.coverage.actual_measurements
        assert after.error_count == before.error_count == 0
