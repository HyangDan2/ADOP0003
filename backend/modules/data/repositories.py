"""SQLite repositories: row <-> contract entity mapping for the Data Engine.

Only this module knows SQL. Engines and services own the rules; repositories own
storage. Every write helper expects to run inside ``Database.write()``.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable, Iterator, Sequence

from backend.core.contracts.entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    FactorLevel,
    Measurement,
    NumericRange,
    Project,
    Response,
    SnapshotCounts,
)
from backend.core.contracts.enums import DataValueType, ExclusionStatus
from backend.core.contracts.ids import new_id

from .db import from_iso, to_iso, utcnow

_CHUNK = 400


def _chunks(values: Sequence[Any], size: int = _CHUNK) -> Iterator[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _placeholders(count: int) -> str:
    return ",".join("?" for _ in range(count))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
def insert_project(conn: sqlite3.Connection, project: Project) -> None:
    conn.execute(
        """
        INSERT INTO projects(
            project_id, name, description, is_archived, schema_version,
            contract_version, created_at, updated_at, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            project.project_id,
            project.name,
            project.description,
            int(project.is_archived),
            project.schema_version,
            project.contract_version,
            to_iso(project.created_at),
            to_iso(project.updated_at),
        ),
    )


def _project_from_row(row: sqlite3.Row) -> Project:
    return Project.model_validate(
        {
            "project_id": row["project_id"],
            "name": row["name"],
            "description": row["description"],
            "is_archived": bool(row["is_archived"]),
            "schema_version": row["schema_version"],
            "contract_version": row["contract_version"],
            "created_at": from_iso(row["created_at"]),
            "updated_at": from_iso(row["updated_at"]),
        }
    )


def fetch_project(conn: sqlite3.Connection, project_id: str) -> Project | None:
    row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
    return _project_from_row(row) if row else None


def update_project_row(conn: sqlite3.Connection, project: Project) -> None:
    conn.execute(
        """
        UPDATE projects
           SET name = ?, description = ?, is_archived = ?, updated_at = ?
         WHERE project_id = ?
        """,
        (
            project.name,
            project.description,
            int(project.is_archived),
            to_iso(project.updated_at),
            project.project_id,
        ),
    )


def delete_project_row(conn: sqlite3.Connection, project_id: str) -> None:
    # Snapshot triggers block UPDATE only; DELETE cascades from the project.
    conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))


