"""R2 B0.1 — demo (synthetic) database: the real SQLite store for sample data.

WO-R2-B01-0004 §1–§3 requires the synthetic fixture to be *loaded into a real
database*, on a path that is physically separate from the operating database, with
a one-command reset (샘플 초기화) and no fake calculation path. This module owns
that store:

* :func:`demo_paths` resolves the operating DB
  (``<home>/ops/adop0003-r2-ops.sqlite3``, the path ``r2/backend/storage/paths.py``
  opens) and the demo fixture DB (``<home>/demo/demo.sqlite3``) from
  ``R2_DATA_HOME``; the two never share a directory and :func:`assert_demo_target`
  refuses to write sample rows anywhere but the demo directory.
* :func:`load_fixture` writes the committed fixture (``fixtures/dataset.json``) into
  relational tables inside one transaction, and records every load in
  ``demo_load_log`` so an operator can see when the sample was loaded or reset.
* :func:`reset_demo` deletes the demo DB file and reloads the fixture — the
  "샘플 초기화" action of the demo mode.
* :func:`export_dataset` reads the tables back into the *fixture* JSON shape, and
  :func:`verify` proves the round trip against the committed fixture byte for byte
  plus referential integrity, so the demo database can be audited rather than
  trusted.

The store is deliberately not the operating store: it has its own schema version,
its own file, and a guard that refuses to overwrite rows whose origin is not
``sample``. Persisting *user* edits is WO-R2-B01-0001/0002 territory; this module
only guarantees that the demo data lives in a real database and can be reset.

CLI::

    python -m r2.backend.mock.demo_db init
    python -m r2.backend.mock.demo_db reset
    python -m r2.backend.mock.demo_db verify --json
    python -m r2.backend.mock.demo_db status --json
    python -m r2.backend.mock.demo_db export --out r2/backend/mock/fixtures/exported.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..storage.paths import OPS_DATABASE_NAME

FIXTURE_PATH = Path(__file__).with_name("fixtures") / "dataset.json"
DB_SCHEMA_VERSION = "r2-demo-db-1"
SAMPLE_ORIGIN = "sample"
#: The operating database the product store opens (``storage/paths.py``). This module
#: never writes it; the name is shared so the "운영 DB는 생성되지 않았다" check
#: points at the file the product would really use.
OPERATING_DB_NAME = OPS_DATABASE_NAME
OPERATING_DIR_NAME = "ops"
DEMO_DIR_NAME = "demo"
DEMO_DB_NAME = "demo.sqlite3"
SNAPSHOT_NAME = "dataset_from_db.json"

#: Minimum counts the work order fixes for the sample set (WO-R2-B01-0004 §1).
REQUIRED_COUNTS = {
    "parts": 100,
    "observations": 1_224,
    "active_observations": 1_221,
    "products": 8,
    "bom_lines": 46,
    "scenarios": 3,
}


class DemoDatabaseError(RuntimeError):
    """The demo database could not be read, written or verified."""


class DemoIsolationError(DemoDatabaseError):
    """An operation tried to touch a path that is not the isolated demo store."""


# --------------------------------------------------------------------------- paths
@dataclass(frozen=True)
class DemoPaths:
    """Where the operating and demo databases live (WO-R2-B01-0004 §2·§3)."""

    home: Path
    operating_db: Path
    demo_dir: Path
    demo_db: Path
    snapshot: Path

    @property
    def separated(self) -> bool:
        return self.demo_db.resolve() != self.operating_db.resolve() and self.demo_db.parent == self.demo_dir


def demo_paths(home: str | Path | None = None, demo_db: str | Path | None = None) -> DemoPaths:
    """Resolve the demo/operating paths.

    ``R2_DATA_HOME`` sets the data root (default ``<repo>/var/r2``). ``R2_DEMO_DB``
    may point at a specific file; it still has to sit inside ``<home>/demo``.
    The operating database is ``R2_OPERATING_DB`` or
    ``<home>/ops/adop0003-r2-ops.sqlite3`` and is *never* written by this module.
    """

    if home is None:
        home = os.environ.get("R2_DATA_HOME") or Path(__file__).resolve().parents[3] / "var" / "r2"
    home_path = Path(home).expanduser().resolve()
    demo_dir = home_path / DEMO_DIR_NAME
    demo_path = Path(demo_db).expanduser() if demo_db else Path(os.environ.get("R2_DEMO_DB") or demo_dir / DEMO_DB_NAME)
    demo_path = demo_path.resolve()
    operating = os.environ.get("R2_OPERATING_DB") or home_path / OPERATING_DIR_NAME / OPERATING_DB_NAME
    operating_path = Path(operating).expanduser()
    if not operating_path.is_absolute():
        operating_path = (home_path / operating_path).resolve()
    else:
        operating_path = operating_path.resolve()
    return DemoPaths(
        home=home_path,
        operating_db=operating_path,
        demo_dir=demo_dir,
        demo_db=demo_path,
        snapshot=demo_path.parent / SNAPSHOT_NAME,
    )


def _paths_for(path: str | Path | None) -> DemoPaths:
    """Resolve demo paths for a target file: ``<home>/demo/<file>`` implies ``<home>``."""

    if path is None:
        return demo_paths()
    target = Path(path).expanduser().resolve()
    return demo_paths(home=target.parent.parent, demo_db=target)


def assert_demo_target(path: Path, paths: DemoPaths | None = None) -> Path:
    """Refuse to write sample rows outside the isolated demo directory."""

    target = Path(path).expanduser().resolve()
    if paths is not None:
        if target == paths.operating_db.resolve():
            raise DemoIsolationError(
                f"the demo loader must never write the operating database ({target}); "
                "wo-0001/0002 own that file"
            )
        expected_parent = paths.demo_dir.resolve()
    else:
        expected_parent = None
    if expected_parent is not None and target.parent != expected_parent:
        raise DemoIsolationError(
            f"demo database must live in {expected_parent} (got {target.parent}); "
            "sample and operating data may not share a directory"
        )
    if expected_parent is None and target.parent.name != DEMO_DIR_NAME:
        raise DemoIsolationError(
            f"demo database must live in a '{DEMO_DIR_NAME}' directory (got {target.parent}); "
            "sample and operating data may not share a directory"
        )
    if target.name == OPERATING_DB_NAME:
        raise DemoIsolationError("the demo database may not reuse the operating database file name")
    return target


# --------------------------------------------------------------------------- schema
SCHEMA_SQL = """
CREATE TABLE dataset_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE demo_load_log (
    load_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    action              TEXT NOT NULL CHECK (action IN ('init', 'reset', 'reload')),
    loaded_at           TEXT NOT NULL,
    db_schema_version   TEXT NOT NULL,
    fixture_sha256      TEXT NOT NULL,
    dataset_id          TEXT NOT NULL,
    origin              TEXT NOT NULL CHECK (origin = 'sample'),
    parts               INTEGER NOT NULL,
    observations        INTEGER NOT NULL,
    active_observations INTEGER NOT NULL,
    products            INTEGER NOT NULL,
    bom_lines           INTEGER NOT NULL,
    scenarios           INTEGER NOT NULL
);

