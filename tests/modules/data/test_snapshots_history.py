"""Snapshots, restore and change history (WO-0001 D05)."""

from __future__ import annotations

import sqlite3

import pytest

from backend.core.contracts.dto import (
    CombinationUpdate,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    ProjectCreate,
    SnapshotCreateRequest,
    SnapshotRestoreRequest,
)
from backend.core.contracts.enums import ExclusionStatus
from backend.core.contracts.errors import NotFoundError, SnapshotMismatchError
from backend.core.contracts.ids import content_hash


def measured(engine, project, design, value: float = 5.0):
    for combination in design:
        engine.register_measurement(
            combination.combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=value),
        )


class TestSnapshots:
    def test_snapshot_counts_and_hash(self, engine, project, design) -> None:
        measured(engine, project, design)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="baseline"))
        assert snapshot.snapshot_id.startswith("snp_")
        assert snapshot.label == "baseline"
        assert snapshot.counts.factor_count == 3
        assert snapshot.counts.response_count == 4
        assert snapshot.counts.combination_count == 12
        assert snapshot.counts.included_combination_count == 12
        assert snapshot.counts.measurement_actual == 12
        assert len(snapshot.content_hash) == 64
        assert snapshot.storage_ref and snapshot.snapshot_id in snapshot.storage_ref

    def test_snapshot_hash_is_reproducible(self, engine, project, design) -> None:
        measured(engine, project, design)
        first = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="a"))
        second = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="b"))
        assert first.content_hash == second.content_hash
        # The stored payload really hashes to the recorded value.
        payload = engine.get_snapshot_payload(first.snapshot_id)
        assert content_hash(payload) == first.content_hash

    def test_snapshot_hash_changes_with_data(self, engine, project, design) -> None:
        first = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="before"))
        measured(engine, project, design)
        second = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="after"))
        assert first.content_hash != second.content_hash

    def test_snapshot_excludes_predicted_when_asked(self, engine, project, design) -> None:
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id,
                value_type=__import__("backend.core.contracts.enums", fromlist=["DataValueType"]).DataValueType.PREDICTED,
                value=1.0,
                model_version_id="mdl_00000000000000000051",
            ),
        )
        without = engine.create_snapshot(
            project.project_id, SnapshotCreateRequest(include_predicted=False)
        )
        with_predicted = engine.create_snapshot(
            project.project_id, SnapshotCreateRequest(include_predicted=True)
        )
        assert without.counts.measurement_predicted == 0
        assert with_predicted.counts.measurement_predicted == 1
        assert without.content_hash != with_predicted.content_hash

    def test_snapshot_lineage_and_listing(self, engine, project, design) -> None:
        first = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="1"))
        second = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="2"))
        third = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="3"))
        assert second.parent_snapshot_id == first.snapshot_id
        assert third.parent_snapshot_id == second.snapshot_id
        page = engine.list_snapshots(project.project_id, limit=2)
        assert page.total == 3
        assert [item.label for item in page.items] == ["3", "2"]
        assert page.has_more is True

    def test_snapshot_is_immutable_in_the_database(self, engine, project, design) -> None:
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="x"))
        with pytest.raises(sqlite3.DatabaseError):
            with engine.db.write() as conn:
                conn.execute(
                    "UPDATE dataset_snapshots SET label = 'changed' WHERE snapshot_id = ?",
                    (snapshot.snapshot_id,),
                )
        assert engine.get_snapshot(snapshot.snapshot_id).label == "x"

    def test_change_history_is_append_only(self, engine, project, design) -> None:
        measured(engine, project, design)
        with pytest.raises(sqlite3.DatabaseError):
            with engine.db.write() as conn:
                conn.execute("UPDATE change_history SET action = 'tampered'")

    def test_unknown_snapshot_lookup_fails(self, engine) -> None:
        with pytest.raises(NotFoundError):
            engine.get_snapshot("snp_00000000000000000009")


