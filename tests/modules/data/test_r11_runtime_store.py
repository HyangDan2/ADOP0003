"""R1.1 runtime data-layer pieces (WO-R11-0003).

Covers what the brief calls the runtime core of WO-R11-0003 on the data side:

* durable ``idempotency_key`` reservations (one key → one job, race-safe, restart-safe),
* the single-process deployment guard (multi-process SQLite fails clearly; same-process
  re-entry is allowed) and the explicit opt-in that disables the guard,
* bounded write retries when SQLite reports a locked database,
* the R1.0 (schema 1) → R1.1 (schema 2) database migration.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from backend.core.contracts.dto import FactorCreate, ProjectCreate, ResponseCreate
from backend.core.contracts.enums import FactorType
from backend.modules.data import Database, SqliteDataEngine
from backend.modules.data.idempotency import BOUND, RESERVED, UpdateIdempotencyStore
from backend.modules.data.runtime import DeploymentModeError

REPO_ROOT = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------
# idempotency store
# ---------------------------------------------------------------------------
class TestUpdateIdempotencyStore:
    def test_reserve_bind_and_read_back(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            record, owned = store.reserve("key-0001", project_id="prj_a", request_digest="d1")
            assert owned is True
            assert record.state == RESERVED and record.job_id is None
            bound = store.bind("key-0001", "job_0001")
            assert bound.state == BOUND and bound.job_id == "job_0001"
            assert store.get("key-0001").job_id == "job_0001"
            assert store.count() == 1

    def test_a_second_reservation_is_not_owned(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            first, owned = store.reserve("key-0002", project_id="prj_a", request_digest="d1")
            second, owned_again = store.reserve("key-0002", project_id="prj_a", request_digest="d1")
            assert owned is True and owned_again is False
            assert second.request_digest == first.request_digest

    def test_release_only_drops_unbound_reservations(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            store.reserve("key-open", project_id="prj_a", request_digest="d")
            store.reserve("key-bound", project_id="prj_a", request_digest="d")
            store.bind("key-bound", "job_0002")
            assert store.release("key-bound") is False
            assert store.release("key-open") is True
            assert store.get("key-open") is None
            assert store.get("key-bound").job_id == "job_0002"

    def test_purge_reserved_clears_crash_remnants(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            store.reserve("crash-window", project_id="prj_a", request_digest="d")
            store.reserve("kept", project_id="prj_a", request_digest="d")
            store.bind("kept", "job_0003")
            assert store.purge_reserved() == 1
            assert store.get("crash-window") is None
            assert store.get("kept").state == BOUND

    def test_keys_are_durable_across_a_reopen(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            store.reserve("durable", project_id="prj_a", request_digest="digest")
            store.bind("durable", "job_0004")
        with Database(db_path) as database:
            reopened = UpdateIdempotencyStore(database)
            record = reopened.get("durable")
            assert record is not None and record.job_id == "job_0004"
            assert reopened.keys_for_project("prj_a")[0].key == "durable"

    def test_concurrent_reservations_have_exactly_one_winner(self, db_path: Path) -> None:
        with Database(db_path) as database:
            store = UpdateIdempotencyStore(database)
            winners: list[bool] = []
            errors: list[BaseException] = []
            lock = threading.Lock()

            def worker() -> None:
                try:
                    _record, owned = store.reserve(
                        "racing", project_id="prj_a", request_digest="same"
                    )
                    with lock:
                        winners.append(owned)
                except BaseException as exc:  # noqa: BLE001 - surfaced below
                    with lock:
                        errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            assert not errors, errors
            assert winners.count(True) == 1
            assert winners.count(False) == 7


# ---------------------------------------------------------------------------
# deployment mode guard
# ---------------------------------------------------------------------------
_OPEN_IN_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from backend.modules.data import Database
Database(sys.argv[2])
print("opened")
"""