def page_projects(
    conn: sqlite3.Connection, *, limit: int, offset: int, include_archived: bool
) -> tuple[list[Project], int]:
    where = "" if include_archived else "WHERE is_archived = 0"
    total = int(conn.execute(f"SELECT COUNT(*) AS n FROM projects {where}").fetchone()["n"])
    rows = conn.execute(
        f"SELECT * FROM projects {where} ORDER BY created_at ASC, project_id ASC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    return [_project_from_row(row) for row in rows], total


def bump_revision(conn: sqlite3.Connection, project_id: str) -> int:
    conn.execute(
        "UPDATE projects SET revision = revision + 1, updated_at = ? WHERE project_id = ?",
        (to_iso(utcnow()), project_id),
    )
    row = conn.execute("SELECT revision FROM projects WHERE project_id = ?", (project_id,)).fetchone()
    return int(row["revision"]) if row else 0


def project_revision(conn: sqlite3.Connection, project_id: str) -> int:
    row = conn.execute("SELECT revision FROM projects WHERE project_id = ?", (project_id,)).fetchone()
    return int(row["revision"]) if row else 0


def project_counts(conn: sqlite3.Connection, project_id: str) -> SnapshotCounts:
    factor_count = int(
        conn.execute("SELECT COUNT(*) AS n FROM factors WHERE project_id = ?", (project_id,)).fetchone()["n"]
    )
    response_count = int(
        conn.execute("SELECT COUNT(*) AS n FROM responses WHERE project_id = ?", (project_id,)).fetchone()["n"]
    )
    combo_rows = conn.execute(
        "SELECT exclusion_status, COUNT(*) AS n FROM combinations WHERE project_id = ? GROUP BY exclusion_status",
        (project_id,),
    ).fetchall()
    by_status = {row["exclusion_status"]: int(row["n"]) for row in combo_rows}
    combination_count = sum(by_status.values())
    included = by_status.get(ExclusionStatus.INCLUDED.value, 0)
    type_rows = conn.execute(
        "SELECT value_type, COUNT(*) AS n FROM measurements WHERE project_id = ? GROUP BY value_type",
        (project_id,),
    ).fetchall()
    by_type = {row["value_type"]: int(row["n"]) for row in type_rows}
    return SnapshotCounts(
        factor_count=factor_count,
        response_count=response_count,
        combination_count=combination_count,
        included_combination_count=included,
        excluded_combination_count=combination_count - included,
        measurement_total=sum(by_type.values()),
        measurement_actual=by_type.get(DataValueType.ACTUAL.value, 0),
        measurement_predicted=by_type.get(DataValueType.PREDICTED.value, 0),
        measurement_missing=by_type.get(DataValueType.MISSING.value, 0),
    )


# ---------------------------------------------------------------------------
# factors
# ---------------------------------------------------------------------------
def insert_factor(conn: sqlite3.Connection, factor: Factor) -> None:
    numeric = factor.range
    conn.execute(
        """
        INSERT INTO factors(
            factor_id, project_id, name, display_name, factor_type, unit, description,
            range_min, range_max, range_step, discrete_values, sort_order,
            created_at, updated_at, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            factor.factor_id,
            factor.project_id,
            factor.name,
            factor.display_name,
            factor.factor_type.value,
            factor.unit,
            factor.description,
            numeric.min if numeric else None,
            numeric.max if numeric else None,
            numeric.step if numeric else None,
            _json([float(value) for value in factor.discrete_values]),
            factor.order,
            to_iso(factor.created_at),
            to_iso(factor.updated_at),
        ),
    )
    insert_factor_levels(conn, factor.levels)


def insert_factor_levels(conn: sqlite3.Connection, levels: Iterable[FactorLevel]) -> None:
    conn.executemany(
        """
        INSERT INTO factor_levels(level_id, factor_id, label, description, sort_order)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (level.level_id, level.factor_id, level.label, level.description, level.order)
            for level in levels
        ],
    )


def _level_from_row(row: sqlite3.Row) -> FactorLevel:
    return FactorLevel(
        level_id=row["level_id"],
        factor_id=row["factor_id"],
        label=row["label"],
        description=row["description"],
        order=int(row["sort_order"]),
    )


