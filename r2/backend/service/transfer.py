"""R2 B0.1 — Excel/CSV import and export.

The user uploads the spreadsheet they already keep: the column meaning is
inferred from the visible Korean labels, the spec keys of the part in that row,
and a few obvious synonyms. Nobody is asked to know an internal identifier
(WO-R2-B01-0001 §2, CO-0005 §1).

Every row that cannot be read *exactly* is returned as an ``ImportRowError`` with
the spreadsheet row number instead of being guessed at or silently dropped: the
screen separates accepted rows from the error rows. Currency and unit are never
converted — a mismatch is an error (DOMAIN_BOUNDARIES B-07/B-08).
"""

from __future__ import annotations

import base64
import csv
import io
import re
import unicodedata
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import from_excel

from ..core.contracts.dto import ImportRowError, PriceInputRow
from ..core.contracts.entities import MaterialCost, Part

MAX_IMPORT_ROWS = 5000
_SOURCE_CODES = {"manual", "erp", "contract", "import", "sample"}

PART_HEADER_SYNONYMS = (
    "부품코드",
    "부품 코드",
    "부품코드번호",
    "품번",
    "품목코드",
    "part_code",
    "partcode",
    "code",
)
NAME_HEADER_SYNONYMS = ("부품명", "부품 명", "품명", "품목명", "part_name", "partname", "name")
CATEGORY_HEADER_SYNONYMS = ("분류", "카테고리", "category", "부품분류")
PRICE_HEADER_SYNONYMS = (
    "단가",
    "최신단가",
    "최신 단가",
    "가격",
    "판가",
    "금액",
    "unit_price",
    "price",
)
CURRENCY_HEADER_SYNONYMS = ("통화", "통화코드", "currency", "curr")
UNIT_HEADER_SYNONYMS = ("단위", "단가단위", "price_unit", "unit")
DATE_HEADER_SYNONYMS = (
    "적용일",
    "적용 시점",
    "적용시작일",
    "시작일",
    "effective_from",
    "date",
)
SOURCE_HEADER_SYNONYMS = ("출처", "근거", "source", "source_ref")
NOTE_HEADER_SYNONYMS = ("메모", "비고", "note", "remark", "설명")
SPEC_TEXT_HEADER_SYNONYMS = ("사양", "사양값", "사양요약", "spec", "spec_values")

_PARENS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NUMBER_NOISE = re.compile(r"[,\s₩$€¥£원]")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

ROLE_HEADERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("part_code", PART_HEADER_SYNONYMS),
    ("part_name", NAME_HEADER_SYNONYMS),
    ("category", CATEGORY_HEADER_SYNONYMS),
    ("unit_price", PRICE_HEADER_SYNONYMS),
    ("currency", CURRENCY_HEADER_SYNONYMS),
    ("price_unit", UNIT_HEADER_SYNONYMS),
    ("effective_from", DATE_HEADER_SYNONYMS),
    ("source", SOURCE_HEADER_SYNONYMS),
    ("note", NOTE_HEADER_SYNONYMS),
    ("spec_text", SPEC_TEXT_HEADER_SYNONYMS),
)


# ---------------------------------------------------------------------------
# header and cell helpers
# ---------------------------------------------------------------------------


def _normalise(header: Any) -> str:
    text = unicodedata.normalize("NFKC", str(header or ""))
    text = _PARENS.sub("", text)
    return re.sub(r"[\s_\-./·]+", "", text).strip().lower()


def _match(header: Any, synonyms: tuple[str, ...]) -> bool:
    normalised = _normalise(header)
    return bool(normalised) and any(_normalise(synonym) == normalised for synonym in synonyms)


def _header_role(header: Any) -> str | None:
    for role, synonyms in ROLE_HEADERS:
        if _match(header, synonyms):
            return role
    return None


def _number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("숫자가 아닙니다")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = unicodedata.normalize("NFKC", str(value)).strip()
        text = _NUMBER_NOISE.sub("", text)
        if not text:
            raise ValueError("값이 비어 있습니다")
        try:
            number = float(text)
        except ValueError as error:
            raise ValueError(f"숫자로 읽을 수 없습니다: {value}") from error
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"숫자가 아닙니다: {value}")
    return number