class TestDeploymentMode:
    def test_a_second_process_is_refused_with_an_explanation(self, db_path: Path) -> None:
        with Database(db_path):
            result = subprocess.run(
                [sys.executable, "-c", _OPEN_IN_CHILD, str(REPO_ROOT), str(db_path)],
                capture_output=True,
                text=True,
                timeout=120,
            )
        assert result.returncode != 0
        assert "unsupported deployment mode" in result.stderr
        assert "AMRE_MULTI_PROCESS_SQLITE" in result.stderr

    def test_the_lock_is_released_when_the_owner_closes(self, db_path: Path) -> None:
        with Database(db_path):
            pass
        result = subprocess.run(
            [sys.executable, "-c", _OPEN_IN_CHILD, str(REPO_ROOT), str(db_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert "opened" in result.stdout

    def test_same_process_reentry_is_allowed(self, db_path: Path) -> None:
        first = Database(db_path)
        second = Database(db_path)
        try:
            assert first.deployment_info().mode == "single-process"
            assert second.deployment_info().detail.startswith("re-entrant")
        finally:
            second.close()
            first.close()
        # The lock is gone once every handle in this process closed.
        with Database(db_path) as third:
            assert third.deployment_info().guarded is True

    def test_the_guard_can_be_disabled_explicitly(self, db_path: Path) -> None:
        with Database(db_path):
            result = subprocess.run(
                [sys.executable, "-c", _OPEN_IN_CHILD, str(REPO_ROOT), str(db_path)],
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, "AMRE_MULTI_PROCESS_SQLITE": "1"},
            )
        # The child process ran while this process held the lock, which is only
        # possible because the guard was disabled by the operator.
        assert result.returncode == 0, result.stderr

    def test_in_memory_databases_are_unguarded(self) -> None:
        with Database(":memory:") as database:
            assert database.deployment_info().mode == "in-memory"
            assert database.deployment_info().guarded is False


# ---------------------------------------------------------------------------
# write retries
# ---------------------------------------------------------------------------
class TestWriteRetries:
    def test_a_locked_write_is_retried_until_the_holder_releases(self, db_path: Path) -> None:
        database = Database(db_path, busy_timeout_ms=1000)
        holder_ready = threading.Event()
        release_holder = threading.Event()
        outcomes: list[str] = []

        def holder() -> None:
            conn = database.connection()
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO engine_meta(key, value) VALUES ('holder', '1') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
            holder_ready.set()
            release_holder.wait(10)
            conn.commit()

        def writer() -> None:
            holder_ready.wait(10)
            try:
                with database.write() as conn:
                    conn.execute(
                        "INSERT INTO engine_meta(key, value) VALUES ('writer', '2') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                outcomes.append("ok")
            except BaseException as exc:  # noqa: BLE001 - surfaced below
                outcomes.append(type(exc).__name__)

        holder_thread = threading.Thread(target=holder)
        writer_thread = threading.Thread(target=writer)
        writer_thread.start()
        holder_thread.start()
        try:
            # The writer meets a locked database after busy_timeout (1 s); the holder
            # releases at ~1.5 s, inside the retry budget.
            time.sleep(1.4)
            release_holder.set()
            holder_thread.join(20)
            writer_thread.join(20)
        finally:
            database.close()
        assert outcomes == ["ok"]
        with Database(db_path) as reopened:
            assert reopened.meta("writer") == "2"


# ---------------------------------------------------------------------------
# R1.0 → R1.1 database migration
# ---------------------------------------------------------------------------
def _make_an_r1_0_database(path: Path) -> str:
    """Write a schema-version-1 database with one project, exactly as R1.0 left it."""

    engine = SqliteDataEngine(path)
    project = engine.create_project(ProjectCreate(name="r1.0 project"))
    factor = engine.define_factor(
        project.project_id,
        FactorCreate(
            name="x",
            factor_type=FactorType.CONTINUOUS,
            range={"min": 0.0, "max": 10.0},
        ),
    )
    response = engine.define_response(project.project_id, ResponseCreate(name="y"))
    combination = engine.add_combination(project.project_id, {factor.factor_id: 5.0})
    from backend.core.contracts.dto import MeasurementCreate

    engine.register_measurement(
        combination.combination_id,
        MeasurementCreate(response_id=response.response_id, value=1.0),
    )
    engine.close()

    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE request_idempotency")
        conn.execute("DELETE FROM schema_migrations WHERE version = 2")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    with sqlite3.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert version == 1
    assert "request_idempotency" not in tables
    return project.project_id


class TestSchemaMigration:
    def test_an_r1_0_database_upgrades_in_place_and_keeps_its_data(self, db_path: Path) -> None:
        project_id = _make_an_r1_0_database(db_path)

        with Database(db_path) as database:
            assert database.schema_version() == 2
            versions = [
                row["version"]
                for row in database.connection().execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
            assert versions == [1, 2]
            assert "request_idempotency" in database.table_names()
            assert database.meta("engine_schema_version") == "2"

        engine = SqliteDataEngine(db_path)
        try:
            assert engine.get_project(project_id).name == "r1.0 project"
            assert engine.query_measurements(
                project_id,
                __import__(
                    "backend.core.contracts.dto", fromlist=["MeasurementQuery"]
                ).MeasurementQuery(),
            ).total == 1
            # The R1.1 table is usable straight after the upgrade.
            from backend.modules.data.idempotency import UpdateIdempotencyStore

            store = UpdateIdempotencyStore(engine.db)
            _record, owned = store.reserve(
                "after-upgrade", project_id=project_id, request_digest="d"
            )
            assert owned is True
        finally:
            engine.close()

    def test_the_migration_is_idempotent(self, db_path: Path) -> None:
        _make_an_r1_0_database(db_path)
        for _ in range(3):
            engine = SqliteDataEngine(db_path)
            assert engine.db.schema_version() == 2
            engine.close()
        with Database(db_path) as database:
            count = database.connection().execute(
                "SELECT COUNT(*) AS n FROM schema_migrations"
            ).fetchone()["n"]
            assert count == 2


def test_deployment_error_is_a_runtime_error() -> None:
    # Startup callers catch RuntimeError; the API layer must never see this as a 500.
    assert issubclass(DeploymentModeError, RuntimeError)


def test_r1_0_database_file_is_not_rewritten_by_the_guard(db_path: Path) -> None:
    """The guard is a sibling ``.lock`` file: the database bytes are untouched."""

    _make_an_r1_0_database(db_path)
    before = db_path.read_bytes()
    with Database(db_path):
        pass
    assert db_path.read_bytes() == before
    lock = db_path.with_name(db_path.name + ".lock")
    assert lock.exists()
    assert json.loads(json.dumps({"lock": str(lock)}))["lock"].endswith(".lock")