def _factor_from_row(row: sqlite3.Row, levels: list[FactorLevel]) -> Factor:
    numeric = None
    if row["range_min"] is not None and row["range_max"] is not None:
        numeric = NumericRange.model_validate(
            {
                "min": row["range_min"],
                "max": row["range_max"],
                "step": row["range_step"],
            }
        )
    return Factor.model_validate(
        {
            "factor_id": row["factor_id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "display_name": row["display_name"],
            "factor_type": row["factor_type"],
            "unit": row["unit"],
            "description": row["description"],
            "levels": [level.model_dump() for level in levels],
            "range": numeric.model_dump() if numeric else None,
            "discrete_values": json.loads(row["discrete_values"] or "[]"),
            "order": int(row["sort_order"]),
            "created_at": from_iso(row["created_at"]),
            "updated_at": from_iso(row["updated_at"]),
        }
    )


def fetch_factors(conn: sqlite3.Connection, project_id: str) -> list[Factor]:
    rows = conn.execute(
        "SELECT * FROM factors WHERE project_id = ? ORDER BY sort_order ASC, name ASC, factor_id ASC",
        (project_id,),
    ).fetchall()
    if not rows:
        return []
    factor_ids = [row["factor_id"] for row in rows]
    levels: dict[str, list[FactorLevel]] = {factor_id: [] for factor_id in factor_ids}
    for chunk in _chunks(factor_ids):
        level_rows = conn.execute(
            f"SELECT * FROM factor_levels WHERE factor_id IN ({_placeholders(len(chunk))}) "
            "ORDER BY sort_order ASC, label ASC, level_id ASC",
            tuple(chunk),
        ).fetchall()
        for level_row in level_rows:
            levels[level_row["factor_id"]].append(_level_from_row(level_row))
    return [_factor_from_row(row, levels[row["factor_id"]]) for row in rows]


def fetch_factor(conn: sqlite3.Connection, factor_id: str) -> Factor | None:
    row = conn.execute("SELECT * FROM factors WHERE factor_id = ?", (factor_id,)).fetchone()
    if row is None:
        return None
    level_rows = conn.execute(
        "SELECT * FROM factor_levels WHERE factor_id = ? ORDER BY sort_order ASC, label ASC, level_id ASC",
        (factor_id,),
    ).fetchall()
    return _factor_from_row(row, [_level_from_row(level) for level in level_rows])


def update_factor_row(conn: sqlite3.Connection, factor: Factor, *, replace_levels: bool) -> None:
    numeric = factor.range
    conn.execute(
        """
        UPDATE factors
           SET name = ?, display_name = ?, unit = ?, description = ?,
               range_min = ?, range_max = ?, range_step = ?, discrete_values = ?,
               sort_order = ?, updated_at = ?, revision = revision + 1
         WHERE factor_id = ?
        """,
        (
            factor.name,
            factor.display_name,
            factor.unit,
            factor.description,
            numeric.min if numeric else None,
            numeric.max if numeric else None,
            numeric.step if numeric else None,
            _json([float(value) for value in factor.discrete_values]),
            factor.order,
            to_iso(factor.updated_at),
            factor.factor_id,
        ),
    )
    if replace_levels:
        conn.execute("DELETE FROM factor_levels WHERE factor_id = ?", (factor.factor_id,))
        insert_factor_levels(conn, factor.levels)


def delete_factor_row(conn: sqlite3.Connection, factor_id: str) -> None:
    conn.execute("DELETE FROM factors WHERE factor_id = ?", (factor_id,))


def level_usage(conn: sqlite3.Connection, project_id: str, level_ids: Iterable[str]) -> int:
    ids = [level_id for level_id in level_ids]
    total = 0
    for chunk in _chunks(ids):
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM combination_values v "
            "JOIN combinations c ON c.combination_id = v.combination_id "
            f"WHERE c.project_id = ? AND v.value_text IN ({_placeholders(len(chunk))})",
            (project_id, *chunk),
        ).fetchone()
        total += int(row["n"])
    return total


