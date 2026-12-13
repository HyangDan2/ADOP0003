"""Dataset exchange codecs for WO-0001 D04 (CSV / XLSX / JSON).

The logical structure is the wide table frozen in ``docs/architecture/DATA_FORMAT.md``:
one row per combination, one value column per response plus ``__type``/``__model``/
``__note`` companions. Export bytes are exactly what ``sha256`` covers, and a CSV or
XLSX export can be imported again without losing combinations or provenance.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
from typing import Any, Iterable, Sequence

from backend.core.contracts.entities import (
    Combination,
    Factor,
    Measurement,
    Project,
    Response,
)
from backend.core.contracts.enums import ConstraintType, DataValueType, DatasetFormat, FactorType
from backend.core.contracts.errors import ImportFormatError

MAX_IMPORT_BYTES = 20 * 1024 * 1024
RESERVED_COLUMNS: tuple[str, ...] = ("combination_id", "exclusion_status", "exclusion_reason")


# ---------------------------------------------------------------------------
# decoding / parsing
# ---------------------------------------------------------------------------
def decode_base64(data_base64: str) -> bytes:
    try:
        raw = base64.b64decode(data_base64, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decoder failure is the same contract error
        raise ImportFormatError("data_base64 is not valid base64") from exc
    if not raw:
        raise ImportFormatError("import payload is empty")
    if len(raw) > MAX_IMPORT_BYTES:
        raise ImportFormatError("import payload exceeds 20 MiB")
    return raw


def read_rows(raw: bytes, fmt: DatasetFormat) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse a dataset into ``(rows, detected_columns)``."""
    if fmt is DatasetFormat.CSV:
        return _read_csv(raw)
    if fmt is DatasetFormat.XLSX:
        return _read_xlsx(raw)
    if fmt is DatasetFormat.JSON:
        return _read_json(raw)
    raise ImportFormatError(f"unsupported dataset format: {fmt!r}")