CREATE TABLE parts (
    part_id                  TEXT PRIMARY KEY,
    code                     TEXT NOT NULL UNIQUE,
    name                     TEXT NOT NULL,
    category                 TEXT NOT NULL,
    default_currency         TEXT NOT NULL,
    default_price_unit       TEXT NOT NULL,
    status                   TEXT NOT NULL,
    origin                   TEXT NOT NULL,
    revision                 INTEGER NOT NULL,
    created_at               TEXT NOT NULL,
    updated_at               TEXT NOT NULL
);

CREATE TABLE spec_definitions (
    part_id      TEXT NOT NULL REFERENCES parts(part_id) ON DELETE CASCADE,
    key          TEXT NOT NULL,
    label        TEXT NOT NULL,
    value_type   TEXT NOT NULL,
    unit         TEXT,
    required     INTEGER NOT NULL CHECK (required IN (0, 1)),
    options_json TEXT NOT NULL DEFAULT '[]',
    min_value    REAL,
    max_value    REAL,
    sort_order   INTEGER NOT NULL,
    PRIMARY KEY (part_id, key)
);

CREATE TABLE price_observations (
    observation_id TEXT PRIMARY KEY,
    part_id        TEXT NOT NULL REFERENCES parts(part_id),
    unit_price     REAL NOT NULL CHECK (unit_price > 0),
    currency       TEXT NOT NULL,
    price_unit     TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    source         TEXT NOT NULL,
    source_ref     TEXT,
    note           TEXT NOT NULL DEFAULT '',
    recorded_at    TEXT NOT NULL,
    revision_no    INTEGER NOT NULL CHECK (revision_no >= 1),
    supersedes     TEXT REFERENCES price_observations(observation_id),
    superseded_by  TEXT,
    state          TEXT NOT NULL,
    origin         TEXT NOT NULL
);

CREATE INDEX ix_observations_part ON price_observations (part_id, state, effective_from DESC);
CREATE INDEX ix_observations_effective ON price_observations (effective_from);

CREATE TABLE observation_specs (
    observation_id TEXT NOT NULL REFERENCES price_observations(observation_id) ON DELETE CASCADE,
    key            TEXT NOT NULL,
    value_type     TEXT NOT NULL CHECK (value_type IN ('int', 'float', 'text')),
    num_value      REAL,
    text_value     TEXT,
    PRIMARY KEY (observation_id, key),
    CHECK (
        (value_type = 'text' AND text_value IS NOT NULL AND num_value IS NULL)
        OR (value_type IN ('int', 'float') AND num_value IS NOT NULL AND text_value IS NULL)
    )
);