# ---------------------------------------------------------------------------
# responses
# ---------------------------------------------------------------------------
def insert_response(conn: sqlite3.Connection, response: Response) -> None:
    conn.execute(
        """
        INSERT INTO responses(
            response_id, project_id, name, display_name, unit, constraint_type,
            min_value, max_value, group_id, target_value, description, sort_order,
            created_at, updated_at, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            response.response_id,
            response.project_id,
            response.name,
            response.display_name,
            response.unit,
            response.constraint_type.value,
            response.min_value,
            response.max_value,
            response.group_id,
            response.target_value,
            response.description,
            response.order,
            to_iso(response.created_at),
            to_iso(response.updated_at),
        ),
    )


def _response_from_row(row: sqlite3.Row) -> Response:
    return Response.model_validate(
        {
            "response_id": row["response_id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "display_name": row["display_name"],
            "unit": row["unit"],
            "constraint_type": row["constraint_type"],
            "min_value": row["min_value"],
            "max_value": row["max_value"],
            "group_id": row["group_id"],
            "target_value": row["target_value"],
            "description": row["description"],
            "order": int(row["sort_order"]),
            "created_at": from_iso(row["created_at"]),
            "updated_at": from_iso(row["updated_at"]),
        }
    )


def fetch_responses(conn: sqlite3.Connection, project_id: str) -> list[Response]:
    rows = conn.execute(
        "SELECT * FROM responses WHERE project_id = ? ORDER BY sort_order ASC, name ASC, response_id ASC",
        (project_id,),
    ).fetchall()
    return [_response_from_row(row) for row in rows]


def fetch_response(conn: sqlite3.Connection, response_id: str) -> Response | None:
    row = conn.execute("SELECT * FROM responses WHERE response_id = ?", (response_id,)).fetchone()
    return _response_from_row(row) if row else None


def update_response_row(conn: sqlite3.Connection, response: Response) -> None:
    conn.execute(
        """
        UPDATE responses
           SET name = ?, display_name = ?, unit = ?, description = ?,
               target_value = ?, sort_order = ?, updated_at = ?, revision = revision + 1
         WHERE response_id = ?
        """,
        (
            response.name,
            response.display_name,
            response.unit,
            response.description,
            response.target_value,
            response.order,
            to_iso(response.updated_at),
            response.response_id,
        ),
    )


def delete_response_row(conn: sqlite3.Connection, response_id: str) -> None:
    conn.execute("DELETE FROM responses WHERE response_id = ?", (response_id,))


def measurement_count_for_response(conn: sqlite3.Connection, response_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM measurements WHERE response_id = ?", (response_id,)
    ).fetchone()
    return int(row["n"])


# ---------------------------------------------------------------------------
# combinations
# ---------------------------------------------------------------------------
def _value_columns(value: float | str) -> tuple[float | None, str | None]:
    if isinstance(value, str):
        return None, value
    return float(value), None


def insert_combination(conn: sqlite3.Connection, combination: Combination) -> None:
    conn.execute(
        """
        INSERT INTO combinations(
            combination_id, project_id, exclusion_status, exclusion_reason,
            created_at, updated_at, revision
        ) VALUES (?, ?, ?, ?, ?, ?, 0)
        """,
        (
            combination.combination_id,
            combination.project_id,
            combination.exclusion_status.value,
            combination.exclusion_reason,
            to_iso(combination.created_at),
            to_iso(combination.updated_at),
        ),
    )
    insert_combination_values(conn, combination.combination_id, combination.factor_values)


def insert_measurement_rows(
    conn: sqlite3.Connection, measurements: Iterable[Measurement]
) -> None:
    for measurement in measurements:
        insert_measurement(conn, measurement)


def insert_combinations(conn: sqlite3.Connection, combinations: Iterable[Combination]) -> None:
    for combination in combinations:
        insert_combination(conn, combination)


def combination_states(
    conn: sqlite3.Connection, project_id: str
) -> dict[str, tuple[ExclusionStatus, str | None]]:
    """Exclusion state of every stored combination, without loading factor values."""
    rows = conn.execute(
        "SELECT combination_id, exclusion_status, exclusion_reason FROM combinations WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    return {
        row["combination_id"]: (ExclusionStatus(row["exclusion_status"]), row["exclusion_reason"])
        for row in rows
    }


def insert_combination_values(
    conn: sqlite3.Connection, combination_id: str, factor_values: dict[str, float | str]
) -> None:
    conn.executemany(
        "INSERT INTO combination_values(combination_id, factor_id, value_number, value_text) VALUES (?, ?, ?, ?)",
        [
            (combination_id, factor_id, *_value_columns(value))
            for factor_id, value in factor_values.items()
        ],
    )


def _combination_from_row(row: sqlite3.Row, factor_values: dict[str, float | str]) -> Combination:
    return Combination.model_validate(
        {
            "combination_id": row["combination_id"],
            "project_id": row["project_id"],
            "factor_values": factor_values,
            "exclusion_status": row["exclusion_status"],
            "exclusion_reason": row["exclusion_reason"],
            "created_at": from_iso(row["created_at"]),
            "updated_at": from_iso(row["updated_at"]),
        }
    )


def _values_for(conn: sqlite3.Connection, combination_ids: Sequence[str]) -> dict[str, dict[str, float | str]]:
    values: dict[str, dict[str, float | str]] = {cid: {} for cid in combination_ids}
    for chunk in _chunks(combination_ids):
        rows = conn.execute(
            "SELECT combination_id, factor_id, value_number, value_text FROM combination_values "
            f"WHERE combination_id IN ({_placeholders(len(chunk))}) "
            "ORDER BY factor_id ASC",
            tuple(chunk),
        ).fetchall()
        for row in rows:
            values[row["combination_id"]][row["factor_id"]] = (
                row["value_text"] if row["value_text"] is not None else float(row["value_number"])
            )
    return values


def fetch_combination(conn: sqlite3.Connection, combination_id: str) -> Combination | None:
    row = conn.execute(
        "SELECT * FROM combinations WHERE combination_id = ?", (combination_id,)
    ).fetchone()
    if row is None:
        return None
    values = _values_for(conn, [combination_id])
    return _combination_from_row(row, values[combination_id])


def combination_ids(conn: sqlite3.Connection, project_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT combination_id FROM combinations WHERE project_id = ?", (project_id,)
    ).fetchall()
    return {row["combination_id"] for row in rows}


def _combination_where(
    project_id: str,
    exclusion_status: ExclusionStatus | None,
    search: str | None,
) -> tuple[str, list[Any]]:
    clauses = ["c.project_id = ?"]
    params: list[Any] = [project_id]
    if exclusion_status is not None:
        clauses.append("c.exclusion_status = ?")
        params.append(exclusion_status.value)
    if search:
        needle = f"%{_escape_like(search.lower())}%"
        clauses.append(
            "("
            "lower(c.combination_id) LIKE ? ESCAPE '\\' "
            "OR EXISTS ("
            "  SELECT 1 FROM combination_values v "
            "  LEFT JOIN factor_levels l ON l.level_id = v.value_text "
            "  LEFT JOIN factors f ON f.factor_id = v.factor_id "
            "  WHERE v.combination_id = c.combination_id AND ("
            "    lower(COALESCE(l.label, '')) LIKE ? ESCAPE '\\' "
            "    OR lower(COALESCE(v.value_text, '')) LIKE ? ESCAPE '\\' "
            "    OR CAST(v.value_number AS TEXT) LIKE ? ESCAPE '\\' "
            "    OR lower(COALESCE(f.display_name, '')) LIKE ? ESCAPE '\\'"
            "  )"
            ")"
            ")"
        )
        params.extend([needle, needle, needle, needle, needle])
    return " AND ".join(clauses), params


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def page_combinations(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    exclusion_status: ExclusionStatus | None,
    search: str | None,
    limit: int,
    offset: int,
) -> tuple[list[Combination], int]:
    where, params = _combination_where(project_id, exclusion_status, search)
    total = int(
        conn.execute(
            f"SELECT COUNT(*) AS n FROM combinations c WHERE {where}", tuple(params)
        ).fetchone()["n"]
    )
    rows = conn.execute(
        "SELECT c.* FROM combinations c "
        f"WHERE {where} "
        "ORDER BY c.updated_at DESC, c.combination_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    ids = [row["combination_id"] for row in rows]
    values = _values_for(conn, ids) if ids else {}
    return [_combination_from_row(row, values[row["combination_id"]]) for row in rows], total


def update_combination_row(conn: sqlite3.Connection, combination: Combination) -> None:
    conn.execute(
        """
        UPDATE combinations
           SET exclusion_status = ?, exclusion_reason = ?, updated_at = ?, revision = revision + 1
         WHERE combination_id = ?
        """,
        (
            combination.exclusion_status.value,
            combination.exclusion_reason,
            to_iso(combination.updated_at),
            combination.combination_id,
        ),
    )


def delete_combination_row(conn: sqlite3.Connection, combination_id: str) -> None:
    conn.execute("DELETE FROM combinations WHERE combination_id = ?", (combination_id,))


def combinations_with_actual(conn: sqlite3.Connection, project_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT combination_id FROM measurements "
        "WHERE project_id = ? AND value_type = 'ACTUAL'",
        (project_id,),
    ).fetchall()
    return {row["combination_id"] for row in rows}


# ---------------------------------------------------------------------------
# measurements
# ---------------------------------------------------------------------------
def insert_measurement(conn: sqlite3.Connection, measurement: Measurement) -> None:
    conn.execute(
        """
        INSERT INTO measurements(
            measurement_id, project_id, combination_id, response_id, value_type,
            value, timestamp, source_note, model_version_id, missing_reason,
            created_at, updated_at, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            measurement.measurement_id,
            measurement.project_id,
            measurement.combination_id,
            measurement.response_id,
            measurement.value_type.value,
            measurement.value,
            to_iso(measurement.timestamp),
            measurement.source_note,
            measurement.model_version_id,
            measurement.missing_reason,
            to_iso(measurement.created_at),
            to_iso(measurement.created_at),
        ),
    )
    if measurement.repeats:
        conn.executemany(
            "INSERT INTO measurement_repeats(measurement_id, ordinal, value) VALUES (?, ?, ?)",
            [
                (measurement.measurement_id, index, float(value))
                for index, value in enumerate(measurement.repeats)
            ],
        )


