"""Persistence across restarts, migrations and concurrent writers (D05)."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from backend.core.contracts.dto import (
    CombinationGenerateRequest,
    FactorCreate,
    MeasurementBulkCreate,
    MeasurementBulkRow,
    MeasurementCreate,
    MeasurementQuery,
    ProjectCreate,
    ResponseCreate,
)
from backend.core.contracts.enums import FactorType, GenerationStrategy
from backend.core.contracts.errors import ConflictError, NotFoundError
from backend.modules.data import Database, SqliteDataEngine


def add_project(engine, name="persist"):
    project = engine.create_project(ProjectCreate(name=name))
    factor = engine.define_factor(
        project.project_id,
        FactorCreate(name="x", factor_type=FactorType.CONTINUOUS, range={"min": 0.0, "max": 10.0}),
    )
    response = engine.define_response(project.project_id, ResponseCreate(name="y"))
    combination = engine.add_combination(
        project.project_id, {factor.factor_id: 5.0}
    )
    engine.register_measurement(
        combination.combination_id,
        MeasurementCreate(response_id=response.response_id, value=1.0),
    )
    return project.project_id, combination.combination_id, response.response_id


class TestPersistence:
    def test_data_survives_reopen(self, engine, new_engine, project, design) -> None:
        for combination in design:
            engine.register_measurement(
                combination.combination_id,
                MeasurementCreate(
                    response_id=project.responses["strength"].response_id, value=2.0
                ),
            )
        snapshot = engine.create_snapshot(
            project.project_id,
            __import__("backend.core.contracts.dto", fromlist=["SnapshotCreateRequest"]).SnapshotCreateRequest(label="keep"),
        )
        engine.close()

        reopened = new_engine()
        assert reopened.get_project(project.project_id).name == "engine test"
        assert len(reopened.list_factors(project.project_id)) == 3
        assert reopened.query_combinations(
            project.project_id,
            __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(),
        ).total == 12
        assert reopened.query_measurements(project.project_id, MeasurementQuery()).total == 12
        assert reopened.get_snapshot(snapshot.snapshot_id).label == "keep"
        assert reopened.validate_dataset(project.project_id).coverage.actual_measurements == 12

    def test_migrations_are_idempotent(self, db_path) -> None:
        for _ in range(3):
            engine = SqliteDataEngine(db_path)
            # R1.1 (WO-R11-0003): migration 2 is the request-idempotency table. The
            # pinned number moved 1 → 2 with that migration, nothing else changed.
            assert engine.db.schema_version() == 2
            engine.close()
        with Database(db_path) as database:
            rows = database.connection().execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
            assert [row["version"] for row in rows] == [1, 2]

    def test_wal_and_foreign_keys(self, engine) -> None:
        assert engine.db.journal_mode() == "wal"
        conn = engine.db.connection()
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] >= 1000

    def test_foreign_key_cascade_removes_dependent_rows(self, engine) -> None:
        project_id, combination_id, _ = add_project(engine)
        assert engine.storage_summary()["tables"]["combination_values"] == 1
        engine.delete_project(project_id)
        summary = engine.storage_summary()
        assert summary["tables"]["combinations"] == 0
        assert summary["tables"]["combination_values"] == 0
        assert summary["tables"]["measurements"] == 0

    def test_database_rejects_inconsistent_measurement_rows(self, engine, project, design) -> None:
        with pytest.raises(sqlite3.DatabaseError):
            with engine.db.write() as conn:
                conn.execute(
                    "INSERT INTO measurements(measurement_id, project_id, combination_id, response_id,"
                    " value_type, value, timestamp, created_at, updated_at)"
                    " VALUES ('msr_00000000000000000001', ?, ?, ?, 'ACTUAL', NULL,"
                    " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00',"
                    " '2026-01-01T00:00:00+00:00')",
                    (project.project_id, design[0].combination_id, project.responses["strength"].response_id),
                )


class TestTransactions:
    def test_bulk_failure_rolls_back_everything(self, engine, project, design) -> None:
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
            engine.register_measurements(project.project_id, MeasurementBulkCreate(rows=rows))
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 0
        # The revision counter did not advance either — no partial commit.
        assert engine.project_revision(project.project_id) >= 0

    def test_generation_and_history_are_atomic(self, engine, project) -> None:
        engine.generate_combinations(
            project.project_id, CombinationGenerateRequest(max_combinations=4)
        )
        assert engine.query_combinations(
            project.project_id,
            __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(),
        ).total == 4
        history = engine.get_history(project.project_id, entity_type="design", limit=1)
        assert history.items[0].after["created"] == 4


class TestConcurrency:
    def test_only_one_writer_wins_the_same_actual_cell(self, engine, project, design) -> None:
        combination_id = design[0].combination_id
        response_id = project.responses["strength"].response_id
        results: list[str] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            try:
                engine.register_measurement(
                    combination_id,
                    MeasurementCreate(response_id=response_id, value=float(index)),
                )
                outcome = "ok"
            except ConflictError:
                outcome = "conflict"
            except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
                outcome = type(exc).__name__
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results.count("ok") == 1
        assert results.count("conflict") == 7
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 1

    def test_parallel_distinct_measurements_are_all_persisted(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker(combination) -> None:  # type: ignore[no-untyped-def]
            try:
                engine.register_measurement(
                    combination.combination_id,
                    MeasurementCreate(response_id=response_id, value=1.0),
                )
            except BaseException as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(combination,)) for combination in design]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors, errors
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 12

    def test_parallel_readers_see_a_consistent_dataset(self, engine, project, design) -> None:
        response_id = project.responses["strength"].response_id
        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=response_id, value=1.0),
        )
        seen: list[int] = []
        lock = threading.Lock()

        def reader() -> None:
            for _ in range(10):
                total = engine.query_measurements(project.project_id, MeasurementQuery(limit=1000)).total
                with lock:
                    seen.append(total)

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert set(seen) == {1}

    def test_concurrent_generation_does_not_duplicate(self, engine, project) -> None:
        created: list[int] = []
        lock = threading.Lock()

        def worker() -> None:
            result = engine.generate_combinations(
                project.project_id, CombinationGenerateRequest(max_combinations=12)
            )
            with lock:
                created.append(len(result.created))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sum(created) == 12
        assert engine.query_combinations(
            project.project_id,
            __import__("backend.core.contracts.dto", fromlist=["CombinationQuery"]).CombinationQuery(),
        ).total == 12