def _date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return from_excel(value).date()
        except (ValueError, OverflowError, TypeError) as error:
            raise ValueError(f"날짜로 읽을 수 없습니다: {value}") from error
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        raise ValueError("값이 비어 있습니다")
    if _ISO_DATE.match(text):
        try:
            return datetime.fromisoformat(text.replace("/", "-")).date()
        except ValueError:
            pass
    for pattern in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d", "%Y%m%d", "%y.%m.%d", "%y-%m-%d", "%y/%m/%d"):
        try:
            return datetime.strptime(text[:10] if pattern != "%Y%m%d" else text[:8], pattern).date()
        except ValueError:
            continue
    raise ValueError(f"날짜로 읽을 수 없습니다: {value} (예: 2026-12-15)")


def _text(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip()


def _option(value: str, options: list[str]) -> str | None:
    key = _normalise(value)
    for option in options:
        if _normalise(option) == key:
            return option
    return None


# ---------------------------------------------------------------------------
# reading the uploaded table
# ---------------------------------------------------------------------------


def _decode_csv(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV 파일의 인코딩을 읽을 수 없습니다(UTF-8 또는 CP949로 저장하세요).")


def _csv_delimiter(text: str) -> str:
    sample = "\n".join(line for line in text.splitlines()[:5] if line.strip())
    if not sample:
        return ","
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        counts = {delimiter: sample.splitlines()[0].count(delimiter) for delimiter in (",", "\t", ";")}
        best = max(counts, key=lambda item: counts[item])
        return best if counts[best] > 0 else ","


def _read_csv(data: bytes) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    text = _decode_csv(data)
    delimiter = _csv_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw = [row for row in reader]
    first_data_row = 1
    while raw and all(not _text(cell) for cell in raw[0]):
        raw.pop(0)
        first_data_row += 1
    if not raw:
        return [], [], {"first_data_row": 1}
    headers = [_text(cell) for cell in raw[0]]
    if not any(headers):
        return [], [], {"first_data_row": first_data_row}
    body = []
    for offset, row in enumerate(raw[1:], start=0):
        cells = {headers[index]: row[index] if index < len(row) else None for index in range(len(headers))}
        cells["__row__"] = first_data_row + 1 + offset
        body.append(cells)
    return headers, body, {"first_data_row": first_data_row, "delimiter": delimiter}


def _read_xlsx(
    data: bytes, sheet: str | None = None
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        if sheet:
            if sheet not in workbook.sheetnames:
                raise ValueError(f"시트를 찾을 수 없습니다: {sheet} (있는 시트: {', '.join(workbook.sheetnames)})")
            worksheet = workbook[sheet]
        else:
            worksheet = workbook.active
        sheet_title = worksheet.title
        rows = [list(row) for row in worksheet.iter_rows(values_only=True)]
    finally:
        workbook.close()

    header_offset = 0
    while rows and all(cell in (None, "") for cell in rows[0]):
        rows.pop(0)
        header_offset += 1
    if not rows:
        return [], [], {}
    # Korean workbooks often carry a title row above the header row.
    header_index = 0
    for index, row in enumerate(rows[:10]):
        if any(_header_role(cell) == "unit_price" for cell in row) or any(
            _header_role(cell) == "part_code" for cell in row
        ):
            header_index = index
            break
    headers = [_text(cell) for cell in rows[header_index]]
    body = []
    for offset, row in enumerate(rows[header_index + 1 :], start=0):
        cells = {headers[index]: row[index] if index < len(row) else None for index in range(len(headers))}
        cells["__row__"] = header_offset + header_index + 2 + offset
        body.append(cells)
    return headers, body, {"sheet": sheet_title}


def _read_table(
    data: bytes, fmt: str, sheet: str | None = None
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    if fmt == "csv":
        return _read_csv(data)
    if fmt == "xlsx":
        return _read_xlsx(data, sheet)
    raise ValueError(f"unsupported format: {fmt}")


# ---------------------------------------------------------------------------
# mapping columns to parts and specs
# ---------------------------------------------------------------------------


class _PartIndex:
    """Look a part up by code, part_id or name, but report helpfully."""

    def __init__(self, parts: dict[str, Part]) -> None:
        self.parts = parts
        self.by_code = {_normalise(part.code): part for part in parts.values()}
        self.by_name: dict[str, Part] = {}
        self.ambiguous_names: set[str] = set()
        for part in parts.values():
            key = _normalise(part.name)
            if key in self.by_name and self.by_name[key].part_id != part.part_id:
                self.ambiguous_names.add(key)
            self.by_name[key] = part
        self.by_id = {part.part_id.upper(): part for part in parts.values()}

    def resolve(self, reference: Any) -> Part | None:
        text = _text(reference)
        if not text:
            return None
        key = _normalise(text)
        part = self.by_code.get(key) or self.by_id.get(text.upper())
        if part is not None:
            return part
        if key in self.ambiguous_names:
            return None
        return self.by_name.get(key)


def _spec_map(part: Part) -> dict[str, str]:
    """normalised label or key -> the part's own spec key."""
    mapping: dict[str, str] = {}
    for definition in part.spec_definitions:
        mapping[_normalise(definition.label)] = definition.key
        mapping[_normalise(definition.key)] = definition.key
    return mapping


def _parse_spec_text(text_value: str, mapping: dict[str, str]) -> dict[str, str]:
    """Read `크기=4.4, 광효율: 170` from the human summary column of an export."""
    values: dict[str, str] = {}
    for chunk in re.split(r"[;,]", text_value):
        if not chunk.strip():
            continue
        match = re.match(r"\s*([^=:]+?)\s*[=:]\s*(.+?)\s*$", chunk)
        if not match:
            continue
        key = mapping.get(_normalise(match.group(1)))
        if key:
            values[key] = match.group(2)
    return values


def _spec_value(definition: Any, raw: Any) -> Any:
    if definition.value_type in ("number", "integer"):
        number = _number(raw)
        if definition.value_type == "integer":
            if abs(number - round(number)) > 1e-9:
                raise ValueError(f"{definition.label}은(는) 정수여야 합니다: {raw}")
            value: Any = int(round(number))
        else:
            value = number
        limits = []
        if definition.min_value is not None and value < definition.min_value:
            limits.append(f"최소 {definition.min_value}")
        if definition.max_value is not None and value > definition.max_value:
            limits.append(f"최대 {definition.max_value}")
        if limits:
            raise ValueError(f"{definition.label} 값 {raw}이(가) 사양 범위를 벗어났습니다({', '.join(limits)}).")
        return value
    text = _text(raw)
    if definition.value_type == "category":
        option = _option(text, list(definition.options))
        if option is None:
            raise ValueError(f"{definition.label} 값 '{text}'이(가) 선택지에 없습니다: {', '.join(definition.options)}")
        return option
    if not text:
        raise ValueError(f"{definition.label} 값이 비어 있습니다")
    return text


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------


def parse_rows(
    data: bytes, *, fmt: str, parts: dict[str, Part], sheet: str | None = None
) -> tuple[list[PriceInputRow], list[ImportRowError]]:
    """Read an uploaded workbook into price rows plus row errors.

    Row numbers in the errors are the spreadsheet row numbers the user sees, so a
    rejected row can be found and fixed in the file itself.
    """
    try:
        headers, body, info = _read_table(data, fmt, sheet)
    except ValueError as error:
        return [], [ImportRowError(row=1, code="unreadable_file", message=str(error))]

    if not headers:
        return [], [ImportRowError(row=1, code="empty_file", message="파일에 읽을 수 있는 표가 없습니다.")]

    roles: dict[str, str] = {}
    for header in headers:
        role = _header_role(header)
        if role and role not in roles and header:
            roles[role] = header
    if "part_code" not in roles and "part_name" not in roles:
        return [], [
            ImportRowError(
                row=info.get("first_data_row", 1),
                column="부품코드",
                code="missing_column",
                message="부품을 식별할 '부품코드' 또는 '부품명' 열이 없습니다.",
            )
        ]
    if "unit_price" not in roles:
        return [], [
            ImportRowError(
                row=info.get("first_data_row", 1),
                column="단가",
                code="missing_column",
                message="'단가' 열이 없습니다. 단가 열 이름을 확인하세요.",
            )
        ]
    if len(body) > MAX_IMPORT_ROWS:
        return [], [
            ImportRowError(
                row=1,
                code="too_many_rows",
                message=f"한 번에 최대 {MAX_IMPORT_ROWS:,}행까지 가져올 수 있습니다(파일 {len(body):,}행). 파일을 나눠 주세요.",
            )
        ]

    index = _PartIndex(parts)
    has_date_column = "effective_from" in roles
    rows: list[PriceInputRow] = []
    errors: list[ImportRowError] = []
    for cells in body:
        row_number = int(cells.get("__row__", 0)) or 1
        if all(_text(value) == "" for key, value in cells.items() if key != "__row__"):
            continue

        reference = cells.get(roles.get("part_code", ""), None) if "part_code" in roles else None
        if not _text(reference) and "part_name" in roles:
            reference = cells.get(roles["part_name"])
        part = index.resolve(reference)
        if part is None:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles.get("part_code") or roles.get("part_name"),
                    code="unknown_part",
                    message=f"부품을 찾을 수 없습니다: {_text(reference) or '(비어 있음)'}",
                )
            )
            continue

        price_cell = cells.get(roles["unit_price"])
        if _text(price_cell) == "":
            errors.append(
                ImportRowError(row=row_number, column=roles["unit_price"], code="missing_price", message="단가가 비어 있습니다.")
            )
            continue
        try:
            unit_price = _number(price_cell)
        except ValueError as error:
            errors.append(
                ImportRowError(row=row_number, column=roles["unit_price"], code="invalid_price", message=str(error))
            )
            continue
        if unit_price <= 0:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles["unit_price"],
                    code="invalid_price",
                    message=f"단가는 0보다 커야 합니다: {price_cell}",
                )
            )
            continue

        currency = _text(cells.get(roles["currency"])) if "currency" in roles else ""
        currency = currency.upper() or part.default_currency
        if currency != part.default_currency:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles.get("currency"),
                    code="currency_mismatch",
                    message=f"{part.name}: 통화 {currency}는 부품 기준 통화 {part.default_currency}와 다릅니다(환산하지 않습니다).",
                )
            )
            continue

        price_unit = _text(cells.get(roles["price_unit"])) if "price_unit" in roles else ""
        price_unit = price_unit or part.default_price_unit
        if price_unit != part.default_price_unit:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles.get("price_unit"),
                    code="unit_mismatch",
                    message=f"{part.name}: 단위 {price_unit}는 부품 기준 단위 {part.default_price_unit}와 다릅니다(환산하지 않습니다).",
                )
            )
            continue

        mapping = _spec_map(part)
        definitions = {definition.key: definition for definition in part.spec_definitions}
        raw_specs: dict[str, Any] = {}
        spec_error: ImportRowError | None = None
        for header in headers:
            role = _header_role(header)
            if role is not None:
                continue
            spec_key = mapping.get(_normalise(header))
            if spec_key is None:
                continue
            value = cells.get(header)
            if _text(value) == "":
                continue
            raw_specs[spec_key] = value
        if "spec_text" in roles and _text(cells.get(roles["spec_text"])):
            for key, value in _parse_spec_text(_text(cells[roles["spec_text"]]), mapping).items():
                raw_specs.setdefault(key, value)

        spec_values: dict[str, Any] = {}
        for key, raw in raw_specs.items():
            definition = definitions[key]
            try:
                spec_values[key] = _spec_value(definition, raw)
            except ValueError as error:
                column = next((header for header in headers if mapping.get(_normalise(header)) == key), definition.label)
                spec_error = ImportRowError(
                    row=row_number, column=column, code="invalid_spec_value", message=str(error)
                )
                break
        if spec_error is not None:
            errors.append(spec_error)
            continue

        missing = [
            definition
            for definition in part.spec_definitions
            if definition.required and definition.key not in spec_values
        ]
        if missing:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=missing[0].label,
                    code="spec_mismatch",
                    message=f"{part.name}: 필수 사양이 비어 있습니다 — {', '.join(item.label for item in missing)}",
                )
            )
            continue
        if not spec_values:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles.get("spec_text") or "사양",
                    code="spec_mismatch",
                    message=f"{part.name}: 사양 값을 찾지 못했습니다. 사양 열 이름이 부품의 사양과 같은지 확인하세요.",
                )
            )
            continue

        if has_date_column and _text(cells.get(roles["effective_from"])) != "":
            try:
                effective_from = _date(cells[roles["effective_from"]])
            except ValueError as error:
                errors.append(
                    ImportRowError(
                        row=row_number, column=roles["effective_from"], code="invalid_date", message=str(error)
                    )
                )
                continue
        elif has_date_column:
            errors.append(
                ImportRowError(
                    row=row_number,
                    column=roles["effective_from"],
                    code="invalid_date",
                    message="적용일이 비어 있습니다.",
                )
            )
            continue
        else:
            effective_from = date.today()

        source_text = _text(cells.get(roles["source"])) if "source" in roles else ""
        note = _text(cells.get(roles["note"])) if "note" in roles else ""
        # A cell like "거래처 견적" is provenance, not an internal source code:
        # keep the code as import and carry the text in source_ref (max 120).
        source = source_text.lower() if source_text.lower() in _SOURCE_CODES else "import"
        source_ref = source_text[:120] if source_text.lower() not in _SOURCE_CODES and source_text else None
        rows.append(
            PriceInputRow(
                part_code=part.code,
                spec_values=spec_values,
                unit_price=round(unit_price, 4),
                currency=currency,
                price_unit=price_unit,
                effective_from=effective_from,
                source=source,
                source_ref=source_ref,
                note=note[:500],
            )
        )
    return rows, errors


