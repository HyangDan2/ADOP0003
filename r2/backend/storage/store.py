"""R2 B0.1 — SQLite-backed store for the four screens' state.

This is the persistence layer WO-R2-B01-0001 asks for: the reference engine's
in-memory state (parts · spec definitions · price facts · product models · BOM ·
learned weights · update history · snapshot metadata · undo material) becomes rows
in a real SQLite file, and every mutation is one transaction.

Three properties are guaranteed here, and each has a test in
``tests/r2/test_storage_persistence.py``:

**1. 영속화 (durability).** A commit writes normalised rows. A new process — a new
``SqliteStore`` on the same file — reads the same parts, prices, BOM, history,
snapshots, pending sample batch and (crucially) the *stored* learned weights, so a
restart does not retrain or lose anything.

**2. 원자적 보존 (atomicity).** :meth:`SqliteStore.commit_state` diffs the engine's
working state against the persisted index and writes it inside one
``BEGIN IMMEDIATE … COMMIT`` (see ``db.py``). If any statement fails, the
transaction rolls back, no partial row survives, and the caller re-installs the
engine state from the file. There is no path that leaves prices and history half
applied.

**3. 물리 분리 (isolation).** The file records which mode it belongs to
(``dataset_meta.data_mode``) and refuses to open under the other mode; the sample
dataset can only be seeded into a demo database. See ``paths.py`` for the path
layout that keeps the two files in different directories.

History is append-only: taking an observation or a BOM line out of the working set
(``restore``) marks it ``present = 0`` with the ``voided_by`` update instead of
deleting the row, so the audit trail survives the rollback.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.contracts.dto import PriceInputRow
from ..core.contracts.entities import (
    BomLine,
    CostSnapshot,
    Part,
    PriceObservation,
    PricingModel,
    ProductModel,
    UpdateEvent,
)
from . import records
from .db import Database, to_iso, utcnow
from .paths import DataMode, StoragePaths
from .records import EngineState, UndoRecord
from .schema import DOMAIN_TABLES, LATEST_SCHEMA_VERSION, R2_MIGRATIONS

MODE_KEY = "data_mode"
DATASET_KEY = "dataset_id"

#: Delete order that respects the foreign keys (children before parents).
_DELETE_ORDER = (
    "undo_records",
    "update_events",
    "cost_snapshots",
    "bom_lines",
    "products",
    "price_observations",
    "spec_definitions",
    "pricing_models",
    "pending_batch",
    "parts",
)


class DataModeMismatchError(RuntimeError):
    """A database file was opened under the wrong data mode (demo vs operational)."""


class DatasetMismatchError(RuntimeError):
    """A database already holds a different synthetic dataset than the one offered."""


@dataclass
class CommitReport:
    inserted_or_updated: dict[str, int] = field(default_factory=dict)
    retired: dict[str, int] = field(default_factory=dict)

    @property
    def writes(self) -> int:
        return sum(self.inserted_or_updated.values()) + sum(self.retired.values())

    def as_dict(self) -> dict[str, Any]:
        return {"writes": self.writes, "upserts": dict(self.inserted_or_updated), "retired": dict(self.retired)}


# ---------------------------------------------------------------------------
# upsert statements (one template per table; PK columns are the conflict target)
# ---------------------------------------------------------------------------

_UPSERTS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "parts": (
        "part_id",
        (
            "part_id", "code", "name", "category", "default_currency", "default_price_unit",
            "status", "origin", "revision", "created_at", "updated_at", "present",
        ),
        (),
    ),
    "spec_definitions": (
        "part_id, spec_key",
        (
            "part_id", "spec_key", "label", "value_type", "unit", "required", "options",
            "min_value", "max_value", "sort_order",
        ),
        (),
    ),
    "price_observations": (
        "observation_id",
        (
            "observation_id", "part_id", "spec_fingerprint", "spec_values", "unit_price", "currency",
            "price_unit", "effective_from", "source", "source_ref", "note", "recorded_at",
            "revision_no", "supersedes", "superseded_by", "state", "origin", "present", "voided_by",
        ),
        (),
    ),
    "products": (
        "product_model_id",
        (
            "product_model_id", "code", "name", "description", "currency", "status", "origin",
            "revision", "created_at", "updated_at", "present",
        ),
        (),
    ),
    "bom_lines": (
        "product_model_id, product_revision, bom_line_id",
        (
            "product_model_id", "product_revision", "bom_line_id", "part_id", "spec_values",
            "quantity", "quantity_unit", "price_mode", "fixed_unit_price", "fixed_currency",
            "note", "sort_order", "present",
        ),
        (),
    ),
    "cost_snapshots": (
        "snapshot_id",
        (
            "snapshot_id", "product_model_id", "computed_at", "trigger", "completeness",
            "total_material_cost", "currency", "lines", "note",
        ),
        (),
    ),
    "update_events": (
        "update_id",
        (
            "update_id", "at", "kind", "status", "message", "batch_id", "part_count",
            "affected_count", "restored_from", "payload",
        ),
        (),
    ),
    "undo_records": (
        "update_id",
        ("update_id", "part_ids", "observations_before", "created_observation_ids", "bom_before"),
        (),
    ),
    "pricing_models": (
        "part_id",
        (
            "part_id", "model_id", "algorithm", "feature_keys", "coefficients", "intercept",
            "metrics", "trained_at", "status", "training_fingerprint", "n_observations", "rmse",
        ),
        (),
    ),
    "pending_batch": (
        "singleton",
        ("singleton", "label", "rows", "staged_at"),
        (),
    ),
}


def _upsert_sql(table: str) -> str:
    target, columns, _ = _UPSERTS[table]
    placeholders = ", ".join(f":{column}" for column in columns)
    updates = ", ".join(
        f"{column} = excluded.{column}" for column in columns if column not in _split_target(target)
    )
    return (
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT({target}) DO UPDATE SET {updates}"
    )


def _split_target(target: str) -> set[str]:
    return {part.strip() for part in target.split(",")}


class SqliteStore:
    """One SQLite file as the authoritative state of one data mode."""

    def __init__(self, db: Database, *, mode: DataMode, paths: StoragePaths | None = None) -> None:
        self.db = db
        self.mode = mode
        self.paths = paths
        self.dataset_id: str | None = None
        self._index: dict[str, dict[Any, tuple[Any, int]]] = {}
        self._bom_revision: dict[str, int] = {}
        self._upsert_sql = {table: _upsert_sql(table) for table in _UPSERTS}

    # ------------------------------------------------------------------
    # opening
    # ------------------------------------------------------------------
    @classmethod
    def open(cls, paths: StoragePaths) -> "SqliteStore":
        db = Database(
            paths.database,
            migrations=R2_MIGRATIONS,
            # a guarded path: the R2 code tree is never a database location
            overridable_paths=(Path(__file__).resolve().parents[2],),
        )
        store = cls(db, mode=paths.mode, paths=paths)
        store._ensure_mode_marker()
        store.dataset_id = store.dataset_meta().get(DATASET_KEY)
        store._rebuild_index(store.load_state())
        return store

    @classmethod
    def open_at(
        cls,
        path: str | Path,
        *,
        mode: DataMode | str = DataMode.DEMO,
    ) -> "SqliteStore":
        """Open an explicit file (tests / tools). The mode marker is still enforced."""
        resolved = DataMode(str(mode))
        db = Database(path, migrations=R2_MIGRATIONS)
        store = cls(db, mode=resolved)
        store._ensure_mode_marker()
        store.dataset_id = store.dataset_meta().get(DATASET_KEY)
        store._rebuild_index(store.load_state())
        return store

    def _ensure_mode_marker(self) -> None:
        conn = self.db.connection()
        row = conn.execute("SELECT value FROM dataset_meta WHERE key = ?", (MODE_KEY,)).fetchone()
        if row is None:
            with self.db.write() as tx:
                tx.execute(
                    "INSERT INTO dataset_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                    (MODE_KEY, self.mode.value),
                )
                tx.execute(
                    "INSERT INTO dataset_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                    ("created_at", to_iso(utcnow())),
                )
                Database.write_meta(tx, "storage_mode", self.mode.value)
                Database.write_meta(tx, "schema_version", str(LATEST_SCHEMA_VERSION))
            return
        if row["value"] != self.mode.value:
            raise DataModeMismatchError(
                f"데이터베이스 모드 불일치: 파일은 '{row['value']}' 모드인데 '{self.mode.value}' 모드로 열려 했습니다 "
                f"({self.db.path}). demo와 운영 데이터는 물리적으로 분리되어야 합니다."
            )

    # ------------------------------------------------------------------
    # meta
    # ------------------------------------------------------------------
    def dataset_meta(self) -> dict[str, str]:
        rows = self.db.connection().execute("SELECT key, value FROM dataset_meta ORDER BY key")
        return {row["key"]: row["value"] for row in rows}

    def engine_dataset_meta(self) -> dict[str, Any]:
        """The shape the engine's ``load``/``dataset_info`` expects."""
        meta = self.dataset_meta()
        scenarios = records.loads(meta.get("scenarios", "[]")) if meta.get("scenarios") else []
        return {
            "origin": meta.get("origin", "sample" if self.mode is DataMode.DEMO else "operational"),
            "dataset_id": meta.get(DATASET_KEY, "unknown"),
            "generated_at": meta.get("generated_at"),
            "scenarios": scenarios,
            "label": meta.get("label", ""),
            "seed": meta.get("seed"),
            "data_mode": self.mode.value,
        }

    def _set_dataset_meta(self, values: dict[str, str]) -> None:
        with self.db.write() as tx:
            for key, value in values.items():
                tx.execute(
                    "INSERT INTO dataset_meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )

    # ------------------------------------------------------------------
    # loading
    # ------------------------------------------------------------------
    def has_data(self) -> bool:
        return self.db.count("parts") > 0

    def load_state(self) -> EngineState:
        conn = self.db.connection()
        with self.db.read_transaction():
            parts: dict[str, Part] = {}
            spec_rows: dict[str, list[Any]] = {}
            for row in conn.execute("SELECT * FROM spec_definitions ORDER BY part_id, sort_order"):
                spec_rows.setdefault(row["part_id"], []).append(row)
            for row in conn.execute("SELECT * FROM parts WHERE present = 1 ORDER BY rowid"):
                parts[row["part_id"]] = records.part_from_rows(row, spec_rows.get(row["part_id"], []))

            products: dict[str, ProductModel] = {}
            for row in conn.execute("SELECT * FROM products WHERE present = 1 ORDER BY rowid"):
                products[row["product_model_id"]] = records.product_from_row(row)

            observations = [
                records.observation_from_row(row)
                for row in conn.execute("SELECT * FROM price_observations WHERE present = 1 ORDER BY rowid")
            ]

            bom: dict[str, list[BomLine]] = {product_id: [] for product_id in products}
            for row in conn.execute(
                "SELECT b.* FROM bom_lines b JOIN products p "
                "ON p.product_model_id = b.product_model_id AND p.revision = b.product_revision "
                "WHERE b.present = 1 ORDER BY b.product_model_id, b.sort_order, b.bom_line_id"
            ):
                bom.setdefault(row["product_model_id"], []).append(records.bom_line_from_row(row))

            updates = [
                records.update_event_from_row(row)
                for row in conn.execute("SELECT * FROM update_events ORDER BY at, rowid")
            ]
            snapshots: dict[str, CostSnapshot] = {
                row["snapshot_id"]: records.snapshot_from_row(row)
                for row in conn.execute("SELECT * FROM cost_snapshots ORDER BY rowid")
            }
            undo: dict[str, UndoRecord] = {
                row["update_id"]: UndoRecord.from_row(row)
                for row in conn.execute("SELECT * FROM undo_records ORDER BY rowid")
            }
            pricers: dict[str, PricingModel | None] = {
                part_id: None for part_id in parts
            }
            for row in conn.execute("SELECT * FROM pricing_models"):
                pricers[row["part_id"]] = records.pricing_model_from_row(row)

            pending_row = conn.execute("SELECT * FROM pending_batch WHERE singleton = 1").fetchone()
            pending_rows: list[PriceInputRow] = []
            pending_label: str | None = None
            if pending_row is not None:
                pending_rows = records.pending_rows_from_payload(pending_row["rows"])
                pending_label = pending_row["label"]

        return EngineState(
            parts=parts,
            observations=observations,
            products=products,
            bom=bom,
            updates=updates,
            snapshots=snapshots,
            undo=undo,
            pricers=pricers,
            pending_rows=pending_rows,
            pending_label=pending_label,
        )

    # ------------------------------------------------------------------
    # committing
    # ------------------------------------------------------------------
    def commit_state(self, state: EngineState) -> CommitReport:
        """Write the difference between ``state`` and the file, atomically.

        The index is updated only after the transaction commits, so a failed write
        leaves both the file and the index describing the previous state.
        """
        report = CommitReport()
        new_index = {table: dict(entries) for table, entries in self._index.items()}
        new_bom_revision = dict(self._bom_revision)
        with self.db.write() as conn:
            self._sync(conn, state, new_index, report, new_bom_revision)
        self._index = new_index
        self._bom_revision = new_bom_revision
        return report

    def _sync(
        self,
        conn: sqlite3.Connection,
        state: EngineState,
        index: dict[str, dict[Any, tuple[Any, int]]],
        report: CommitReport,
        bom_revision: dict[str, int],
    ) -> None:
        tables = index.setdefault
        for name in _UPSERTS:
            tables(name, {})

        # -- parts + spec definitions ------------------------------------
        for part in state.parts.values():
            row = records.part_row(part)
            signature = records.short_hash(row)
            if index["parts"].get(part.part_id) != (signature, 1):
                conn.execute(self._upsert_sql["parts"], row)
                index["parts"][part.part_id] = (signature, 1)
                report.inserted_or_updated["parts"] = report.inserted_or_updated.get("parts", 0) + 1
            for spec in records.spec_definition_rows(part):
                key = (spec["part_id"], spec["spec_key"])
                spec_signature = records.short_hash(spec)
                if index["spec_definitions"].get(key) != (spec_signature, 1):
                    conn.execute(self._upsert_sql["spec_definitions"], spec)
                    index["spec_definitions"][key] = (spec_signature, 1)
                    report.inserted_or_updated["spec_definitions"] = (
                        report.inserted_or_updated.get("spec_definitions", 0) + 1
                    )

        # -- price observations (content is immutable per id) ------------
        seen_observations: set[str] = set()
        for obs in state.observations:
            seen_observations.add(obs.observation_id)
            signature = (obs.superseded_by or "", obs.state.value)
            if index["price_observations"].get(obs.observation_id) != (signature, 1):
                conn.execute(self._upsert_sql["price_observations"], records.observation_row(obs))
                index["price_observations"][obs.observation_id] = (signature, 1)
                report.inserted_or_updated["price_observations"] = (
                    report.inserted_or_updated.get("price_observations", 0) + 1
                )
        retired_by = state.updates[-1].update_id if state.updates else None
        for observation_id, (signature, present) in list(index["price_observations"].items()):
            if observation_id in seen_observations or present == 0:
                continue
            conn.execute(
                "UPDATE price_observations SET present = 0, voided_by = ? WHERE observation_id = ?",
                (retired_by, observation_id),
            )
            index["price_observations"][observation_id] = (signature, 0)
            report.retired["price_observations"] = report.retired.get("price_observations", 0) + 1

        # -- product models ----------------------------------------------
        for product in state.products.values():
            row = records.product_row(product)
            signature = records.short_hash(row)
            if index["products"].get(product.product_model_id) != (signature, 1):
                conn.execute(self._upsert_sql["products"], row)
                index["products"][product.product_model_id] = (signature, 1)
                report.inserted_or_updated["products"] = report.inserted_or_updated.get("products", 0) + 1

        # -- BOM lines (kept per product revision) -----------------------
        for product in state.products.values():
            lines = state.bom.get(product.product_model_id, [])
            for line in lines:
                key = (product.product_model_id, product.revision, line.bom_line_id)
                row = records.bom_line_row(line, product_revision=product.revision)
                signature = records.short_hash(row)
                if index["bom_lines"].get(key) != (signature, 1):
                    conn.execute(self._upsert_sql["bom_lines"], row)
                    index["bom_lines"][key] = (signature, 1)
                    report.inserted_or_updated["bom_lines"] = report.inserted_or_updated.get("bom_lines", 0) + 1
            if bom_revision.get(product.product_model_id) != product.revision:
                cursor = conn.execute(
                    "UPDATE bom_lines SET present = 0 WHERE product_model_id = ? "
                    "AND product_revision <> ? AND present = 1",
                    (product.product_model_id, product.revision),
                )
                if cursor.rowcount:
                    report.retired["bom_lines"] = report.retired.get("bom_lines", 0) + cursor.rowcount
                for key, value in list(index["bom_lines"].items()):
                    if key[0] == product.product_model_id and key[1] != product.revision and value[1] == 1:
                        index["bom_lines"][key] = (value[0], 0)
                bom_revision[product.product_model_id] = product.revision

        # -- snapshots (immutable) ---------------------------------------
        for snapshot in state.snapshots.values():
            if snapshot.snapshot_id in index["cost_snapshots"]:
                continue
            conn.execute(self._upsert_sql["cost_snapshots"], records.snapshot_row(snapshot))
            index["cost_snapshots"][snapshot.snapshot_id] = (1, 1)
            report.inserted_or_updated["cost_snapshots"] = (
                report.inserted_or_updated.get("cost_snapshots", 0) + 1
            )

        # -- update history ----------------------------------------------
        for event in state.updates:
            row = records.update_event_row(event)
            signature = records.short_hash(row)
            if index["update_events"].get(event.update_id) != (signature, 1):
                conn.execute(self._upsert_sql["update_events"], row)
                index["update_events"][event.update_id] = (signature, 1)
                report.inserted_or_updated["update_events"] = (
                    report.inserted_or_updated.get("update_events", 0) + 1
                )

        # -- undo material ------------------------------------------------
        for update_id, undo in state.undo.items():
            row = undo.to_row(update_id)
            signature = records.short_hash(row)
            if index["undo_records"].get(update_id) != (signature, 1):
                conn.execute(self._upsert_sql["undo_records"], row)
                index["undo_records"][update_id] = (signature, 1)
                report.inserted_or_updated["undo_records"] = (
                    report.inserted_or_updated.get("undo_records", 0) + 1
                )

        # -- learned weights ---------------------------------------------
        for part_id, model in state.pricers.items():
            if model is None:
                cursor = conn.execute("DELETE FROM pricing_models WHERE part_id = ?", (part_id,))
                if cursor.rowcount:
                    report.retired["pricing_models"] = report.retired.get("pricing_models", 0) + cursor.rowcount
                index["pricing_models"].pop(part_id, None)
                continue
            row = records.pricing_model_row(model)
            signature = (model.model_id, model.trained_at.isoformat(), model.training_fingerprint)
            if index["pricing_models"].get(part_id) != (signature, 1):
                conn.execute(self._upsert_sql["pricing_models"], row)
                index["pricing_models"][part_id] = (signature, 1)
                report.inserted_or_updated["pricing_models"] = (
                    report.inserted_or_updated.get("pricing_models", 0) + 1
                )

        # -- staged sample batch ------------------------------------------
        if state.pending_rows:
            row = {
                "singleton": 1,
                "label": state.pending_label,
                "rows": records.pending_rows_payload(state.pending_rows),
                "staged_at": to_iso(utcnow()),
            }
            signature = records.short_hash(row["rows"])
            if index["pending_batch"].get(1) != (signature, 1):
                conn.execute(self._upsert_sql["pending_batch"], row)
                index["pending_batch"][1] = (signature, 1)
                report.inserted_or_updated["pending_batch"] = (
                    report.inserted_or_updated.get("pending_batch", 0) + 1
                )
        elif index["pending_batch"].get(1, (None, 0))[1] == 1:
            conn.execute("DELETE FROM pending_batch")
            index["pending_batch"].pop(1, None)
            report.retired["pending_batch"] = report.retired.get("pending_batch", 0) + 1

    def _rebuild_index(self, state: EngineState) -> None:
        index: dict[str, dict[Any, tuple[Any, int]]] = {table: {} for table in _UPSERTS}
        for part in state.parts.values():
            index["parts"][part.part_id] = (records.short_hash(records.part_row(part)), 1)
            for spec in records.spec_definition_rows(part):
                index["spec_definitions"][(spec["part_id"], spec["spec_key"])] = (
                    records.short_hash(spec),
                    1,
                )
        for obs in state.observations:
            index["price_observations"][obs.observation_id] = ((obs.superseded_by or "", obs.state.value), 1)
        for product in state.products.values():
            index["products"][product.product_model_id] = (
                records.short_hash(records.product_row(product)),
                1,
            )
            for line in state.bom.get(product.product_model_id, []):
                index["bom_lines"][(product.product_model_id, product.revision, line.bom_line_id)] = (
                    records.short_hash(records.bom_line_row(line, product_revision=product.revision)),
                    1,
                )
            self._bom_revision[product.product_model_id] = product.revision
        for snapshot in state.snapshots.values():
            index["cost_snapshots"][snapshot.snapshot_id] = (1, 1)
        for event in state.updates:
            index["update_events"][event.update_id] = (records.short_hash(records.update_event_row(event)), 1)
        for update_id, undo in state.undo.items():
            index["undo_records"][update_id] = (records.short_hash(undo.to_row(update_id)), 1)
        for part_id, model in state.pricers.items():
            if model is not None:
                index["pricing_models"][part_id] = (
                    (model.model_id, model.trained_at.isoformat(), model.training_fingerprint),
                    1,
                )
        if state.pending_rows:
            index["pending_batch"][1] = (records.short_hash(records.pending_rows_payload(state.pending_rows)), 1)
        self._index = index

    # ------------------------------------------------------------------
    # dataset seeding / reset
    # ------------------------------------------------------------------
    def import_dataset(self, dataset: dict[str, Any]) -> EngineState:
        """Seed the whole synthetic dataset (demo databases only).

        Operational databases refuse this: sample rows must never exist next to real
        rows, and the physical separation is only meaningful if the sample set cannot
        be loaded into the operational file at all.
        """
        if self.mode is not DataMode.DEMO:
            raise DataModeMismatchError(
                "합성(sample) 데이터는 demo 데이터베이스에만 넣을 수 있습니다. "
                f"현재 모드는 '{self.mode.value}' 입니다 ({self.db.path})."
            )
        origin = str(dataset.get("origin", ""))
        if origin != "sample":
            raise ValueError(f"demo 데이터베이스에는 합성 데이터(origin=sample)만 넣을 수 있습니다: origin={origin!r}")
        dataset_id = str(dataset.get("dataset_id", ""))
        if not dataset_id:
            raise ValueError("합성 데이터에 dataset_id가 없습니다.")
        if self.dataset_id and self.dataset_id != dataset_id and self.has_data():
            raise DatasetMismatchError(
                f"이미 다른 합성 데이터셋({self.dataset_id})이 들어 있습니다: {dataset_id} 는 넣을 수 없습니다."
            )

        state = _state_from_dataset(dataset)
        bom_revision: dict[str, int] = {}
        index: dict[str, dict[Any, tuple[Any, int]]] = {table: {} for table in _UPSERTS}
        report = CommitReport()
        with self.db.write() as conn:
            for table in _DELETE_ORDER:
                conn.execute(f"DELETE FROM {table}")
            self._sync(conn, state, index, report, bom_revision)
        self._index = index
        self._bom_revision = bom_revision
        self.dataset_id = dataset_id
        self._set_dataset_meta(
            {
                DATASET_KEY: dataset_id,
                "origin": origin,
                "generated_at": str(dataset.get("generated_at", "")),
                "seed": str(dataset.get("seed", "")),
                "label": str(dataset.get("label", "")),
                "scenarios": records.dumps(dataset.get("scenarios", [])),
                "seeded_at": to_iso(utcnow()),
            }
        )
        return state

    def reset_demo(self, dataset: dict[str, Any]) -> EngineState:
        """Drop every row and re-seed the synthetic dataset (demo mode only)."""
        if self.mode is not DataMode.DEMO:
            raise DataModeMismatchError("샘플 초기화는 demo 모드에서만 가능합니다.")
        return self.import_dataset(dataset)

    # ------------------------------------------------------------------
    # diagnostics
    # ------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        meta = self.dataset_meta()
        counts = {
            table: self.db.count(table, "present = 1" if table in _PRESENT_TABLES else "")
            for table in DOMAIN_TABLES
        }
        return {
            "mode": self.mode.value,
            "database": str(self.db.path),
            "journal_mode": self.db.journal_mode(),
            "schema_version": self.db.schema_version(),
            "foreign_keys": self.db.foreign_keys_enabled(),
            "tables": self.db.table_names(),
            "rows": counts,
            "dataset_id": meta.get(DATASET_KEY),
            "origin": meta.get("origin"),
            "seeded_at": meta.get("seeded_at"),
            "size_bytes": _file_size(self.db.path),
            "wal_bytes": _file_size(self.db.path + "-wal"),
            "migrations": self.db.applied_migrations(),
        }

    def integrity_report(self) -> dict[str, Any]:
        conn = self.db.connection()
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_violations = [dict(row) for row in conn.execute("PRAGMA foreign_key_check")]
        return {"integrity": integrity, "foreign_key_violations": foreign_key_violations}

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "SqliteStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


_PRESENT_TABLES = {"parts", "products", "bom_lines", "price_observations"}


def _file_size(path: str) -> int:
    if path.startswith("file:") or path == ":memory:":
        return 0
    try:
        return int(os.path.getsize(path))
    except OSError:
        return 0


def _state_from_dataset(dataset: dict[str, Any]) -> EngineState:
    parts = {row["part_id"]: Part.model_validate(row) for row in dataset.get("parts", [])}
    products = {
        row["product_model_id"]: ProductModel.model_validate(row) for row in dataset.get("products", [])
    }
    bom: dict[str, list[BomLine]] = {product_id: [] for product_id in products}
    for row in dataset.get("bom_lines", []):
        line = BomLine.model_validate(row)
        bom.setdefault(line.product_model_id, []).append(line)
    observations = [PriceObservation.model_validate(row) for row in dataset.get("observations", [])]
    updates = [UpdateEvent.model_validate(row) for row in dataset.get("updates", [])]
    snapshots = {
        row["snapshot_id"]: CostSnapshot.model_validate(row) for row in dataset.get("snapshots", [])
    }
    return EngineState(
        parts=parts,
        observations=observations,
        products=products,
        bom=bom,
        updates=updates,
        snapshots=snapshots,
        undo={},
        pricers={part_id: None for part_id in parts},
        pending_rows=[],
        pending_label=None,
    )


__all__ = [
    "SqliteStore",
    "CommitReport",
    "DataModeMismatchError",
    "DatasetMismatchError",
    "DataMode",
]
