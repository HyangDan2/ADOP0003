"""R2 B0.1 — SQLite schema (R2 domain) and its forward-only migration list.

R2's own DDL, written from the frozen contract in
``r2/backend/core/contracts/entities.py`` (Part · SpecDefinition ·
PriceObservation · ProductModel · BomLine · UpdateEvent · CostSnapshot ·
PricingModel). The migration *mechanism* is R-02 from the reuse inventory; the
tables are new, because reusing the R1.0 compounding DDL is explicitly excluded
(CO-0005 §0).

Two rules are built into the schema rather than into application code:

* **참조 무결성** — ``PRAGMA foreign_keys`` (see ``db.py``) plus real
  ``REFERENCES`` clauses: an observation or a BOM line cannot name a part that
  does not exist, and an undo record cannot exist without its update event.
* **이력 보존** — confirmed price observations and BOM lines are never physically
  deleted. ``present`` marks the row as no longer effective (a restore that takes
  a wrong entry back out of the working set), and ``voided_by`` says which update
  did it, so the audit trail survives the rollback.
"""

from __future__ import annotations

from .db import Migration

SCHEMA_DESCRIPTION = "R2 B0.1 storage v1 — parts, specs, price observations, models, BOM, snapshots, updates"

_STATEMENTS: tuple[str, ...] = (
    # ---------------------------------------------------------------- meta
    """
    CREATE TABLE IF NOT EXISTS r2_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dataset_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    # --------------------------------------------------------------- parts
    """
    CREATE TABLE IF NOT EXISTS parts (
        part_id             TEXT PRIMARY KEY,
        code                TEXT NOT NULL UNIQUE,
        name                TEXT NOT NULL,
        category            TEXT NOT NULL,
        default_currency    TEXT NOT NULL,
        default_price_unit  TEXT NOT NULL,
        status              TEXT NOT NULL,
        origin              TEXT NOT NULL,
        revision            INTEGER NOT NULL DEFAULT 0,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        present             INTEGER NOT NULL DEFAULT 1
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_r2_parts_category ON parts(category, name)",
    """
    CREATE TABLE IF NOT EXISTS spec_definitions (
        part_id     TEXT NOT NULL REFERENCES parts(part_id) ON DELETE CASCADE,
        spec_key    TEXT NOT NULL,
        label       TEXT NOT NULL,
        value_type  TEXT NOT NULL,
        unit        TEXT,
        required    INTEGER NOT NULL DEFAULT 1,
        options     TEXT NOT NULL DEFAULT '[]',
        min_value   REAL,
        max_value   REAL,
        sort_order  INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (part_id, spec_key)
    )
    """,
    # -------------------------------------------------- price observations
    """
    CREATE TABLE IF NOT EXISTS price_observations (
        observation_id  TEXT PRIMARY KEY,
        part_id         TEXT NOT NULL REFERENCES parts(part_id),
        spec_fingerprint TEXT NOT NULL,
        spec_values     TEXT NOT NULL,
        unit_price      REAL NOT NULL CHECK (unit_price > 0),
        currency        TEXT NOT NULL,
        price_unit      TEXT NOT NULL,
        effective_from  TEXT NOT NULL,
        source          TEXT NOT NULL,
        source_ref      TEXT,
        note            TEXT NOT NULL DEFAULT '',
        recorded_at     TEXT NOT NULL,
        revision_no     INTEGER NOT NULL CHECK (revision_no >= 1),
        supersedes      TEXT,
        superseded_by   TEXT,
        state           TEXT NOT NULL,
        origin          TEXT NOT NULL,
        present         INTEGER NOT NULL DEFAULT 1,
        voided_by       TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_r2_obs_part_spec ON price_observations(part_id, spec_fingerprint)",
    "CREATE INDEX IF NOT EXISTS ix_r2_obs_part_effective ON price_observations(part_id, effective_from)",
    # ------------------------------------------------------------ products
    """
    CREATE TABLE IF NOT EXISTS products (
        product_model_id TEXT PRIMARY KEY,
        code             TEXT NOT NULL UNIQUE,
        name             TEXT NOT NULL,
        description      TEXT NOT NULL DEFAULT '',
        currency         TEXT NOT NULL,
        status           TEXT NOT NULL,
        origin           TEXT NOT NULL,
        revision         INTEGER NOT NULL DEFAULT 0,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        present          INTEGER NOT NULL DEFAULT 1
    )
    """,
    # ------------------------------------------------------------ bom lines
    """
    CREATE TABLE IF NOT EXISTS bom_lines (
        product_model_id TEXT NOT NULL REFERENCES products(product_model_id),
        product_revision INTEGER NOT NULL,
        bom_line_id      TEXT NOT NULL,
        part_id          TEXT NOT NULL REFERENCES parts(part_id),
        spec_values      TEXT NOT NULL,
        quantity         REAL NOT NULL CHECK (quantity > 0),
        quantity_unit    TEXT NOT NULL,
        price_mode       TEXT NOT NULL,
        fixed_unit_price REAL,
        fixed_currency   TEXT,
        note             TEXT NOT NULL DEFAULT '',
        sort_order       INTEGER NOT NULL DEFAULT 0,
        present          INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (product_model_id, product_revision, bom_line_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_r2_bom_part ON bom_lines(part_id)",
    # ------------------------------------------------------------ snapshots
    """
    CREATE TABLE IF NOT EXISTS cost_snapshots (
        snapshot_id         TEXT PRIMARY KEY,
        product_model_id    TEXT NOT NULL,
        computed_at         TEXT NOT NULL,
        trigger             TEXT NOT NULL,
        completeness        TEXT NOT NULL,
        total_material_cost REAL,
        currency            TEXT NOT NULL,
        lines               TEXT NOT NULL,
        note                TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_r2_snapshots_product ON cost_snapshots(product_model_id)",
    # --------------------------------------------------------- update events
    """
    CREATE TABLE IF NOT EXISTS update_events (
        update_id       TEXT PRIMARY KEY,
        at              TEXT NOT NULL,
        kind            TEXT NOT NULL,
        status          TEXT NOT NULL,
        message         TEXT NOT NULL DEFAULT '',
        batch_id        TEXT,
        part_count      INTEGER NOT NULL DEFAULT 0,
        affected_count  INTEGER NOT NULL DEFAULT 0,
        restored_from   TEXT,
        payload         TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_r2_updates_at ON update_events(at)",
    """
    CREATE TABLE IF NOT EXISTS undo_records (
        update_id                TEXT PRIMARY KEY REFERENCES update_events(update_id) ON DELETE CASCADE,
        part_ids                 TEXT NOT NULL,
        observations_before      TEXT NOT NULL,
        created_observation_ids  TEXT NOT NULL,
        bom_before               TEXT NOT NULL
    )
    """,
    # ------------------------------------------------------- pricing models
    """
    CREATE TABLE IF NOT EXISTS pricing_models (
        part_id              TEXT PRIMARY KEY REFERENCES parts(part_id) ON DELETE CASCADE,
        model_id             TEXT NOT NULL,
        algorithm            TEXT NOT NULL,
        feature_keys         TEXT NOT NULL,
        coefficients         TEXT NOT NULL,
        intercept            REAL NOT NULL,
        metrics              TEXT NOT NULL,
        trained_at           TEXT NOT NULL,
        status               TEXT NOT NULL,
        training_fingerprint TEXT NOT NULL,
        n_observations       INTEGER NOT NULL DEFAULT 0,
        rmse                 REAL
    )
    """,
    # -------------------------------------------------------- pending batch
    """
    CREATE TABLE IF NOT EXISTS pending_batch (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        label     TEXT,
        rows      TEXT NOT NULL,
        staged_at TEXT NOT NULL
    )
    """,
)

R2_MIGRATIONS: tuple[Migration, ...] = (
    Migration(version=1, description=SCHEMA_DESCRIPTION, statements=_STATEMENTS),
)

LATEST_SCHEMA_VERSION = R2_MIGRATIONS[-1].version

#: Tables that hold domain rows (used by diagnostics and by the isolation tests).
DOMAIN_TABLES: tuple[str, ...] = (
    "parts",
    "spec_definitions",
    "price_observations",
    "products",
    "bom_lines",
    "cost_snapshots",
    "update_events",
    "undo_records",
    "pricing_models",
    "pending_batch",
)

__all__ = ["R2_MIGRATIONS", "LATEST_SCHEMA_VERSION", "DOMAIN_TABLES", "SCHEMA_DESCRIPTION"]