# ---------------------------------------------------------------------------
# bytes helpers
# ---------------------------------------------------------------------------


def split_spec_text(spec_values: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(spec_values.items()))


def encode_bytes(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_base64(payload: str) -> bytes:
    try:
        return base64.b64decode(payload, validate=True)
    except Exception as error:  # noqa: BLE001 - surfaced as a 422 by the API
        raise ValueError(f"파일 내용을 읽을 수 없습니다: {error}") from error


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def product_workbook(product_name: str, cost: MaterialCost, part_codes: dict[str, str] | None = None) -> bytes:
    """BOM + material cost as a workbook the user can keep and hand on."""
    codes = part_codes or {}
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOM"
    sheet.append(["부품", "부품코드", "사양", "수량", "단위", "단가", "재료비", "근거"])
    for line in cost.lines:
        sheet.append(
            [
                line.part_name,
                codes.get(line.part_id, line.part_id),
                split_spec_text(line.spec_values),
                line.quantity,
                line.quantity_unit,
                line.unit_price,
                line.line_cost,
                line.price_basis.value,
            ]
        )
    sheet.append([])
    sheet.append(["총재료비", cost.total_material_cost if cost.total_material_cost is not None else "산출 불가"])
    sheet.append(["상태", "완전" if cost.completeness.value == "complete" else "불완전(가격 근거 부족)"])
    sheet.append(["통화", cost.currency])
    sheet.append(["산출 시각", cost.computed_at.isoformat(timespec="seconds")])
    sheet.append([])
    sheet.append(["모델", product_name])
    sheet.append(
        [
            "안내",
            "단가 근거: confirmed=확정 실적, contract_fixed=이 BOM 라인 고정단가, "
            "estimated_model=학습 추정, estimated_similar=유사 사양 참고, needs_review=가격 근거 없음",
        ]
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def price_workbook(rows: list[dict[str, Any]]) -> bytes:
    """Latest confirmed price per part, in a shape that can be edited and re-imported.

    The spec is written twice: once as a readable summary (사양) and once as one
    column per spec key, so a user can change a unit price and upload the same
    file back without renaming anything.
    """
    spec_keys: list[str] = []
    for row in rows:
        for key in _keys_of(row.get("spec", "")):
            if key not in spec_keys:
                spec_keys.append(key)
    headers = ["부품코드", "부품명", "분류", "사양", *spec_keys, "단가", "통화", "단위", "적용일", "관측수"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "부품단가"
    sheet.append(headers)
    for row in rows:
        spec_values = _values_of(row.get("spec", ""))
        sheet.append(
            [
                row["code"],
                row["name"],
                row["category"],
                row.get("spec", ""),
                *[spec_values.get(key) for key in spec_keys],
                row["price"],
                row["currency"],
                row["price_unit"],
                row["effective_from"],
                row["count"],
            ]
        )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _keys_of(spec_text: str) -> list[str]:
    return [match.group(1).strip() for match in re.finditer(r"(?:^|,)\s*([^=,]+?)\s*=", spec_text or "")]


def _values_of(spec_text: str) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for chunk in (spec_text or "").split(","):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        text = value.strip()
        try:
            values[key.strip()] = float(text) if "." in text else int(text)
        except ValueError:
            values[key.strip()] = text
    return values
