"""SQLite DDL and forward-only migrations for the WO-0001 Data Engine.

The schema is intentionally normalised and *strict*: provenance is a column with a
CHECK constraint, an ACTUAL value is unique per (combination, response) at the
database level, and dataset snapshots can never be updated in place. Every
statement is idempotent (``IF NOT EXISTS``) so a migration can be re-run after an
interrupted start.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

ENGINE_SCHEMA_VERSION: Final[str] = "1.0.0"


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    statements: tuple[str, ...]


INITIAL_STATEMENTS: Final[tuple[str, ...]] = (
    # -- bookkeeping ------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS engine_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    # -- projects ---------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS projects (
        project_id       TEXT PRIMARY KEY,
        name             TEXT NOT NULL,
        description      TEXT NOT NULL DEFAULT '',
        is_archived      INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
        schema_version   TEXT NOT NULL,
        contract_version TEXT NOT NULL,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        revision         INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_projects_created ON projects(created_at, project_id)",
    # -- factors ----------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS factors (
        factor_id         TEXT PRIMARY KEY,
        project_id        TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
        name              TEXT NOT NULL,
        display_name      TEXT NOT NULL,
        factor_type       TEXT NOT NULL CHECK (factor_type IN ('categorical', 'continuous')),
        unit              TEXT,
        description       TEXT NOT NULL DEFAULT '',
        range_min         REAL,
        range_max         REAL,
        range_step        REAL,
        discrete_values   TEXT NOT NULL DEFAULT '[]',
        sort_order        INTEGER NOT NULL DEFAULT 0,
        created_at        TEXT NOT NULL,
        updated_at        TEXT NOT NULL,
        revision          INTEGER NOT NULL DEFAULT 0,
        UNIQUE (project_id, name),
        CHECK (
            (factor_type = 'categorical' AND range_min IS NULL AND range_max IS NULL)
            OR (factor_type = 'continuous' AND range_min IS NOT NULL AND range_max IS NOT NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_factors_project ON factors(project_id, sort_order, name)",
    """
    CREATE TABLE IF NOT EXISTS factor_levels (
        level_id    TEXT PRIMARY KEY,
        factor_id   TEXT NOT NULL REFERENCES factors(factor_id) ON DELETE CASCADE,
        label       TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        sort_order  INTEGER NOT NULL DEFAULT 0,
        UNIQUE (factor_id, label)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_levels_factor ON factor_levels(factor_id, sort_order)",
    # -- responses --------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS responses (
        response_id     TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
        name            TEXT NOT NULL,
        display_name    TEXT NOT NULL,
        unit            TEXT,
        constraint_type TEXT NOT NULL CHECK (
            constraint_type IN ('continuous', 'bounded', 'percentage_0_100', 'sum_100_group')
        ),
        min_value       REAL,
        max_value       REAL,
        group_id        TEXT,
        target_value    REAL,
        description     TEXT NOT NULL DEFAULT '',
        sort_order      INTEGER NOT NULL DEFAULT 0,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        revision        INTEGER NOT NULL DEFAULT 0,
        UNIQUE (project_id, name)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_responses_project ON responses(project_id, sort_order, name)",
    # -- combinations -----------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS combinations (
        combination_id   TEXT PRIMARY KEY,
        project_id       TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
        exclusion_status TEXT NOT NULL DEFAULT 'included'
                         CHECK (exclusion_status IN ('included', 'excluded')),
        exclusion_reason TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        revision         INTEGER NOT NULL DEFAULT 0,
        CHECK (
            (exclusion_status = 'excluded' AND exclusion_reason IS NOT NULL)
            OR (exclusion_status = 'included' AND exclusion_reason IS NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_combinations_project ON combinations(project_id, updated_at, combination_id)",
    """
    CREATE TABLE IF NOT EXISTS combination_values (
        combination_id TEXT NOT NULL REFERENCES combinations(combination_id) ON DELETE CASCADE,
        factor_id      TEXT NOT NULL,
        value_number   REAL,
        value_text     TEXT,
        PRIMARY KEY (combination_id, factor_id),
        CHECK (
            (value_number IS NOT NULL AND value_text IS NULL)
            OR (value_number IS NULL AND value_text IS NOT NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_values_factor ON combination_values(factor_id)",
    # -- measurements -----------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS measurements (
        measurement_id   TEXT PRIMARY KEY,
        project_id       TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
        combination_id   TEXT NOT NULL REFERENCES combinations(combination_id) ON DELETE CASCADE,
        response_id      TEXT NOT NULL REFERENCES responses(response_id) ON DELETE CASCADE,
        value_type       TEXT NOT NULL CHECK (value_type IN ('ACTUAL', 'PREDICTED', 'MISSING')),
        value            REAL,
        timestamp        TEXT NOT NULL,
        source_note      TEXT NOT NULL DEFAULT '',
        model_version_id TEXT,
        missing_reason   TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        revision         INTEGER NOT NULL DEFAULT 0,
        CHECK (
            (value_type = 'ACTUAL' AND value IS NOT NULL
             AND model_version_id IS NULL AND missing_reason IS NULL)
            OR (value_type = 'PREDICTED' AND value IS NOT NULL AND model_version_id IS NOT NULL
                AND missing_reason IS NULL)
            OR (value_type = 'MISSING' AND value IS NULL AND model_version_id IS NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_measurements_project ON measurements(project_id, created_at, measurement_id)",
    "CREATE INDEX IF NOT EXISTS ix_measurements_combination ON measurements(combination_id, response_id)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS ux_measurements_actual
        ON measurements(combination_id, response_id)
        WHERE value_type = 'ACTUAL'
    """,
    """
    CREATE TABLE IF NOT EXISTS measurement_repeats (
        measurement_id TEXT NOT NULL REFERENCES measurements(measurement_id) ON DELETE CASCADE,
        ordinal        INTEGER NOT NULL,
        value          REAL NOT NULL,
        PRIMARY KEY (measurement_id, ordinal)
    )
    """,
    # -- snapshots --------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS dataset_snapshots (
        snapshot_id        TEXT PRIMARY KEY,
        project_id         TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
        label              TEXT NOT NULL DEFAULT '',
        created_at         TEXT NOT NULL,
        content_hash       TEXT NOT NULL,
        counts_json        TEXT NOT NULL,
        parent_snapshot_id TEXT,
        storage_ref        TEXT,
        payload_json       TEXT NOT NULL,
        project_revision   INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_snapshots_project ON dataset_snapshots(project_id, created_at)",
    """
    CREATE TRIGGER IF NOT EXISTS trg_snapshots_immutable
        BEFORE UPDATE ON dataset_snapshots
    BEGIN
        SELECT RAISE(ABORT, 'dataset snapshots are immutable');
    END
    """,
    # -- immutable change history ----------------------------------------
    """
    CREATE TABLE IF NOT EXISTS change_history (
        change_id    INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id   TEXT NOT NULL,
        entity_type  TEXT NOT NULL,
        entity_id    TEXT NOT NULL,
        action       TEXT NOT NULL,
        before_json  TEXT,
        after_json   TEXT,
        occurred_at  TEXT NOT NULL,
        actor        TEXT NOT NULL DEFAULT 'data-engine',
        revision     INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_history_project ON change_history(project_id, change_id)",
    "CREATE INDEX IF NOT EXISTS ix_history_entity ON change_history(entity_id, change_id)",
    """
    CREATE TRIGGER IF NOT EXISTS trg_history_immutable
        BEFORE UPDATE ON change_history
    BEGIN
        SELECT RAISE(ABORT, 'change history is append-only');
    END
    """,
)

# ---------------------------------------------------------------------------
# R1.1 (WO-R11-0003) — runtime tables. Forward-only and additive: an R1.0 database
# (schema version 1) upgrades in place on open, and no R1.0 table/column changes.
# ---------------------------------------------------------------------------
RUNTIME_IDEMPOTENCY_STATEMENTS: Final[tuple[str, ...]] = (
    # One client idempotency key -> one update job (Gate B §6 a/e, Gate A §6.9).
    # ``state`` distinguishes a reservation taken before the job exists (crash
    # window: startup purges it) from a bound key that must answer with its job.
    """
    CREATE TABLE IF NOT EXISTS request_idempotency (
        idempotency_key TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL,
        request_digest  TEXT NOT NULL,
        job_id          TEXT,
        state           TEXT NOT NULL CHECK (state IN ('RESERVED', 'BOUND')),
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        CHECK (
            (state = 'RESERVED' AND job_id IS NULL)
            OR (state = 'BOUND' AND job_id IS NOT NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_idempotency_job ON request_idempotency(job_id)",
    "CREATE INDEX IF NOT EXISTS ix_idempotency_project ON request_idempotency(project_id, created_at)",
)

MIGRATIONS: Final[tuple[Migration, ...]] = (
    Migration(version=1, description="initial WO-0001 data engine schema", statements=INITIAL_STATEMENTS),
    Migration(
        version=2,
        description="R1.1 runtime: persistent update-request idempotency keys",
        statements=RUNTIME_IDEMPOTENCY_STATEMENTS,
    ),
)

LATEST_SCHEMA_VERSION: Final[int] = MIGRATIONS[-1].version

__all__ = [
    "ENGINE_SCHEMA_VERSION",
    "Migration",
    "MIGRATIONS",
    "LATEST_SCHEMA_VERSION",
    "INITIAL_STATEMENTS",
    "RUNTIME_IDEMPOTENCY_STATEMENTS",
]
