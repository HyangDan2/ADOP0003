"""R2 B0.1 — SQLite persistence for the four-screen product (Gate B, WO-R2-B01-0001).

Modules
-------
``db``               connection · transaction (WAL, BEGIN IMMEDIATE, SAVEPOINT) · migration
                     runner — ported from the verified R1.0 asset R-01 (`20e96fc`)
``schema``           R2 DDL + forward-only migration list (R-02 mechanism)
``paths``            physical separation of the demo and operational database files
``records``          entity ↔ row mapping, plus the engine state the store commits
``store``            :class:`SqliteStore` — authoritative state, atomic commits, seeding
``persistent_engine`` the reference engine bound to the store (weights rehydration,
                     one transaction per mutating operation)

The frozen contract in ``r2/backend/core/contracts`` and the rules in
``r2/backend/service/{pricing,costing}.py`` are untouched by this package.
"""

from .db import Database, Migration, from_iso, to_iso, utcnow
from .paths import DataMode, StoragePathError, StoragePaths
from .persistent_engine import PersistentCostIntelligenceEngine
from .schema import LATEST_SCHEMA_VERSION, R2_MIGRATIONS
from .store import CommitReport, DataModeMismatchError, DatasetMismatchError, SqliteStore

__all__ = [
    "Database",
    "Migration",
    "from_iso",
    "to_iso",
    "utcnow",
    "DataMode",
    "StoragePaths",
    "StoragePathError",
    "SqliteStore",
    "CommitReport",
    "DataModeMismatchError",
    "DatasetMismatchError",
    "PersistentCostIntelligenceEngine",
    "R2_MIGRATIONS",
    "LATEST_SCHEMA_VERSION",
]