CREATE TABLE product_models (
    product_model_id TEXT PRIMARY KEY,
    code             TEXT NOT NULL UNIQUE,
    name             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    currency         TEXT NOT NULL,
    status           TEXT NOT NULL,
    origin           TEXT NOT NULL,
    revision         INTEGER NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE bom_lines (
    bom_line_id      TEXT PRIMARY KEY,
    product_model_id TEXT NOT NULL REFERENCES product_models(product_model_id) ON DELETE CASCADE,
    part_id          TEXT NOT NULL REFERENCES parts(part_id),
    quantity         REAL NOT NULL CHECK (quantity > 0),
    quantity_type    TEXT NOT NULL CHECK (quantity_type IN ('int', 'float')),
    quantity_unit    TEXT NOT NULL,
    price_mode       TEXT NOT NULL,
    fixed_unit_price REAL,
    fixed_currency   TEXT,
    note             TEXT NOT NULL DEFAULT '',
    sort_order       INTEGER NOT NULL,
    CHECK (
        (price_mode = 'fixed' AND fixed_unit_price IS NOT NULL AND fixed_currency IS NOT NULL)
        OR (price_mode <> 'fixed' AND fixed_unit_price IS NULL AND fixed_currency IS NULL)
    )
);

CREATE INDEX ix_bom_part ON bom_lines (part_id);
CREATE INDEX ix_bom_product ON bom_lines (product_model_id, sort_order);

CREATE TABLE bom_line_specs (
    bom_line_id TEXT NOT NULL REFERENCES bom_lines(bom_line_id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value_type  TEXT NOT NULL CHECK (value_type IN ('int', 'float', 'text')),
    num_value   REAL,
    text_value  TEXT,
    PRIMARY KEY (bom_line_id, key),
    CHECK (
        (value_type = 'text' AND text_value IS NOT NULL AND num_value IS NULL)
        OR (value_type IN ('int', 'float') AND num_value IS NOT NULL AND text_value IS NULL)
    )
);

CREATE TABLE scenarios (
    scenario_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL
);

CREATE TABLE scenario_rows (
    row_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scenario_id    TEXT NOT NULL REFERENCES scenarios(scenario_id) ON DELETE CASCADE,
    part_code      TEXT NOT NULL,
    unit_price     REAL NOT NULL CHECK (unit_price > 0),
    currency       TEXT NOT NULL,
    price_unit     TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    source         TEXT NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    sort_order     INTEGER NOT NULL
);

CREATE TABLE scenario_row_specs (
    row_id     INTEGER NOT NULL REFERENCES scenario_rows(row_id) ON DELETE CASCADE,
    key        TEXT NOT NULL,
    value_type TEXT NOT NULL CHECK (value_type IN ('int', 'float', 'text')),
    num_value  REAL,
    text_value TEXT,
    PRIMARY KEY (row_id, key),
    CHECK (
        (value_type = 'text' AND text_value IS NOT NULL AND num_value IS NULL)
        OR (value_type IN ('int', 'float') AND num_value IS NOT NULL AND text_value IS NULL)
    )
);

CREATE VIEW v_active_observations AS
    SELECT observation_id, part_id, unit_price, currency, price_unit, effective_from
    FROM price_observations
    WHERE state = 'active';

CREATE VIEW v_part_price_summary AS
    SELECT part_id,
           COUNT(*) AS observations,
           SUM(CASE WHEN state = 'active' THEN 1 ELSE 0 END) AS active_observations,
           MAX(CASE WHEN state = 'active' THEN effective_from END) AS latest_effective_from
    FROM price_observations
    GROUP BY part_id;
"""

TABLE_ORDER = (
    "scenario_row_specs",
    "scenario_rows",
    "scenarios",
    "bom_line_specs",
    "bom_lines",
    "product_models",
    "observation_specs",
    "price_observations",
    "spec_definitions",
    "parts",
    "dataset_meta",
)


# --------------------------------------------------------------------------- helpers
def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(payload: Any) -> str:
    """Order-independent content hash of a dataset payload."""

    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fixture_bytes(path: str | Path | None = None) -> bytes:
    return Path(path or FIXTURE_PATH).read_bytes()


def fixture_sha256(path: str | Path | None = None) -> str:
    return hashlib.sha256(fixture_bytes(path)).hexdigest()


def load_fixture_json(path: str | Path | None = None) -> dict[str, Any]:
    return json.loads(Path(path or FIXTURE_PATH).read_text(encoding="utf-8"))


def _scalar(value: Any) -> tuple[str, float | None, str | None]:
    """Encode a JSON scalar so the database keeps its declared type."""

    if isinstance(value, bool):  # bool would silently pass as int
        raise DemoDatabaseError("boolean spec values are not part of the R2 contract")
    if isinstance(value, int):
        return "int", float(value), None
    if isinstance(value, float):
        return "float", value, None
    if isinstance(value, str):
        return "text", None, value
    raise DemoDatabaseError(f"unsupported spec value {value!r}")


def _quantity(value: Any) -> tuple[float, str]:
    if isinstance(value, bool):
        raise DemoDatabaseError("boolean quantity is not a number")
    if isinstance(value, int):
        return float(value), "int"
    if isinstance(value, float):
        return value, "float"
    raise DemoDatabaseError(f"unsupported quantity {value!r}")


def _decode_scalar(value_type: str, num_value: float | None, text_value: str | None) -> Any:
    if value_type == "text":
        return text_value
    if value_type == "int":
        return int(num_value)  # type: ignore[arg-type]
    return float(num_value)  # type: ignore[arg-type]


def _rows_by_key(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> dict[str, dict[str, Any]]:
    """Return ``{key: {key: value}}`` for a ``(key, key, value)`` scalar table."""

    out: dict[str, dict[str, Any]] = {}
    for owner, key, value_type, num_value, text_value in conn.execute(sql, tuple(params)):
        out.setdefault(owner, {})[key] = _decode_scalar(value_type, num_value, text_value)
    return out


def connect(path: str | Path) -> sqlite3.Connection:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = DELETE")  # self-contained file: the demo DB is hashable
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
    }


def schema_present(path: str | Path) -> bool:
    target = Path(path)
    if not target.exists():
        return False
    conn = sqlite3.connect(str(target))
    try:
        return "parts" in _table_names(conn) and "dataset_meta" in _table_names(conn)
    finally:
        conn.close()


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)


def _meta(conn: sqlite3.Connection) -> dict[str, str]:
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM dataset_meta")}


def _count(conn: sqlite3.Connection, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        "parts": _count(conn, "SELECT COUNT(*) FROM parts"),
        "observations": _count(conn, "SELECT COUNT(*) FROM price_observations"),
        "active_observations": _count(conn, "SELECT COUNT(*) FROM price_observations WHERE state = 'active'"),
        "products": _count(conn, "SELECT COUNT(*) FROM product_models"),
        "bom_lines": _count(conn, "SELECT COUNT(*) FROM bom_lines"),
        "scenarios": _count(conn, "SELECT COUNT(*) FROM scenarios"),
        "scenario_rows": _count(conn, "SELECT COUNT(*) FROM scenario_rows"),
        "spec_definitions": _count(conn, "SELECT COUNT(*) FROM spec_definitions"),
    }


# --------------------------------------------------------------------------- load
@dataclass(frozen=True)
class DemoLoadResult:
    action: str
    db_path: Path
    fixture_sha256: str
    dataset_id: str
    loaded_at: str
    counts: dict[str, int]
    db_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "db_path": str(self.db_path),
            "fixture_sha256": self.fixture_sha256,
            "dataset_id": self.dataset_id,
            "loaded_at": self.loaded_at,
            "counts": self.counts,
            "db_sha256": self.db_sha256,
        }


def _refuse_non_sample_rows(conn: sqlite3.Connection) -> None:
    """Never clobber a store that already holds anything that is not sample data."""

    tables = _table_names(conn)
    if "parts" not in tables:
        return
    for table in ("parts", "price_observations", "product_models"):
        if table not in tables:
            continue
        try:
            foreign = _count(conn, f"SELECT COUNT(*) FROM {table} WHERE origin <> '{SAMPLE_ORIGIN}'")
        except sqlite3.DatabaseError:
            continue
        if foreign:
            raise DemoIsolationError(
                f"{table} holds {foreign} non-sample rows; the demo store refuses to overwrite "
                "operating data — use a separate R2_DATA_HOME instead"
            )


def _insert_dataset(conn: sqlite3.Connection, dataset: dict[str, Any], *, action: str, checksum: str, source_path: Path) -> DemoLoadResult:
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table in TABLE_ORDER:
            conn.execute(f"DELETE FROM {table}")
        for part in dataset["parts"]:
            conn.execute(
                "INSERT INTO parts (part_id, code, name, category, default_currency, default_price_unit,"
                " status, origin, revision, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    part["part_id"],
                    part["code"],
                    part["name"],
                    part["category"],
                    part["default_currency"],
                    part["default_price_unit"],
                    part["status"],
                    part["origin"],
                    part["revision"],
                    part["created_at"],
                    part["updated_at"],
                ),
            )
            for order, spec in enumerate(part["spec_definitions"]):
                conn.execute(
                    "INSERT INTO spec_definitions (part_id, key, label, value_type, unit, required,"
                    " options_json, min_value, max_value, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        part["part_id"],
                        spec["key"],
                        spec["label"],
                        spec["value_type"],
                        spec.get("unit"),
                        1 if spec.get("required", True) else 0,
                        json.dumps(spec.get("options", []), ensure_ascii=False),
                        spec.get("min_value"),
                        spec.get("max_value"),
                        spec.get("sort_order", order),
                    ),
                )
        for observation in dataset["observations"]:
            conn.execute(
                "INSERT INTO price_observations (observation_id, part_id, unit_price, currency, price_unit,"
                " effective_from, source, source_ref, note, recorded_at, revision_no, supersedes,"
                " superseded_by, state, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    observation["observation_id"],
                    observation["part_id"],
                    float(observation["unit_price"]),
                    observation["currency"],
                    observation["price_unit"],
                    observation["effective_from"],
                    observation["source"],
                    observation.get("source_ref"),
                    observation.get("note", ""),
                    observation["recorded_at"],
                    observation["revision_no"],
                    observation.get("supersedes"),
                    observation.get("superseded_by"),
                    observation["state"],
                    observation["origin"],
                ),
            )
            for key, value in observation["spec_values"].items():
                value_type, num_value, text_value = _scalar(value)
                conn.execute(
                    "INSERT INTO observation_specs (observation_id, key, value_type, num_value, text_value)"
                    " VALUES (?,?,?,?,?)",
                    (observation["observation_id"], key, value_type, num_value, text_value),
                )
        for product in dataset["products"]:
            conn.execute(
                "INSERT INTO product_models (product_model_id, code, name, description, currency, status,"
                " origin, revision, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    product["product_model_id"],
                    product["code"],
                    product["name"],
                    product.get("description", ""),
                    product["currency"],
                    product["status"],
                    product["origin"],
                    product["revision"],
                    product["created_at"],
                    product["updated_at"],
                ),
            )
        for line in dataset["bom_lines"]:
            quantity, quantity_type = _quantity(line["quantity"])
            conn.execute(
                "INSERT INTO bom_lines (bom_line_id, product_model_id, part_id, quantity, quantity_type,"
                " quantity_unit, price_mode, fixed_unit_price, fixed_currency, note, sort_order)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    line["bom_line_id"],
                    line["product_model_id"],
                    line["part_id"],
                    quantity,
                    quantity_type,
                    line["quantity_unit"],
                    line["price_mode"],
                    line.get("fixed_unit_price"),
                    line.get("fixed_currency"),
                    line.get("note", ""),
                    line.get("sort_order", 0),
                ),
            )
            for key, value in line["spec_values"].items():
                value_type, num_value, text_value = _scalar(value)
                conn.execute(
                    "INSERT INTO bom_line_specs (bom_line_id, key, value_type, num_value, text_value)"
                    " VALUES (?,?,?,?,?)",
                    (line["bom_line_id"], key, value_type, num_value, text_value),
                )
        for order, scenario in enumerate(dataset.get("scenarios", [])):
            conn.execute(
                "INSERT INTO scenarios (scenario_id, name, description, sort_order) VALUES (?,?,?,?)",
                (scenario["scenario_id"], scenario["name"], scenario.get("description", ""), order),
            )
            for row_order, row in enumerate(scenario["rows"]):
                cursor = conn.execute(
                    "INSERT INTO scenario_rows (scenario_id, part_code, unit_price, currency, price_unit,"
                    " effective_from, source, note, sort_order) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        scenario["scenario_id"],
                        row["part_code"],
                        float(row["unit_price"]),
                        row["currency"],
                        row["price_unit"],
                        row["effective_from"],
                        row["source"],
                        row.get("note", ""),
                        row_order,
                    ),
                )
                row_id = int(cursor.lastrowid)
                for key, value in row["spec_values"].items():
                    value_type, num_value, text_value = _scalar(value)
                    conn.execute(
                        "INSERT INTO scenario_row_specs (row_id, key, value_type, num_value, text_value)"
                        " VALUES (?,?,?,?,?)",
                        (row_id, key, value_type, num_value, text_value),
                    )
        counts = _counts(conn)
        loaded_at = _iso_now()
        meta = {
            "dataset_id": dataset["dataset_id"],
            "origin": dataset["origin"],
            "generated_at": dataset["generated_at"],
            "seed": str(dataset["seed"]),
            "label": dataset["label"],
            "db_schema_version": DB_SCHEMA_VERSION,
            # content hash: canonical JSON of the payload (order-independent)
            "fixture_content_sha256": checksum,
            # file hash: sha256 of the fixture file bytes the loader read
            "fixture_file_sha256": sha256_file(source_path) if source_path.is_file() else "",
            "fixture_path": str(source_path),
            "loaded_at": loaded_at,
        }
        for key, value in meta.items():
            conn.execute("INSERT INTO dataset_meta (key, value) VALUES (?, ?)", (key, value))
        conn.execute(
            "INSERT INTO demo_load_log (action, loaded_at, db_schema_version, fixture_sha256, dataset_id,"
            " origin, parts, observations, active_observations, products, bom_lines, scenarios)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                action,
                loaded_at,
                DB_SCHEMA_VERSION,
                checksum,
                dataset["dataset_id"],
                dataset["origin"],
                counts["parts"],
                counts["observations"],
                counts["active_observations"],
                counts["products"],
                counts["bom_lines"],
                counts["scenarios"],
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return DemoLoadResult(
        action=action,
        db_path=Path(conn.execute("PRAGMA database_list").fetchone()["file"]),
        fixture_sha256=checksum,
        dataset_id=dataset["dataset_id"],
        loaded_at=loaded_at,
        counts=counts,
        db_sha256="",
    )


def load_fixture(
    path: str | Path | None = None,
    *,
    dataset: dict[str, Any] | None = None,
    fixture_path: str | Path | None = None,
    action: str = "init",
    paths: DemoPaths | None = None,
) -> DemoLoadResult:
    """Write the committed synthetic fixture into the demo database.

    ``path`` is the demo DB file (default ``R2_DEMO_DB`` / ``<home>/demo/demo.sqlite3``).
    The call is transactional and idempotent: loading twice leaves the same rows.
    """

    paths = paths or _paths_for(path)
    target = assert_demo_target(paths.demo_db, paths)
    source = Path(fixture_path or FIXTURE_PATH)
    payload = dataset if dataset is not None else load_fixture_json(source)
    checksum = canonical_hash(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(target)
    try:
        if not schema_present(target):
            create_schema(conn)
        else:
            _refuse_non_sample_rows(conn)
        result = _insert_dataset(conn, payload, action=action, checksum=checksum, source_path=source)
        conn.execute("PRAGMA optimize")
    finally:
        conn.close()
    return DemoLoadResult(
        action=result.action,
        db_path=target,
        fixture_sha256=checksum,
        dataset_id=result.dataset_id,
        loaded_at=result.loaded_at,
        counts=result.counts,
        db_sha256=sha256_file(target),
    )


def reset_demo(
    path: str | Path | None = None,
    *,
    fixture_path: str | Path | None = None,
    paths: DemoPaths | None = None,
) -> DemoLoadResult:
    """샘플 초기화 — delete the demo database file and reload the committed fixture."""

    paths = paths or _paths_for(path)
    target = assert_demo_target(paths.demo_db, paths)
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(target) + suffix)
        if candidate.exists():
            candidate.unlink()
    if paths.snapshot.exists():
        paths.snapshot.unlink()
    return load_fixture(target, fixture_path=fixture_path, action="reset", paths=paths)


# --------------------------------------------------------------------------- export
def export_dataset(path: str | Path | None = None) -> dict[str, Any]:
    """Read the demo database back into the fixture's JSON shape."""

    paths = _paths_for(path)
    target = Path(path or paths.demo_db)
    if not target.exists():
        raise DemoDatabaseError(f"demo database not found: {target} (run init first)")
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    try:
        meta = _meta(conn)
        observation_specs = _rows_by_key(
            conn, "SELECT observation_id, key, value_type, num_value, text_value FROM observation_specs"
        )
        bom_specs = _rows_by_key(
            conn, "SELECT bom_line_id, key, value_type, num_value, text_value FROM bom_line_specs"
        )
        row_specs = _rows_by_key(
            conn,
            "SELECT CAST(row_id AS TEXT), key, value_type, num_value, text_value FROM scenario_row_specs",
        )
        parts: list[dict[str, Any]] = []
        for row in conn.execute("SELECT * FROM parts ORDER BY rowid"):
            definitions = []
            for spec in conn.execute(
                "SELECT * FROM spec_definitions WHERE part_id = ? ORDER BY sort_order, key", (row["part_id"],)
            ):
                entry: dict[str, Any] = {
                    "key": spec["key"],
                    "label": spec["label"],
                    "value_type": spec["value_type"],
                    "required": bool(spec["required"]),
                    "sort_order": spec["sort_order"],
                }
                if spec["unit"] is not None:
                    entry["unit"] = spec["unit"]
                if spec["value_type"] in ("number", "integer"):
                    # integer specs declare integer bounds; numbers keep their float form
                    is_integer = spec["value_type"] == "integer"
                    entry["min_value"] = (
                        int(spec["min_value"]) if is_integer and spec["min_value"] is not None else spec["min_value"]
                    )
                    entry["max_value"] = (
                        int(spec["max_value"]) if is_integer and spec["max_value"] is not None else spec["max_value"]
                    )
                if spec["value_type"] == "category":
                    entry["options"] = json.loads(spec["options_json"])
                definitions.append(entry)
            parts.append(
                {
                    "part_id": row["part_id"],
                    "code": row["code"],
                    "name": row["name"],
                    "category": row["category"],
                    "spec_definitions": definitions,
                    "default_currency": row["default_currency"],
                    "default_price_unit": row["default_price_unit"],
                    "status": row["status"],
                    "origin": row["origin"],
                    "revision": row["revision"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            )
        observations: list[dict[str, Any]] = []
        for row in conn.execute("SELECT * FROM price_observations ORDER BY rowid"):
            observations.append(
                {
                    "observation_id": row["observation_id"],
                    "part_id": row["part_id"],
                    "spec_values": observation_specs.get(row["observation_id"], {}),
                    "unit_price": row["unit_price"],
                    "currency": row["currency"],
                    "price_unit": row["price_unit"],
                    "effective_from": row["effective_from"],
                    "source": row["source"],
                    "source_ref": row["source_ref"],
                    "note": row["note"],
                    "recorded_at": row["recorded_at"],
                    "revision_no": row["revision_no"],
                    "supersedes": row["supersedes"],
                    "superseded_by": row["superseded_by"],
                    "state": row["state"],
                    "origin": row["origin"],
                }
            )
        products: list[dict[str, Any]] = []
        for row in conn.execute("SELECT * FROM product_models ORDER BY rowid"):
            products.append(
                {
                    "product_model_id": row["product_model_id"],
                    "code": row["code"],
                    "name": row["name"],
                    "description": row["description"],
                    "currency": row["currency"],
                    "status": row["status"],
                    "origin": row["origin"],
                    "revision": row["revision"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            )
        bom_lines: list[dict[str, Any]] = []
        for row in conn.execute("SELECT * FROM bom_lines ORDER BY rowid"):
            line: dict[str, Any] = {
                "bom_line_id": row["bom_line_id"],
                "product_model_id": row["product_model_id"],
                "part_id": row["part_id"],
                "spec_values": bom_specs.get(row["bom_line_id"], {}),
                "quantity": int(row["quantity"]) if row["quantity_type"] == "int" else row["quantity"],
                "quantity_unit": row["quantity_unit"],
                "price_mode": row["price_mode"],
                "note": row["note"],
                "sort_order": row["sort_order"],
            }
            if row["price_mode"] == "fixed":
                line["fixed_unit_price"] = row["fixed_unit_price"]
                line["fixed_currency"] = row["fixed_currency"]
            bom_lines.append(line)
        scenarios: list[dict[str, Any]] = []
        for row in conn.execute("SELECT * FROM scenarios ORDER BY sort_order, scenario_id"):
            rows: list[dict[str, Any]] = []
            for scenario_row in conn.execute(
                "SELECT * FROM scenario_rows WHERE scenario_id = ? ORDER BY sort_order, row_id",
                (row["scenario_id"],),
            ):
                rows.append(
                    {
                        "part_code": scenario_row["part_code"],
                        "spec_values": row_specs.get(str(scenario_row["row_id"]), {}),
                        "unit_price": scenario_row["unit_price"],
                        "currency": scenario_row["currency"],
                        "price_unit": scenario_row["price_unit"],
                        "effective_from": scenario_row["effective_from"],
                        "source": scenario_row["source"],
                        "note": scenario_row["note"],
                    }
                )
            scenarios.append(
                {
                    "scenario_id": row["scenario_id"],
                    "name": row["name"],
                    "description": row["description"],
                    "rows": rows,
                }
            )
        return {
            "dataset_id": meta.get("dataset_id", "unknown"),
            "origin": meta.get("origin", SAMPLE_ORIGIN),
            "generated_at": meta.get("generated_at"),
            "seed": int(meta.get("seed", "0")),
            "label": meta.get("label", ""),
            "parts": parts,
            "observations": observations,
            "products": products,
            "bom_lines": bom_lines,
            "scenarios": scenarios,
            "updates": [],
            "snapshots": [],
        }
    finally:
        conn.close()


def export_snapshot(path: str | Path | None = None, out: str | Path | None = None) -> Path:
    """Write the exported dataset next to the demo DB (used by the offline entrypoint)."""

    paths = _paths_for(path)
    target = Path(out or paths.snapshot)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = export_dataset(path)
    body = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False) + "\n"
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(target)
    return target


# --------------------------------------------------------------------------- verify
def verify(path: str | Path | None = None, *, fixture_path: str | Path | None = None) -> dict[str, Any]:
    """Audit the demo database against the committed fixture. Returns a report."""

    paths = _paths_for(path)
    target = Path(path or paths.demo_db)
    checks: list[dict[str, Any]] = []

    def check(check_id: str, ok: bool, detail: Any = "") -> None:
        checks.append({"id": check_id, "ok": bool(ok), "detail": detail})

    if not target.exists():
        return {"ok": False, "db_path": str(target), "checks": [{"id": "demo_db_present", "ok": False, "detail": "missing"}]}

    expected = load_fixture_json(fixture_path)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    try:
        meta = _meta(conn)
        counts = _counts(conn)
        check("demo_db_present", True, str(target))
        check(
            "path_is_isolated",
            target.resolve() != paths.operating_db.resolve() and target.parent == paths.demo_dir.resolve(),
            {"demo_db": str(target), "operating_db": str(paths.operating_db), "demo_dir": str(paths.demo_dir)},
        )
        check("schema_version", meta.get("db_schema_version") == DB_SCHEMA_VERSION, meta.get("db_schema_version"))
        check("origin_is_sample", meta.get("origin") == SAMPLE_ORIGIN, meta.get("origin"))
        fixture_file = Path(fixture_path or FIXTURE_PATH)
        check(
            "fixture_checksum_matches_generated_fixture",
            meta.get("fixture_content_sha256") == canonical_hash(expected),
            {"db": meta.get("fixture_content_sha256"), "fixture": canonical_hash(expected)},
        )
        check(
            "fixture_file_checksum_matches",
            meta.get("fixture_file_sha256") == sha256_file(fixture_file),
            {"db": meta.get("fixture_file_sha256"), "fixture": sha256_file(fixture_file)},
        )
        for key, minimum in REQUIRED_COUNTS.items():
            actual = counts.get(key, 0)
            check(f"count_{key}", actual == minimum, {"expected": minimum, "actual": actual})
        fk_violations = list(conn.execute("PRAGMA foreign_key_check"))
        check("foreign_keys_clean", not fk_violations, fk_violations[:5])
        orphan_bom_part = _count(
            conn,
            "SELECT COUNT(*) FROM bom_lines b LEFT JOIN parts p ON p.part_id = b.part_id WHERE p.part_id IS NULL",
        )
        check("bom_parts_exist", orphan_bom_part == 0, orphan_bom_part)
        orphan_bom_product = _count(
            conn,
            "SELECT COUNT(*) FROM bom_lines b LEFT JOIN product_models m"
            " ON m.product_model_id = b.product_model_id WHERE m.product_model_id IS NULL",
        )
        check("bom_products_exist", orphan_bom_product == 0, orphan_bom_product)
        unknown_observation_specs = _count(
            conn,
            "SELECT COUNT(*) FROM observation_specs s JOIN price_observations o"
            " ON o.observation_id = s.observation_id LEFT JOIN spec_definitions d"
            " ON d.part_id = o.part_id AND d.key = s.key WHERE d.key IS NULL",
        )
        check("observation_spec_keys_declared", unknown_observation_specs == 0, unknown_observation_specs)
        unknown_bom_specs = _count(
            conn,
            "SELECT COUNT(*) FROM bom_line_specs s JOIN bom_lines b ON b.bom_line_id = s.bom_line_id"
            " LEFT JOIN spec_definitions d ON d.part_id = b.part_id AND d.key = s.key WHERE d.key IS NULL",
        )
        check("bom_spec_keys_declared", unknown_bom_specs == 0, unknown_bom_specs)
        bad_currency = _count(
            conn, "SELECT COUNT(*) FROM price_observations WHERE currency NOT GLOB '[A-Z][A-Z][A-Z]'"
        )
        check("currency_shape", bad_currency == 0, bad_currency)
        non_sample = sum(
            _count(conn, f"SELECT COUNT(*) FROM {table} WHERE origin <> 'sample'")
            for table in ("parts", "price_observations", "product_models")
        )
        check("no_non_sample_rows", non_sample == 0, non_sample)
        revision_chain_broken = _count(
            conn,
            "SELECT COUNT(*) FROM price_observations o LEFT JOIN price_observations p"
            " ON p.observation_id = o.supersedes WHERE o.revision_no > 1 AND o.supersedes IS NOT NULL"
            " AND p.observation_id IS NULL",
        )
        check("revision_chain_intact", revision_chain_broken == 0, revision_chain_broken)
        load_log = [
            dict(row)
            for row in conn.execute(
                "SELECT action, loaded_at, fixture_sha256, parts, observations, products, bom_lines, scenarios"
                " FROM demo_load_log ORDER BY load_id"
            )
        ]
        check("load_log_recorded", bool(load_log), load_log[-1] if load_log else None)
    finally:
        conn.close()

    # round trip: DB -> fixture JSON shape, compared byte for byte with the committed fixture
    exported = export_dataset(target)
    body = json.dumps(exported, ensure_ascii=False, indent=1, sort_keys=False) + "\n"
    committed = fixture_bytes(fixture_path).decode("utf-8")
    check(
        "export_is_byte_identical_to_fixture",
        body == committed,
        {"exported_sha256": hashlib.sha256(body.encode()).hexdigest(), "fixture_sha256": hashlib.sha256(committed.encode()).hexdigest()},
    )
    check("export_matches_fixture_structurally", exported == expected, "")
    check("export_canonical_hash", canonical_hash(exported) == canonical_hash(expected), canonical_hash(exported))

    return {
        "ok": all(item["ok"] for item in checks),
        "db_path": str(target),
        "db_sha256": sha256_file(target),
        "demo_dir": str(paths.demo_dir),
        "operating_db": str(paths.operating_db),
        "checks": checks,
        "counts": counts,
    }


def status(path: str | Path | None = None) -> dict[str, Any]:
    """What the demo store currently holds (printed by the launcher and the CLI)."""

    paths = _paths_for(path)
    target = Path(path or paths.demo_db)
    payload: dict[str, Any] = {
        "demo_mode": True,
        "db_path": str(target),
        "demo_dir": str(paths.demo_dir),
        "operating_db": str(paths.operating_db),
        "present": target.exists(),
    }
    if not target.exists():
        return payload
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    try:
        payload["dataset_meta"] = _meta(conn)
        payload["counts"] = _counts(conn)
        payload["loads"] = [
            dict(row)
            for row in conn.execute(
                "SELECT action, loaded_at, parts, observations FROM demo_load_log ORDER BY load_id DESC LIMIT 5"
            )
        ]
    finally:
        conn.close()
    payload["db_sha256"] = sha256_file(target)
    payload["db_bytes"] = target.stat().st_size
    return payload


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADOP0003 R2 B0.1 demo (synthetic) database")
    parser.add_argument("command", choices=("init", "reset", "reload", "export", "verify", "status", "paths"))
    parser.add_argument("--db", default=os.environ.get("R2_DEMO_DB", ""), help="demo DB file (default <home>/demo/demo.sqlite3)")
    parser.add_argument("--home", default=os.environ.get("R2_DATA_HOME", ""), help="data root (default <repo>/var/r2)")
    parser.add_argument("--fixture", default="", help="fixture JSON (default fixtures/dataset.json)")
    parser.add_argument("--out", default="", help="export target for 'export'")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)

    paths = demo_paths(home=args.home or None, demo_db=args.db or None)
    fixture = Path(args.fixture) if args.fixture else None
    try:
        if args.command == "paths":
            payload: Any = {
                "home": str(paths.home),
                "demo_dir": str(paths.demo_dir),
                "demo_db": str(paths.demo_db),
                "operating_db": str(paths.operating_db),
                "snapshot": str(paths.snapshot),
                "separated": paths.separated,
            }
        elif args.command in ("init", "reset", "reload"):
            if args.command == "reset":
                result = reset_demo(paths.demo_db, fixture_path=fixture)
            else:
                result = load_fixture(paths.demo_db, fixture_path=fixture, action="init" if args.command == "init" else "reload")
            export_snapshot(paths.demo_db)
            payload = result.as_dict()
        elif args.command == "export":
            target = export_snapshot(paths.demo_db, out=args.out or None)
            payload = {"snapshot": str(target), "sha256": sha256_file(target)}
        elif args.command == "verify":
            payload = verify(paths.demo_db, fixture_path=fixture)
        else:  # status
            payload = status(paths.demo_db)
    except DemoDatabaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    if args.command == "verify":
        return 0 if payload.get("ok") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
