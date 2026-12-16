"""R2 B0.1 Gate B — Excel/CSV 가져오기·내보내기 전송 계층 검증 (AC-10).

These tests drive the transfer layer the way the 부품 DB screen does: a real file
is uploaded, rows that cannot be read exactly come back as row errors with the
spreadsheet row number, and the same file exported by the product can be read
back in. No price is ever guessed or converted.
"""

from __future__ import annotations

import base64
import csv
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from r2.backend.api.app import create_app
from r2.backend.service.transfer import (
    MAX_IMPORT_ROWS,
    decode_base64,
    parse_rows,
    price_workbook,
    product_workbook,
)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture()
def parts(client: TestClient) -> dict:
    return client.app.state.engine.parts  # type: ignore[attr-defined]


def _csv(rows: list[list[object]], *, encoding: str = "utf-8", delimiter: str = ",") -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode(encoding)


def _xlsx(rows: list[list[object]], *, sheet: str = "Sheet") -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet
    for row in rows:
        worksheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _codes(errors) -> list[tuple[int, str]]:
    return [(error.row, error.code) for error in errors]


# ---------------------------------------------------------------------------
# 헤더 인식 · 값 해석
# ---------------------------------------------------------------------------


def test_korean_headers_and_comma_numbers_are_read_as_one_row(parts):
    data = _csv(
        [
            ["부품코드", "크기(mm)", "광효율", "소비전력", "단가(원)", "적용일"],
            ["LED-0001", "4.4", "170", "1.4", "1,234.5", "2026-12-15"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert len(rows) == 1
    row = rows[0]
    assert row.part_code == "LED-0001"
    assert row.spec_values == {"size_mm": 4.4, "efficacy_lm_w": 170.0, "power_w": 1.4}
    assert row.unit_price == 1234.5
    assert row.currency == "KRW" and row.price_unit == "EA"
    assert row.effective_from.isoformat() == "2026-12-15"
    assert row.source == "import"


def test_a_free_text_source_cell_is_kept_as_provenance(parts):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "출처"],
            ["LED-0001", 4.4, 170, 1.4, 300, "거래처 견적 2026-12"],
            ["LED-0001", 4.4, 170, 1.4, 310, "ERP"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert rows[0].source == "import" and rows[0].source_ref == "거래처 견적 2026-12"
    assert rows[1].source == "erp" and rows[1].source_ref is None


def test_cp949_tab_separated_file_from_excel_korea_is_read(parts):
    data = _csv(
        [
            ["품번", "면적", "Layer", "두께", "단가"],
            ["PCB-0001", "1,200", "4", "1.2", "2,500"],
        ],
        encoding="cp949",
        delimiter="\t",
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert rows[0].spec_values == {"area_mm2": 1200.0, "layer_count": 4, "thickness_mm": 1.2}
    assert rows[0].unit_price == 2500.0


def test_part_can_be_identified_by_name_instead_of_code(parts):
    data = _csv(
        [
            ["부품명", "크기", "광효율", "소비전력", "단가"],
            ["LED C01", "4.4", "170", "1.4", "300"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert rows[0].part_code == "LED-0001"


def test_a_title_row_above_the_header_is_skipped_in_excel(parts):
    data = _xlsx(
        [
            ["2026년 12월 단가 정리(합성)"],
            [],
            ["부품코드", "면적", "Layer", "두께", "단가", "적용일"],
            ["PCB-0002", 1500, 4, 1.0, 3100, "2026-12-01"],
        ]
    )
    rows, errors = parse_rows(data, fmt="xlsx", parts=parts)
    assert errors == []
    assert len(rows) == 1
    assert rows[0].spec_values == {"area_mm2": 1500.0, "layer_count": 4, "thickness_mm": 1.0}
    assert rows[0].effective_from.isoformat() == "2026-12-01"


def test_excel_date_cells_and_comma_numeric_cells_are_accepted(parts):
    from datetime import date

    data = _xlsx(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "적용일"],
            ["LED-0002", 2.8, 186, 1.75, 305.12, date(2026, 11, 30)],
        ]
    )
    rows, errors = parse_rows(data, fmt="xlsx", parts=parts)
    assert errors == []
    assert rows[0].effective_from.isoformat() == "2026-11-30"


def test_a_spec_summary_column_is_understood(parts):
    data = _csv(
        [
            ["부품코드", "사양", "단가", "적용일"],
            ["LED-0001", "size_mm=4.4, efficacy_lm_w=170, power_w=1.4", "400", "2026-12-15"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert rows[0].spec_values == {"size_mm": 4.4, "efficacy_lm_w": 170.0, "power_w": 1.4}


def test_category_values_are_matched_to_the_offered_options(parts):
    data = _csv(
        [
            ["부품코드", "면적", "종류", "등급", "단가", "적용일"],
            ["FLM-0002", 1000, "diffuser", "a", "510", "2026-12-15"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert errors == []
    assert rows[0].spec_values["film_type"] == "DIFFUSER"


# ---------------------------------------------------------------------------
# 오류 행 분리 — 값을 추측하지 않는다
# ---------------------------------------------------------------------------


def test_unknown_part_is_reported_with_its_spreadsheet_row_number(parts):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가"],
            ["LED-0001", 4.4, 170, 1.4, 300],
            ["NOPE-9", 4.4, 170, 1.4, 300],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert len(rows) == 1
    assert _codes(errors) == [(3, "unknown_part")]
    assert "NOPE-9" in errors[0].message


def test_currency_and_unit_are_refused_not_converted(parts):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "통화", "단위"],
            ["LED-0003", 4.4, 170, 1.4, 300, "USD", "EA"],
            ["LED-0003", 4.4, 170, 1.4, 300, "KRW", "M2"],
            ["LED-0003", 4.4, 170, 1.4, 300, "KRW", "EA"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert len(rows) == 1
    assert _codes(errors) == [(2, "currency_mismatch"), (3, "unit_mismatch")]


def test_missing_required_spec_and_bad_values_are_row_errors(parts):
    data = _csv(
        [
            ["부품코드", "면적", "Layer", "두께", "단가"],
            ["PCB-0003", 1000, "4", "1.2", 500],
            ["PCB-0003", 1000, "4.5", "1.2", 500],
            ["PCB-0003", 1000, "4", "", 500],
            ["PCB-0003", 1000, "4", "1.2", "삼백"],
            ["PCB-0003", 1000, "4", "1.2", ""],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert len(rows) == 1
    assert _codes(errors) == [
        (3, "invalid_spec_value"),
        (4, "spec_mismatch"),
        (5, "invalid_price"),
        (6, "missing_price"),
    ]


def test_an_unreadable_date_is_an_error_not_today(parts):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "적용일"],
            ["LED-0004", 4.4, 170, 1.4, 300, "12월 15일"],
        ]
    )
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert rows == []
    assert _codes(errors) == [(2, "invalid_date")]


def test_a_missing_price_or_part_column_stops_the_file(parts):
    data = _csv([["부품코드", "크기", "광효율", "소비전력"], ["LED-0001", 4.4, 170, 1.4]])
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert rows == []
    assert errors[0].code == "missing_column" and errors[0].column == "단가"

    data = _csv([["이름", "단가"], ["LED C01", 300]])
    rows, errors = parse_rows(data, fmt="csv", parts=parts)
    assert rows == []
    assert errors[0].code == "missing_column" and errors[0].column == "부품코드"


def test_an_empty_file_is_reported(parts):
    rows, errors = parse_rows(b"", fmt="csv", parts=parts)
    assert rows == []
    assert errors[0].code == "empty_file"


def test_a_file_larger_than_the_batch_limit_is_refused_before_reading(parts):
    header = ["부품코드", "크기", "광효율", "소비전력", "단가"]
    body = [["LED-0001", 4.4, 170, 1.4, 300] for _ in range(MAX_IMPORT_ROWS + 1)]
    rows, errors = parse_rows(_csv([header, *body]), fmt="csv", parts=parts)
    assert rows == []
    assert errors[0].code == "too_many_rows"


def test_base64_that_is_not_a_file_raises_a_validation_error():
    with pytest.raises(ValueError):
        decode_base64("이건 base64가 아님")


# ---------------------------------------------------------------------------
# 내보내기 → 다시 가져오기
# ---------------------------------------------------------------------------


def test_exported_price_workbook_can_be_imported_back(client: TestClient, parts):
    content = client.get("/api/v2/prices/export").content
    rows, errors = parse_rows(content, fmt="xlsx", parts=parts)
    assert errors == []
    assert len(rows) >= 100
    assert all(row.unit_price > 0 for row in rows)
    assert all(row.spec_values for row in rows)


def test_price_workbook_keeps_one_column_per_spec_key():
    content = price_workbook(
        [
            {
                "code": "LED-0001",
                "name": "LED C01",
                "category": "LED",
                "spec": "power_w=1.4, size_mm=4.4",
                "price": 300.0,
                "currency": "KRW",
                "price_unit": "EA",
                "effective_from": "2026-12-15",
                "count": 12,
            }
        ]
    )
    sheet = load_workbook(io.BytesIO(content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][:4] == ("부품코드", "부품명", "분류", "사양")
    assert list(rows[0][4:6]) == ["power_w", "size_mm"]
    assert rows[1][4] == 1.4 and rows[1][6] == 300.0


def test_bom_export_labels_null_total_as_unavailable(client: TestClient):
    products = client.get("/api/v2/products").json()["items"]
    incomplete = next(item for item in products if item["completeness"] == "incomplete")
    detail = client.get(f"/api/v2/products/{incomplete['product_model_id']}").json()
    from r2.backend.service.transfer import product_workbook as build

    content = build(detail["product"]["name"], client.app.state.engine.cost(incomplete["product_model_id"]))  # type: ignore[attr-defined]
    text = [
        [cell for cell in row]
        for row in load_workbook(io.BytesIO(content)).active.iter_rows(values_only=True)
    ]
    assert ["총재료비", "산출 불가"] in [row[:2] for row in text]
    assert any(row[0] == "안내" for row in text)


# ---------------------------------------------------------------------------
# 화면과 같은 경로(API)로 확인
# ---------------------------------------------------------------------------


def test_import_endpoint_applies_valid_rows_and_reports_the_rest(client: TestClient):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "통화", "단위", "적용일", "출처"],
            ["LED-0005", 4.4, 170, 1.4, 999.5, "KRW", "EA", "2026-12-15", "거래처 견적"],
            ["LED-0005", 4.4, 170, 1.4, 999.5, "USD", "EA", "2026-12-15", "거래처 견적"],
            ["없는부품", 4.4, 170, 1.4, 999.5, "KRW", "EA", "2026-12-15", ""],
        ]
    )
    payload = base64.b64encode(data).decode("ascii")

    preview = client.post(
        "/api/v2/prices/import", json={"format": "csv", "data_base64": payload, "dry_run": True}
    ).json()
    assert preview["dry_run"] is True
    # rows_read counts the rows the file yielded for validation; rejected rows are
    # returned separately with their spreadsheet row numbers.
    assert preview["rows_read"] == 1
    assert preview["applied"] == 0
    # `rejected` counts every rejected row, including the rows the file reader
    # refused before the engine saw them (N-02).
    assert preview["rejected"] == 2
    assert len(preview["errors"]) == 2
    assert {error["row"] for error in preview["errors"]} == {3, 4}
    assert preview["update"] is None

    applied = client.post("/api/v2/prices/import", json={"format": "csv", "data_base64": payload}).json()
    assert applied["applied"] == 1
    assert applied["rejected"] == 2
    assert len(applied["errors"]) == 2
    assert applied["update"]["kind"] == "price_import"
    assert "오류 2건" in applied["update"]["message"]

    prices = client.get("/api/v2/parts/LED-0005/price-table").json()
    assert any(row["unit_price"] == 999.5 for row in prices["rows"])


def test_import_endpoint_refuses_a_foreign_currency_file_without_converting(client: TestClient):
    data = _csv(
        [
            ["부품코드", "크기", "광효율", "소비전력", "단가", "통화", "적용일"],
            ["LED-0006", 4.4, 170, 1.4, 100, "USD", "2026-12-15"],
        ]
    )
    payload = base64.b64encode(data).decode("ascii")
    before = len(client.get("/api/v2/parts/LED-0006/price-table").json()["rows"])
    result = client.post("/api/v2/prices/import", json={"format": "csv", "data_base64": payload}).json()
    assert result["applied"] == 0
    assert result["errors"][0]["code"] == "currency_mismatch"
    after = client.get("/api/v2/parts/LED-0006/price-table").json()["rows"]
    assert len(after) == before
    assert all(row["currency"] == "KRW" for row in after)