def _measurement_from_row(row: sqlite3.Row, repeats: list[float]) -> Measurement:
    payload = {
        "measurement_id": row["measurement_id"],
        "project_id": row["project_id"],
        "combination_id": row["combination_id"],
        "response_id": row["response_id"],
        "value_type": row["value_type"],
        "value": row["value"],
        "repeats": repeats,
        "timestamp": from_iso(row["timestamp"]),
        "source_note": row["source_note"],
        "model_version_id": row["model_version_id"],
        "missing_reason": row["missing_reason"],
        "created_at": from_iso(row["created_at"]),
    }
    return Measurement.model_validate(payload)


def _repeats_for(conn: sqlite3.Connection, measurement_ids: Sequence[str]) -> dict[str, list[float]]:
    repeats: dict[str, list[float]] = {measurement_id: [] for measurement_id in measurement_ids}
    for chunk in _chunks(measurement_ids):
        rows = conn.execute(
            "SELECT measurement_id, value FROM measurement_repeats "
            f"WHERE measurement_id IN ({_placeholders(len(chunk))}) ORDER BY measurement_id, ordinal",
            tuple(chunk),
        ).fetchall()
        for row in rows:
            repeats[row["measurement_id"]].append(float(row["value"]))
    return repeats


def fetch_measurement(conn: sqlite3.Connection, measurement_id: str) -> Measurement | None:
    row = conn.execute(
        "SELECT * FROM measurements WHERE measurement_id = ?", (measurement_id,)
    ).fetchone()
    if row is None:
        return None
    repeats = _repeats_for(conn, [measurement_id])
    return _measurement_from_row(row, repeats[measurement_id])