class TestRestore:
    def test_restore_dry_run_reports_counts_only(self, engine, project, design) -> None:
        measured(engine, project, design)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        result = engine.restore_snapshot(snapshot.snapshot_id, SnapshotRestoreRequest(dry_run=True))
        assert result.dry_run is True
        assert result.restored_combinations == 12
        assert result.restored_measurements == 12
        assert result.backup_snapshot_id is None

    def test_restore_reverts_changed_values(self, engine, project, design) -> None:
        measured(engine, project, design, value=5.0)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        target = engine.query_measurements(project.project_id, MeasurementQuery(limit=1)).items[0]
        engine.update_measurement(target.measurement_id, MeasurementUpdate(value=7.0))
        assert engine.query_measurements(project.project_id, MeasurementQuery()).items[0].value == 7.0
        result = engine.restore_snapshot(snapshot.snapshot_id, SnapshotRestoreRequest())
        assert result.dry_run is False
        assert result.backup_snapshot_id is not None
        values = [m.value for m in engine.query_measurements(project.project_id, MeasurementQuery(limit=1000)).items]
        assert values and all(value == 5.0 for value in values)

    def test_restore_brings_back_deleted_combinations(self, engine, project, design) -> None:
        measured(engine, project, design)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        engine.delete_combination(design[0].combination_id)
        assert engine.query_combinations(project.project_id, __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery()).total == 11
        engine.restore_snapshot(snapshot.snapshot_id, SnapshotRestoreRequest())
        assert engine.query_combinations(project.project_id, __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery()).total == 12

    def test_restore_creates_backup_snapshot(self, engine, project, design) -> None:
        measured(engine, project, design, value=5.0)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        target = engine.query_measurements(project.project_id, MeasurementQuery(limit=1)).items[0]
        engine.update_measurement(target.measurement_id, MeasurementUpdate(value=9.0))
        result = engine.restore_snapshot(snapshot.snapshot_id, SnapshotRestoreRequest())
        backup = engine.get_snapshot(result.backup_snapshot_id)
        assert backup.label.startswith("pre-restore backup")
        # The backup still holds the pre-restore value, so nothing is lost.
        payload = engine.get_snapshot_payload(backup.snapshot_id)
        values = {m["value"] for m in payload["measurements"]}
        assert 9.0 in values

    def test_restore_without_backup_records_digest_in_history(self, engine, project, design) -> None:
        measured(engine, project, design, value=5.0)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        result = engine.restore_snapshot(
            snapshot.snapshot_id, SnapshotRestoreRequest(create_backup_snapshot=False)
        )
        assert result.backup_snapshot_id is None
        history = engine.get_history(project.project_id, entity_type="dataset", limit=1)
        assert history.items[0].action == "restore"
        assert history.items[0].before["content_hash"]
        assert history.items[0].after["snapshot_id"] == snapshot.snapshot_id

    def test_restore_keeps_history_of_deleted_measurements(self, engine, project, design) -> None:
        measured(engine, project, design)
        snapshot = engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="v1"))
        measurement_id = engine.query_measurements(project.project_id, MeasurementQuery(limit=1)).items[0].measurement_id
        engine.delete_measurement(measurement_id)
        engine.restore_snapshot(snapshot.snapshot_id, SnapshotRestoreRequest())
        history = engine.get_history(project.project_id, entity_type="measurement", limit=1000)
        actions = {entry.action for entry in history.items}
        assert {"create", "delete"} <= actions
        dataset_history = engine.get_history(project.project_id, entity_type="dataset", limit=10)
        assert dataset_history.items[0].action == "restore"

    def test_restore_unknown_snapshot(self, engine) -> None:
        with pytest.raises(NotFoundError):
            engine.restore_snapshot("snp_00000000000000000009", SnapshotRestoreRequest())


class TestHistory:
    def test_revision_increments_on_every_write(self, engine, project, design) -> None:
        start = engine.project_revision(project.project_id)
        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        assert engine.project_revision(project.project_id) == start + 1
        engine.register_measurement(
            design[1].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=1.0),
        )
        assert engine.project_revision(project.project_id) == start + 2

    def test_history_filters(self, engine, project, design) -> None:
        measured(engine, project, design)
        page = engine.get_history(project.project_id, entity_type="measurement", limit=5)
        assert page.total == 12
        assert all(entry.entity_type == "measurement" for entry in page.items)
        only_one = engine.get_history(
            project.project_id, entity_id=page.items[0].entity_id, limit=5
        )
        assert only_one.total == 1

    def test_history_survives_project_deletion(self, engine, project, design) -> None:
        measured(engine, project, design)
        engine.create_snapshot(project.project_id, SnapshotCreateRequest(label="x"))
        engine.delete_project(project.project_id)
        with pytest.raises(NotFoundError):
            engine.get_project(project.project_id)
        history = engine.get_history(project.project_id, limit=1000)
        assert history.total > 0
        assert engine.storage_summary()["tables"]["dataset_snapshots"] == 0
        assert engine.storage_summary()["tables"]["measurements"] == 0

    def test_storage_summary(self, engine, project, design) -> None:
        measured(engine, project, design)
        summary = engine.storage_summary()
        assert summary["tables"]["projects"] == 1
        assert summary["tables"]["combinations"] == 12
        assert summary["tables"]["measurements"] == 12
        assert summary["journal_mode"] in {"wal", "memory"}
        assert summary["schema_version"] >= 1
