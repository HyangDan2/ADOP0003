"""Shared fixtures must satisfy the contract and stay internally consistent."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from backend.core.contracts.dto import CombinationQuery, PredictRequest, SnapshotRestoreRequest
from backend.core.contracts.entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    Measurement,
    ModelVersion,
    PredictionRecord,
    Project,
    Response,
    UpdateJob,
)
from backend.core.contracts.enums import DataValueType, ModelLifecycleStatus
from backend.core.contracts.ids import content_hash

ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = ROOT / "samples" / "mock_fixtures"


def test_fixture_files_exist() -> None:
    for name in ("fixtures.json", "dataset.csv", "dataset.json", "index.json", "README.md"):
        assert (FIXTURES_DIR / name).is_file(), name


def test_fixture_entities_validate(fixtures_document: dict) -> None:
    Project.model_validate(fixtures_document["project"])
    for item in fixtures_document["factors"]:
        Factor.model_validate(item)
    for item in fixtures_document["responses"]:
        Response.model_validate(item)
    for item in fixtures_document["combinations"]:
        Combination.model_validate(item)
    for item in fixtures_document["measurements"]:
        Measurement.model_validate(item)
    for item in fixtures_document["snapshots"]:
        DatasetSnapshot.model_validate(item)
    models = [ModelVersion.model_validate(item) for item in fixtures_document["models"]]
    for item in fixtures_document["predictions"]:
        PredictionRecord.model_validate(item)
    for item in fixtures_document["update_jobs"]:
        UpdateJob.model_validate(item)
    assert {m.version_label for m in models} == {"v1", "v2"}
    assert models[0].status is ModelLifecycleStatus.ACTIVE
    assert models[1].status is ModelLifecycleStatus.CANDIDATE
    assert models[1].parent_model_version_id == models[0].model_version_id


def test_fixture_graph_is_consistent(fixtures_document: dict) -> None:
    factor_ids = {item["factor_id"] for item in fixtures_document["factors"]}
    response_ids = {item["response_id"] for item in fixtures_document["responses"]}
    combination_ids = {item["combination_id"] for item in fixtures_document["combinations"]}
    for combination in fixtures_document["combinations"]:
        assert set(combination["factor_values"]) == factor_ids
    for measurement in fixtures_document["measurements"]:
        assert measurement["combination_id"] in combination_ids
        assert measurement["response_id"] in response_ids
        if measurement["value_type"] == "PREDICTED":
            assert measurement["model_version_id"]


def test_snapshot_hash_matches_its_payload(fixtures_document: dict) -> None:
    snapshot = DatasetSnapshot.model_validate(fixtures_document["snapshots"][0])
    measurements = [
        item
        for item in fixtures_document["measurements"]
        if item["value_type"] != "PREDICTED"
    ]
    payload = {
        "project": fixtures_document["project"],
        "factors": fixtures_document["factors"],
        "responses": fixtures_document["responses"],
        "combinations": fixtures_document["combinations"],
        "measurements": measurements,
    }
    assert content_hash(payload) == snapshot.content_hash
    assert snapshot.counts.measurement_total == len(measurements)
    assert snapshot.counts.measurement_predicted == 0
    assert snapshot.counts.combination_count == len(fixtures_document["combinations"])


def test_predicted_measurements_are_separate(fixtures_document: dict) -> None:
    predicted = [
        item for item in fixtures_document["measurements"] if item["value_type"] == "PREDICTED"
    ]
    actual = [
        item for item in fixtures_document["measurements"] if item["value_type"] == "ACTUAL"
    ]
    missing = [
        item for item in fixtures_document["measurements"] if item["value_type"] == "MISSING"
    ]
    assert len(predicted) == 4
    assert predicted and actual and missing
    assert all(item["model_version_id"] == "mdl_00000000000000000001" for item in predicted)
    assert not any(item.get("model_version_id") for item in actual)


def test_dataset_csv_shape() -> None:
    text = (FIXTURES_DIR / "dataset.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 23
    assert "combination_id" in rows[0]
    assert "viscosity__type" in rows[0]
    assert all(row["viscosity__type"] in {"ACTUAL", "MISSING"} for row in rows)


def test_dataset_json_shape() -> None:
    document = json.loads((FIXTURES_DIR / "dataset.json").read_text(encoding="utf-8"))
    assert document["schema_version"]
    assert isinstance(document["rows"], list)
    assert len(document["rows"]) >= 23


def test_seed_and_snapshot_restore(seeded_engines) -> None:  # type: ignore[no-untyped-def]
    data, regression, adaptive = seeded_engines
    project_id = "prj_00000000000000000001"
    assert data.get_project(project_id).name.startswith("AMRE")
    assert adaptive.get_active_model(project_id) is not None
    result = data.restore_snapshot(
        "snp_00000000000000000001", SnapshotRestoreRequest(dry_run=True)
    )
    assert result.restored_combinations == 24
    model = regression.get_model("mdl_00000000000000000001")
    combination = data.get_combination(
        data.query_combinations(project_id, CombinationQuery(limit=1)).items[0].combination_id
    )
    prediction = regression.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )
    assert prediction.predicted_values
    assert prediction.model_version_id == model.model_version_id


def test_fixture_validation_is_clean(seeded_engines) -> None:  # type: ignore[no-untyped-def]
    data, _, _ = seeded_engines
    report = data.validate_dataset("prj_00000000000000000001")
    assert report.is_valid, [issue for issue in report.issues if issue.severity.value == "error"]
    assert report.coverage.actual_measurements == 148
    assert report.coverage.predicted_measurements == 4