def update_measurement_row(conn: sqlite3.Connection, measurement: Measurement) -> None:
    conn.execute(
        """
        UPDATE measurements
           SET value = ?, source_note = ?, missing_reason = ?, updated_at = ?,
               revision = revision + 1
         WHERE measurement_id = ?
        """,
        (
            measurement.value,
            measurement.source_note,
            measurement.missing_reason,
            to_iso(utcnow()),
            measurement.measurement_id,
        ),
    )
    conn.execute(
        "DELETE FROM measurement_repeats WHERE measurement_id = ?", (measurement.measurement_id,)
    )
    if measurement.repeats:
        conn.executemany(
            "INSERT INTO measurement_repeats(measurement_id, ordinal, value) VALUES (?, ?, ?)",
            [
                (measurement.measurement_id, index, float(value))
                for index, value in enumerate(measurement.repeats)
            ],
        )


def delete_measurement_row(conn: sqlite3.Connection, measurement_id: str) -> None:
    conn.execute("DELETE FROM measurements WHERE measurement_id = ?", (measurement_id,))


def page_measurements(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    response_id: str | None,
    value_type: DataValueType | None,
    limit: int,
    offset: int,
) -> tuple[list[Measurement], int]:
    clauses = ["project_id = ?"]
    params: list[Any] = [project_id]
    if response_id:
        clauses.append("response_id = ?")
        params.append(response_id)
    if value_type is not None:
        clauses.append("value_type = ?")
        params.append(value_type.value)
    where = " AND ".join(clauses)
    total = int(
        conn.execute(
            f"SELECT COUNT(*) AS n FROM measurements WHERE {where}", tuple(params)
        ).fetchone()["n"]
    )
    rows = conn.execute(
        f"SELECT * FROM measurements WHERE {where} "
        "ORDER BY created_at DESC, measurement_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    ids = [row["measurement_id"] for row in rows]
    repeats = _repeats_for(conn, ids) if ids else {}
    return [_measurement_from_row(row, repeats[row["measurement_id"]]) for row in rows], total


def actual_keys(conn: sqlite3.Connection, project_id: str) -> set[tuple[str, str]]:
    rows = conn.execute(
        "SELECT combination_id, response_id FROM measurements "
        "WHERE project_id = ? AND value_type = 'ACTUAL'",
        (project_id,),
    ).fetchall()
    return {(row["combination_id"], row["response_id"]) for row in rows}


def measurements_for_combinations(
    conn: sqlite3.Connection, combination_ids: Sequence[str]
) -> dict[str, list[Measurement]]:
    grouped: dict[str, list[Measurement]] = {cid: [] for cid in combination_ids}
    for chunk in _chunks(combination_ids):
        rows = conn.execute(
            "SELECT * FROM measurements "
            f"WHERE combination_id IN ({_placeholders(len(chunk))}) "
            "ORDER BY created_at ASC, measurement_id ASC",
            tuple(chunk),
        ).fetchall()
        ids = [row["measurement_id"] for row in rows]
        repeats = _repeats_for(conn, ids) if ids else {}
        for row in rows:
            grouped[row["combination_id"]].append(
                _measurement_from_row(row, repeats[row["measurement_id"]])
            )
    return grouped


def all_measurements(conn: sqlite3.Connection, project_id: str) -> list[Measurement]:
    rows = conn.execute(
        "SELECT * FROM measurements WHERE project_id = ? "
        "ORDER BY created_at ASC, measurement_id ASC",
        (project_id,),
    ).fetchall()
    ids = [row["measurement_id"] for row in rows]
    repeats = _repeats_for(conn, ids) if ids else {}
    return [_measurement_from_row(row, repeats[row["measurement_id"]]) for row in rows]


def all_combinations(conn: sqlite3.Connection, project_id: str) -> list[Combination]:
    rows = conn.execute(
        "SELECT * FROM combinations WHERE project_id = ? "
        "ORDER BY updated_at ASC, combination_id ASC",
        (project_id,),
    ).fetchall()
    ids = [row["combination_id"] for row in rows]
    values = _values_for(conn, ids) if ids else {}
    return [_combination_from_row(row, values[row["combination_id"]]) for row in rows]


# ---------------------------------------------------------------------------
# snapshots
# ---------------------------------------------------------------------------
def insert_snapshot(
    conn: sqlite3.Connection,
    snapshot: DatasetSnapshot,
    payload: dict[str, Any],
    *,
    project_revision_value: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO dataset_snapshots(
            snapshot_id, project_id, label, created_at, content_hash, counts_json,
            parent_snapshot_id, storage_ref, payload_json, project_revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            snapshot.snapshot_id,
            snapshot.project_id,
            snapshot.label,
            to_iso(snapshot.created_at),
            snapshot.content_hash,
            _json(snapshot.counts.model_dump(mode="json")),
            snapshot.parent_snapshot_id,
            snapshot.storage_ref,
            _json(payload),
            project_revision_value,
        ),
    )


def _snapshot_from_row(row: sqlite3.Row) -> DatasetSnapshot:
    return DatasetSnapshot.model_validate(
        {
            "snapshot_id": row["snapshot_id"],
            "project_id": row["project_id"],
            "label": row["label"],
            "created_at": from_iso(row["created_at"]),
            "content_hash": row["content_hash"],
            "counts": json.loads(row["counts_json"]),
            "parent_snapshot_id": row["parent_snapshot_id"],
            "storage_ref": row["storage_ref"],
        }
    )


def fetch_snapshot(conn: sqlite3.Connection, snapshot_id: str) -> DatasetSnapshot | None:
    row = conn.execute(
        "SELECT * FROM dataset_snapshots WHERE snapshot_id = ?", (snapshot_id,)
    ).fetchone()
    return _snapshot_from_row(row) if row else None


def fetch_snapshot_payload(conn: sqlite3.Connection, snapshot_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload_json FROM dataset_snapshots WHERE snapshot_id = ?", (snapshot_id,)
    ).fetchone()
    return json.loads(row["payload_json"]) if row else None


def page_snapshots(
    conn: sqlite3.Connection, project_id: str, *, limit: int, offset: int
) -> tuple[list[DatasetSnapshot], int]:
    total = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM dataset_snapshots WHERE project_id = ?", (project_id,)
        ).fetchone()["n"]
    )
    rows = conn.execute(
        "SELECT * FROM dataset_snapshots WHERE project_id = ? "
        "ORDER BY created_at DESC, snapshot_id DESC LIMIT ? OFFSET ?",
        (project_id, limit, offset),
    ).fetchall()
    return [_snapshot_from_row(row) for row in rows], total