def _read_csv(raw: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFormatError("CSV must be UTF-8 encoded") from exc
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ImportFormatError("CSV has no header row")
    rows: list[dict[str, Any]] = []
    try:
        for row in reader:
            # csv puts surplus cells under the ``None`` key; they carry no contract name.
            rows.append({key: value for key, value in row.items() if isinstance(key, str)})
    except csv.Error as exc:
        raise ImportFormatError(f"CSV could not be parsed: {exc}") from exc
    return rows, list(reader.fieldnames or [])


def _read_xlsx(raw: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - openpyxl is a declared dependency
        raise ImportFormatError("openpyxl is not installed") from exc
    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ImportFormatError("XLSX could not be parsed") from exc
    try:
        sheet = workbook.active
        rows: list[dict[str, Any]] = []
        header: list[str] | None = None
        for row in sheet.iter_rows(values_only=True):
            if header is None:
                header = [str(cell) if cell is not None else "" for cell in row]
                continue
            if row is None:
                continue
            if all(cell is None for cell in row):
                continue
            rows.append({header[index]: row[index] if index < len(row) else None for index in range(len(header))})
        return rows, list(header or [])
    finally:
        workbook.close()


def _read_json(raw: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        document = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ImportFormatError("JSON dataset is not valid JSON") from exc
    if isinstance(document, list):
        rows = [dict(row) for row in document]
        return rows, _columns_of(rows)
    if isinstance(document, dict) and isinstance(document.get("rows"), list):
        rows = [dict(row) for row in document["rows"]]
        columns = _columns_of(rows)
        if not columns and isinstance(document.get("factors"), list):
            columns = [str(item.get("name")) for item in document["factors"] if isinstance(item, dict)]
        return rows, columns
    if isinstance(document, dict) and isinstance(document.get("combinations"), list):
        rows = _rows_from_combinations(document["combinations"])
        return rows, _columns_of(rows)
    raise ImportFormatError("JSON dataset must contain 'rows' or 'combinations'")


def _columns_of(rows: Sequence[dict[str, Any]]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    return columns


def _rows_from_combinations(combinations: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for combo in combinations:
        row: dict[str, Any] = {}
        factor_values = combo.get("factor_values") or {}
        for key, value in factor_values.items():
            row[str(key)] = value
        if combo.get("combination_id"):
            row["combination_id"] = combo["combination_id"]
        if combo.get("exclusion_status"):
            row["exclusion_status"] = combo["exclusion_status"]
        if combo.get("exclusion_reason"):
            row["exclusion_reason"] = combo["exclusion_reason"]
        for measurement in combo.get("measurements") or []:
            name = measurement.get("response") or measurement.get("response_id")
            if not name:
                continue
            row[str(name)] = measurement.get("value")
            if measurement.get("value_type"):
                row[f"{name}__type"] = measurement["value_type"]
            if measurement.get("source_note"):
                row[f"{name}__note"] = measurement["source_note"]
            if measurement.get("model_version_id"):
                row[f"{name}__model"] = measurement["model_version_id"]
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# wide table
# ---------------------------------------------------------------------------
def wide_header(factors: Sequence[Factor], responses: Sequence[Response]) -> list[str]:
    header = list(RESERVED_COLUMNS)
    header.extend(factor.name for factor in factors)
    for response in responses:
        header.extend(
            [response.name, f"{response.name}__type", f"{response.name}__model", f"{response.name}__note"]
        )
    return header


def _preferred(measurements: Sequence[Measurement], response_id: str) -> Measurement | None:
    """Pick one measurement per (combination, response) deterministically.

    Provenance priority is ACTUAL > PREDICTED > MISSING: an actual value is the
    truth, a prediction is a stand-in, and MISSING is the absence of data.
    """
    candidates = [m for m in measurements if m.response_id == response_id]
    if not candidates:
        return None
    priority = {
        DataValueType.ACTUAL: 0,
        DataValueType.PREDICTED: 1,
        DataValueType.MISSING: 2,
    }
    candidates.sort(key=lambda m: (priority[m.value_type], m.created_at, m.measurement_id))
    return candidates[0]


def build_wide_rows(
    project: Project,
    factors: Sequence[Factor],
    responses: Sequence[Response],
    combinations: Sequence[Combination],
    measurements_by_combination: dict[str, list[Measurement]],
    *,
    include_predicted: bool,
    include_excluded: bool,
) -> list[dict[str, Any]]:
    level_labels = {
        level.level_id: level.label for factor in factors for level in factor.levels
    }
    rows: list[dict[str, Any]] = []
    for combination in combinations:
        if not include_excluded and combination.exclusion_status.value == "excluded":
            continue
        row: dict[str, Any] = {
            "combination_id": combination.combination_id,
            "exclusion_status": combination.exclusion_status.value,
            "exclusion_reason": combination.exclusion_reason or "",
        }
        for factor in factors:
            value = combination.factor_values.get(factor.factor_id)
            if isinstance(value, str):
                row[factor.name] = level_labels.get(value, value)
            else:
                row[factor.name] = value
        measurements = measurements_by_combination.get(combination.combination_id, [])
        for response in responses:
            if include_predicted:
                candidates = measurements
            else:
                candidates = [m for m in measurements if m.value_type is not DataValueType.PREDICTED]
            match = _preferred(candidates, response.response_id)
            row[response.name] = "" if match is None or match.value is None else match.value
            row[f"{response.name}__type"] = match.value_type.value if match else DataValueType.MISSING.value
            row[f"{response.name}__model"] = match.model_version_id if match else ""
            row[f"{response.name}__note"] = match.source_note if match else ""
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def _safe_filename(name: str, suffix: str, date_text: str) -> str:
    stem = re.sub(r"[^0-9A-Za-z가-힣_.-]+", "_", name.strip()) or "dataset"
    return f"{stem}_{date_text}.{suffix}"


def filename_for(project: Project, fmt: DatasetFormat, date_text: str) -> str:
    return _safe_filename(project.name, fmt.value, date_text)


def render_csv(rows: Sequence[dict[str, Any]], header: Sequence[str]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(header), extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _csv_cell(row.get(key)) for key in header})
    return buffer.getvalue().encode("utf-8")


def _csv_cell(value: Any) -> Any:
    if value is None:
        return ""
    return value


def render_xlsx(rows: Sequence[dict[str, Any]], header: Sequence[str], *, sheet_title: str = "dataset") -> bytes:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover
        raise ImportFormatError("openpyxl is not installed") from exc
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title[:31] or "dataset"
    sheet.append(list(header))
    for row in rows:
        sheet.append([_xlsx_cell(row.get(key)) for key in header])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _xlsx_cell(value: Any) -> Any:
    if value is None:
        return ""
    return value


def render_json(
    rows: Sequence[dict[str, Any]],
    *,
    project: Project,
    factors: Sequence[Factor],
    responses: Sequence[Response],
    schema_version: str,
    contract_version: str,
) -> bytes:
    document = {
        "schema_version": schema_version,
        "contract_version": contract_version,
        "project": project.model_dump(mode="json"),
        "factors": [factor.model_dump(mode="json") for factor in factors],
        "responses": [response.model_dump(mode="json") for response in responses],
        "rows": rows,
    }
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


# ---------------------------------------------------------------------------
# template / sample
# ---------------------------------------------------------------------------
def template_cell(factor: Factor) -> float | str:
    """A shape-illustrating value for one factor (never a claimed measurement)."""
    if factor.factor_type is FactorType.CATEGORICAL:
        return factor.levels[0].label if factor.levels else ""
    if factor.discrete_values:
        return float(factor.discrete_values[0])
    numeric = factor.range
    return float(numeric.min) if numeric else 0.0


def template_rows(factors: Sequence[Factor], responses: Sequence[Response]) -> list[dict[str, Any]]:
    row: dict[str, Any] = {
        "combination_id": "",
        "exclusion_status": "included",
        "exclusion_reason": "",
    }
    for factor in factors:
        row[factor.name] = template_cell(factor)
    for response in responses:
        row[response.name] = ""
        row[f"{response.name}__type"] = ""
        row[f"{response.name}__model"] = ""
        row[f"{response.name}__note"] = ""
    return [row]


def build_template(
    factors: Sequence[Factor],
    responses: Sequence[Response],
    fmt: DatasetFormat,
    *,
    include_example_row: bool = True,
    project_name: str = "template",
) -> bytes:
    header = wide_header(factors, responses)
    rows = template_rows(factors, responses) if include_example_row else []
    if fmt is DatasetFormat.CSV:
        return render_csv(rows, header)
    if fmt is DatasetFormat.XLSX:
        return render_xlsx(rows, header, sheet_title="template")
    document = {
        "schema_version": "1.0.0",
        "contract_version": "R1.0",
        "project": {"name": project_name},
        "factors": [factor.model_dump(mode="json") for factor in factors],
        "responses": [response.model_dump(mode="json") for response in responses],
        "rows": rows,
    }
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


def constraint_hint(response: Response) -> str:
    if response.constraint_type is ConstraintType.PERCENTAGE_0_100:
        return "0..100"
    if response.constraint_type is ConstraintType.SUM_100_GROUP:
        return f"group {response.group_id}: sum 100"
    if response.min_value is not None and response.max_value is not None:
        return f"{response.min_value}..{response.max_value}"
    if response.min_value is not None:
        return f">= {response.min_value}"
    return "any"


__all__ = [
    "MAX_IMPORT_BYTES",
    "RESERVED_COLUMNS",
    "decode_base64",
    "read_rows",
    "wide_header",
    "build_wide_rows",
    "render_csv",
    "render_xlsx",
    "render_json",
    "filename_for",
    "sha256_hex",
    "template_cell",
    "template_rows",
    "build_template",
    "constraint_hint",
]
