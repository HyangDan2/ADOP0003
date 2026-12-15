"""R2 B0.1 — Excel/CSV import and export for the Gate A reference service.

Column names are inferred from the visible Korean labels, the spec keys and a few
obvious synonyms; the user is never asked to know an internal identifier
(WO-R2-B01-0001 §2, CO-0005 §1). Ambiguous rows are reported back as row errors
instead of being guessed.
"""

from __future__ import annotations

import base64
import csv
import io
from datetime import date
from typing import Any

from openpyxl import Workbook, load_workbook

from ..core.contracts.dto import ImportRowError, PriceInputRow
from ..core.contracts.entities import MaterialCost, Part

PART_HEADER_SYNONYMS = ("부품코드", "부품 코드", "part_code", "code", "품번")
PRICE_HEADER_SYNONYMS = ("단가", "unit_price", "price", "가격")
CURRENCY_HEADER_SYNONYMS = ("통화", "currency", "curr")
UNIT_HEADER_SYNONYMS = ("단위", "price_unit", "unit")
DATE_HEADER_SYNONYMS = ("적용일", "적용 시점", "effective_from", "date")
SOURCE_HEADER_SYNONYMS = ("출처", "source")
NOTE_HEADER_SYNONYMS = ("메모", "비고", "note")


def _normalise(header: str) -> str:
    return header.strip().replace(" ", "").lower()


def _match(header: str, synonyms: tuple[str, ...]) -> bool:
    normalised = _normalise(header)
    return any(_normalise(synonym) == normalised for synonym in synonyms)


def _spec_lookup(parts: dict[str, Part]) -> dict[str, tuple[str, str]]:
    """header -> (part_id or '*', spec key). '*' means the label is shared."""
    lookup: dict[str, tuple[str, str]] = {}
    ambiguous: set[str] = set()
    for part in parts.values():
        for definition in part.spec_definitions:
            for candidate in (definition.label, definition.key):
                key = _normalise(candidate)
                if key in lookup and lookup[key][1] != definition.key:
                    ambiguous.add(key)
                lookup[key] = (part.part_id, definition.key)
    for key in ambiguous:
        lookup[key] = ("*", lookup[key][1])
    return lookup


def parse_rows(
    data: bytes, *, fmt: str, parts: dict[str, Part]
) -> tuple[list[PriceInputRow], list[ImportRowError]]:
    if fmt == "csv":
        text = data.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        headers = reader.fieldnames or []
        raw_rows = list(reader)
    elif fmt == "xlsx":
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return [], [ImportRowError(row=1, code="empty_file", message="시트가 비어 있습니다.")]
        headers = [str(cell) if cell is not None else "" for cell in rows[0]]
        raw_rows = [
            {headers[index]: value for index, value in enumerate(row) if index < len(headers)}
            for row in rows[1:]
        ]
    else:
        raise ValueError(f"unsupported format: {fmt}")

    lookup = _spec_lookup(parts)
    by_code = {part.code: part for part in parts.values()}
    rows: list[PriceInputRow] = []
    errors: list[ImportRowError] = []
    for index, raw in enumerate(raw_rows, start=2):
        if all(value in (None, "") for value in raw.values()):
            continue
        part_ref = next((raw[h] for h in headers if _match(h, PART_HEADER_SYNONYMS)), None)
        price = next((raw[h] for h in headers if _match(h, PRICE_HEADER_SYNONYMS)), None)
        currency = next((raw[h] for h in headers if _match(h, CURRENCY_HEADER_SYNONYMS)), None)
        unit = next((raw[h] for h in headers if _match(h, UNIT_HEADER_SYNONYMS)), None)
        effective = next((raw[h] for h in headers if _match(h, DATE_HEADER_SYNONYMS)), None)
        source = next((raw[h] for h in headers if _match(h, SOURCE_HEADER_SYNONYMS)), None)
        note = next((raw[h] for h in headers if _match(h, NOTE_HEADER_SYNONYMS)), None)
        if not part_ref:
            errors.append(ImportRowError(row=index, column="부품코드", code="missing_column",
                                         message="부품코드 열을 찾지 못했습니다."))
            continue
        if price in (None, ""):
            errors.append(ImportRowError(row=index, column="단가", code="missing_price",
                                         message="단가가 비어 있습니다."))
            continue
        part = by_code.get(str(part_ref).strip())
        definitions = {definition.key: definition for definition in part.spec_definitions} if part else {}
        spec_values: dict[str, Any] = {}
        for header in headers:
            key = _normalise(header)
            if key not in lookup:
                continue
            part_id, spec_key = lookup[key]
            value = raw.get(header)
            if value in (None, ""):
                continue
            definition = definitions.get(spec_key)
            if definition is not None and definition.value_type in ("number", "integer"):
                try:
                    numeric = float(str(value).replace(",", "").strip())
                except ValueError:
                    errors.append(
                        ImportRowError(
                            row=index,
                            column=header,
                            code="invalid_spec_value",
                            message=f"{header} 값을 숫자로 읽을 수 없습니다: {value}",
                        )
                    )
                    spec_values.clear()
                    break
                value = int(round(numeric)) if definition.value_type == "integer" else numeric
            spec_values[spec_key] = value
        if not spec_values and headers:
            continue
        try:
            unit_price = float(str(price).replace(",", "").strip())
        except ValueError:
            errors.append(ImportRowError(row=index, column="단가", code="invalid_price",
                                         message=f"단가를 숫자로 읽을 수 없습니다: {price}"))
            continue
        try:
            effective_from = (
                effective.date()
                if hasattr(effective, "date")
                else date.fromisoformat(str(effective)[:10])
            )
        except (ValueError, TypeError):
            effective_from = date.today()
        rows.append(
            PriceInputRow(
                part_code=str(part_ref).strip(),
                spec_values=spec_values,
                unit_price=unit_price,
                currency=str(currency).strip() if currency else None,
                price_unit=str(unit).strip() if unit else None,
                effective_from=effective_from,
                source=str(source).strip() if source else "import",
                note=str(note).strip() if note else "",
            )
        )
    return rows, errors


def encode_bytes(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_base64(payload: str) -> bytes:
    try:
        return base64.b64decode(payload, validate=True)
    except Exception as error:  # noqa: BLE001 - surfaced as a 422 by the API
        raise ValueError(f"파일 내용을 읽을 수 없습니다: {error}") from error


def product_workbook(product_name: str, cost: MaterialCost) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOM"
    sheet.append(["부품", "부품코드", "사양", "수량", "단위", "단가", "재료비", "근거"])
    for line in cost.lines:
        sheet.append(
            [
                line.part_name,
                line.part_id,
                _spec_text(line.spec_values),
                line.quantity,
                line.quantity_unit,
                line.unit_price,
                line.line_cost,
                line.price_basis.value,
            ]
        )
    sheet.append([])
    sheet.append(["총재료비", cost.total_material_cost if cost.total_material_cost is not None else "산출 불가"])
    sheet.append(["상태", cost.completeness.value])
    sheet.append(["통화", cost.currency])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def price_workbook(rows: list[dict[str, Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "부품단가"
    headers = ["부품코드", "부품명", "분류", "사양", "최신단가", "통화", "단위", "적용일", "관측수"]
    sheet.append(headers)
    for row in rows:
        sheet.append(
            [
                row["code"],
                row["name"],
                row["category"],
                row["spec"],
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


def _spec_text(spec_values: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(spec_values.items()))