def snapshot_count(conn: sqlite3.Connection, project_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM dataset_snapshots WHERE project_id = ?", (project_id,)
    ).fetchone()
    return int(row["n"])


# ---------------------------------------------------------------------------
# change history
# ---------------------------------------------------------------------------
def append_history(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor: str,
    revision: int,
    occurred_at: str | None = None,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO change_history(
            project_id, entity_type, entity_id, action, before_json, after_json,
            occurred_at, actor, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            entity_type,
            entity_id,
            action,
            _json(before) if before is not None else None,
            _json(after) if after is not None else None,
            occurred_at or to_iso(utcnow()),
            actor,
            revision,
        ),
    )
    return int(cursor.lastrowid or 0)


def page_history(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    entity_type: str | None,
    entity_id: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    clauses = ["project_id = ?"]
    params: list[Any] = [project_id]
    if entity_type:
        clauses.append("entity_type = ?")
        params.append(entity_type)
    if entity_id:
        clauses.append("entity_id = ?")
        params.append(entity_id)
    where = " AND ".join(clauses)
    total = int(
        conn.execute(
            f"SELECT COUNT(*) AS n FROM change_history WHERE {where}", tuple(params)
        ).fetchone()["n"]
    )
    rows = conn.execute(
        f"SELECT * FROM change_history WHERE {where} ORDER BY change_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return [_history_from_row(row) for row in rows], total


def page_history_by_entity(
    conn: sqlite3.Connection,
    *,
    entity_id: str,
    entity_type: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    clauses = ["entity_id = ?"]
    params: list[Any] = [entity_id]
    if entity_type:
        clauses.append("entity_type = ?")
        params.append(entity_type)
    where = " AND ".join(clauses)
    total = int(
        conn.execute(
            f"SELECT COUNT(*) AS n FROM change_history WHERE {where}", tuple(params)
        ).fetchone()["n"]
    )
    rows = conn.execute(
        f"SELECT * FROM change_history WHERE {where} ORDER BY change_id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return [_history_from_row(row) for row in rows], total


def _history_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "change_id": int(row["change_id"]),
        "project_id": row["project_id"],
        "entity_type": row["entity_type"],
        "entity_id": row["entity_id"],
        "action": row["action"],
        "before": json.loads(row["before_json"]) if row["before_json"] else None,
        "after": json.loads(row["after_json"]) if row["after_json"] else None,
        "occurred_at": from_iso(row["occurred_at"]),
        "actor": row["actor"],
        "revision": int(row["revision"]),
    }


def new_measurement_id() -> str:
    return new_id("msr")


__all__ = [name for name in dir() if not name.startswith("_")]
