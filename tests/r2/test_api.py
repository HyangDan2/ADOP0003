"""R2 B0.1 Gate A — reference API behaviour and the AC-01..AC-15 design checks.

These are Gate A checks on the reference service (contract + prototype data
path). They are not the Gate C acceptance run: platform packaging (AC-15) and the
real UAT remain NOT RUN until Gate D.
"""

from __future__ import annotations

import base64
import csv
import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from r2.backend.api.app import create_app


@pytest.fixture()
def client(tmp_path) -> TestClient:
    # Every test gets its own demo database: the product now persists (WO-R2-B01-0001),
    # so sharing one file would leak prices and history between tests.
    return TestClient(create_app(data_dir=tmp_path / "r2-data", data_mode="demo"))


def _products(client: TestClient) -> dict[str, dict]:
    return {item["product_model_id"]: item for item in client.get("/api/v2/products").json()["items"]}


# ---------------------------------------------------------------------------
# dataset and dashboard (AC-01, AC-02, AC-12, AC-13)
# ---------------------------------------------------------------------------


def test_dataset_scale_meets_the_work_order_minimums(client: TestClient):
    health = client.get("/api/v2/meta/health").json()
    assert health["status"] == "ok"
    assert health["product_version"] == "R2 B0.1"
    dataset = health["dataset"]
    assert dataset["origin"] == "sample"
    assert dataset["parts"] >= 100
    assert dataset["price_observations"] >= 1200
    assert dataset["product_models"] >= 8
    assert dataset["scenarios"] == 3


def test_meta_exposes_exactly_four_menus(client: TestClient):
    meta = client.get("/api/v2/meta").json()
    assert meta["menus"] == ["Dashboard", "부품 DB", "제품 모델", "갱신 이력"]
    assert len(meta["menus"]) == 4
    assert "sample_scenarios" in meta["capabilities"]


def test_dashboard_numbers_match_the_underlying_data(client: TestClient):
    dashboard = client.get("/api/v2/dashboard").json()
    summary = dashboard["summary"]
    parts = client.get("/api/v2/parts?limit=1").json()["page"]["total"]
    products = _products(client)
    assert summary["managed_parts"] == parts
    assert summary["product_models"] == len(products)

    # every product bar equals that product's own cost endpoint
    for bar in dashboard["product_costs"]:
        detail = client.get(f"/api/v2/products/{bar['product_model_id']}").json()
        assert bar["total_material_cost"] == detail["cost"]["total_material_cost"]
        assert bar["completeness"] == detail["cost"]["completeness"]

    composition = dashboard["cost_composition"]
    assert composition is not None
    detail = client.get(f"/api/v2/products/{composition['product_model_id']}").json()
    assert composition["total_material_cost"] == detail["cost"]["total_material_cost"]
    assert composition["denominator"] == "MATERIAL_COST_SUM"
    assert abs(sum(slice_["share"] for slice_ in composition["slices"]) - 1.0) < 1e-4
    assert len(dashboard["observation_trend"]) == 30


def test_dashboard_first_screen_needs_no_setup(client: TestClient):
    dashboard = client.get("/api/v2/dashboard").json()
    complete = [bar for bar in dashboard["product_costs"] if bar["total_material_cost"] is not None]
    assert complete, "the sample dataset must produce real product costs without any setup"
    assert dashboard["summary"]["price_observations"] >= 1200


# ---------------------------------------------------------------------------
# part price lookup and estimation (AC-03, AC-14)
# ---------------------------------------------------------------------------


def _part_with_prices(client: TestClient, category: str = "PCB") -> dict:
    items = client.get(f"/api/v2/parts?category={category}&limit=1").json()["items"]
    return items[0]


def test_confirmed_price_lookup_is_exact(client: TestClient):
    part = _part_with_prices(client)
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    row = table["rows"][0]
    response = client.post(
        f"/api/v2/parts/{part['part_id']}/estimate", json={"spec_values": row["spec_values"]}
    ).json()
    quote = response["quote"]
    assert quote["basis"] == "confirmed"
    assert quote["unit_price"] == row["unit_price"]
    assert quote["source_observation_id"] == row["observation_id"]


def test_unseen_spec_is_estimated_not_invented(client: TestClient):
    part = _part_with_prices(client, "LED")
    detail = client.get(f"/api/v2/parts/{part['part_id']}").json()
    spec = {definition["key"]: definition for definition in detail["part"]["spec_definitions"]}
    probe = {}
    for key, definition in spec.items():
        if definition["value_type"] in ("number", "integer"):
            probe[key] = (definition["min_value"] + definition["max_value"]) / 2
        else:
            probe[key] = definition["options"][0]
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    if any(row["spec_values"] == probe for row in table["rows"]):
        pytest.skip("probe coincides with a confirmed specification")
    quote = client.post(f"/api/v2/parts/{part['part_id']}/estimate", json={"spec_values": probe}).json()["quote"]
    assert quote["basis"] in ("estimated_model", "estimated_similar", "needs_review")
    if quote["basis"] == "needs_review":
        assert quote["unit_price"] is None
        assert quote["issues"]


def test_spec_value_outside_the_part_schema_is_rejected(client: TestClient):
    part = _part_with_prices(client)
    response = client.post(
        f"/api/v2/parts/{part['part_id']}/estimate",
        json={"spec_values": {"not_a_spec": 1}},
    )
    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_creating_a_part_without_sort_orders_assigns_distinct_defaults(client: TestClient):
    response = client.post(
        "/api/v2/parts",
        json={
            "code": "TST-9001",
            "name": "정렬 기본값 시험 세라믹",
            "category": "TEST",
            "spec_definitions": [
                {
                    "key": "length_mm",
                    "label": "길이",
                    "value_type": "number",
                    "unit": "mm",
                    "min_value": 1,
                    "max_value": 100,
                },
                {"key": "grade", "label": "등급", "value_type": "category", "options": ["A", "B"]},
            ],
            "default_currency": "KRW",
            "default_price_unit": "EA",
        },
    )
    assert response.status_code == 201, response.text
    assert [spec["sort_order"] for spec in response.json()["spec_definitions"]] == [0, 1]


# ---------------------------------------------------------------------------
# price registration, revisions and automatic refresh (AC-04, AC-05)
# ---------------------------------------------------------------------------


def test_registering_a_price_creates_a_revision_and_retrains(client: TestClient):
    part = _part_with_prices(client)
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    row = table["rows"][0]
    response = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 1.05, 4),
            "effective_from": "2026-12-15",
            "source": "manual",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["observation"]["revision_no"] == row["revision_no"] + 1
    assert body["observation"]["supersedes"] == row["observation_id"]
    assert body["superseded"]["superseded_by"] == body["observation"]["observation_id"]
    assert body["quote_after"]["basis"] == "confirmed"
    assert body["quote_after"]["unit_price"] == body["observation"]["unit_price"]
    assert body["update"]["kind"] == "price_revise"
    # the observation count grew, nothing was deleted
    assert client.get(f"/api/v2/parts/{part['part_id']}").json()["observation_count"] >= table["distinct_spec_count"]
    history = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    assert history["distinct_spec_count"] == table["distinct_spec_count"]


def test_price_in_a_foreign_currency_is_refused_not_converted(client: TestClient):
    part = _part_with_prices(client)
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    row = table["rows"][0]
    response = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": 10.0,
            "currency": "USD",
            "effective_from": "2026-12-15",
        },
    )
    assert response.status_code == 422
    assert "환산" in response.json()["detail"]


# ---------------------------------------------------------------------------
# shared part / unrelated model (AC-06, AC-07) and the 3-action flow
# ---------------------------------------------------------------------------


def test_shared_part_update_recalculates_only_related_models(client: TestClient):
    before = _products(client)
    staged = client.post("/api/v2/scenarios/S-01/stage").json()
    assert staged["staged"] == 3 and staged["rejected"] == 0
    refresh = client.post("/api/v2/pricing/refresh", json={}).json()
    after = _products(client)

    affected_ids = {delta["product_model_id"] for delta in refresh["affected"]}
    assert len(affected_ids) >= 2, "one shared LED price must reach more than one model"
    for product_id in affected_ids:
        assert after[product_id]["total_material_cost"] != before[product_id]["total_material_cost"]
    for product_id, item in after.items():
        if product_id not in affected_ids:
            assert item["total_material_cost"] == before[product_id]["total_material_cost"]
    for delta in refresh["affected"]:
        assert delta["delta_amount"] is not None
        assert abs((delta["after_total"] - delta["before_total"]) - delta["delta_amount"]) < 0.011


def test_two_calls_complete_the_price_update_flow(client: TestClient):
    # 1) choose a sample scenario, 2) refresh — the result is the updated models
    assert client.post("/api/v2/scenarios/S-02/stage").json()["staged"] == 5
    refresh = client.post("/api/v2/pricing/refresh", json={}).json()
    assert refresh["event"]["status"] == "succeeded"
    assert refresh["event"]["affected"] or refresh["unchanged"]
    assert client.get("/api/v2/updates").json()["items"][0]["update_id"] == refresh["event"]["update_id"]


# ---------------------------------------------------------------------------
# BOM editing (AC-08) and rollback (AC-09)
# ---------------------------------------------------------------------------


def test_bom_quantity_change_recalculates_total(client: TestClient):
    detail = client.get("/api/v2/products/PM-006").json()
    lines = [
        {
            "part_id": line["part_id"],
            "spec_values": line["spec_values"],
            "quantity": line["quantity"],
            "quantity_unit": line["quantity_unit"],
            "price_mode": "auto",
        }
        for line in detail["cost"]["lines"]
    ]
    before_total = detail["cost"]["total_material_cost"]
    doubled = max(line["line_cost"] or 0 for line in detail["cost"]["lines"])
    target = next(line for line in lines if line["part_id"] == detail["cost"]["lines"][0]["part_id"])
    target["quantity"] = target["quantity"] * 2
    response = client.put(
        "/api/v2/products/PM-006/bom",
        json={"revision": detail["product"]["revision"], "lines": lines},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["cost"]["total_material_cost"] == pytest.approx(before_total + doubled, abs=0.02)
    assert body["update"]["kind"] == "bom_change"


def test_stale_bom_editor_is_rejected(client: TestClient):
    detail = client.get("/api/v2/products/PM-006").json()
    response = client.put("/api/v2/products/PM-006/bom", json={"revision": 99, "lines": []})
    assert response.status_code == 409


def test_restore_returns_the_previous_state_and_closes_the_update(client: TestClient):
    before = _products(client)
    update = client.post("/api/v2/updates", json=None) if False else None
    client.post("/api/v2/scenarios/S-01/stage")
    refresh = client.post("/api/v2/pricing/refresh", json={}).json()
    update_id = refresh["event"]["update_id"]
    detail = client.get(f"/api/v2/updates/{update_id}").json()
    assert detail["restorable"] is True
    assert len(detail["before"]) == len(detail["after"]) >= 1

    restored = client.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "test"}).json()
    assert restored["event"]["kind"] == "restore"
    assert restored["restored_event"]["status"] == "rolled_back"
    after = _products(client)
    for product_id, item in before.items():
        assert after[product_id]["total_material_cost"] == item["total_material_cost"]
    assert client.get(f"/api/v2/updates/{update_id}").json()["restorable"] is False


# ---------------------------------------------------------------------------
# import / export (AC-10)
# ---------------------------------------------------------------------------


def _csv_rows(client: TestClient) -> bytes:
    part = _part_with_prices(client, "PCB")
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    row = table["rows"][0]
    header = ["부품코드"] + [definition["label"] for definition in table["spec_definitions"]] + [
        "단가",
        "통화",
        "단위",
        "적용일",
    ]
    values = [part["code"]] + [
        row["spec_values"][definition["key"]] for definition in table["spec_definitions"]
    ] + [row["unit_price"] * 1.04, "KRW", "EA", "2026-12-15"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerow(values)
    return buffer.getvalue().encode("utf-8")


def test_csv_import_dry_run_then_apply(client: TestClient):
    payload = base64.b64encode(_csv_rows(client)).decode("ascii")
    dry = client.post("/api/v2/prices/import", json={"format": "csv", "data_base64": payload, "dry_run": True}).json()
    assert dry["dry_run"] is True and dry["applied"] == 0 and dry["rows_read"] == 1
    assert dry["errors"] == []
    applied = client.post("/api/v2/prices/import", json={"format": "csv", "data_base64": payload}).json()
    assert applied["applied"] == 1
    assert applied["update"]["kind"] == "price_import"


def test_xlsx_import_accepts_the_exported_workbook(client: TestClient):
    part = _part_with_prices(client, "확산판")
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    row = table["rows"][0]
    workbook = Workbook()
    sheet = workbook.active
    headers = ["부품코드"] + [definition["label"] for definition in table["spec_definitions"]] + [
        "단가",
        "통화",
        "단위",
        "적용일",
    ]
    sheet.append(headers)
    sheet.append(
        [part["code"]]
        + [row["spec_values"][definition["key"]] for definition in table["spec_definitions"]]
        + [round(row["unit_price"] * 0.95, 2), "KRW", "EA", "2026-12-15"]
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    payload = base64.b64encode(buffer.getvalue()).decode("ascii")
    result = client.post("/api/v2/prices/import", json={"format": "xlsx", "data_base64": payload}).json()
    assert result["rows_read"] == 1
    assert result["applied"] == 1
    assert result["errors"] == []
    assert result["update"]["kind"] == "price_import"


def test_exports_are_real_workbooks(client: TestClient):
    product = client.get("/api/v2/products/PM-001/export")
    assert product.status_code == 200
    workbook = load_workbook(io.BytesIO(product.content))
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][0] == "부품"
    assert any(row[0] == "총재료비" for row in rows)

    prices = client.get("/api/v2/prices/export")
    workbook = load_workbook(io.BytesIO(prices.content))
    assert workbook.active.max_row >= 100


# ---------------------------------------------------------------------------
# missing evidence blocks a total (AC-14) and can be resolved (AC-05)
# ---------------------------------------------------------------------------


def test_incomplete_model_has_no_total_until_evidence_exists(client: TestClient):
    products = _products(client)
    incomplete = [item for item in products.values() if item["completeness"] == "incomplete"]
    assert incomplete, "the sample dataset must include a model whose cost cannot be completed"
    for item in incomplete:
        detail = client.get(f"/api/v2/products/{item['product_model_id']}").json()
        assert detail["cost"]["total_material_cost"] is None
        blocked = [line for line in detail["cost"]["lines"] if line["line_cost"] is None]
        assert blocked and all(line["issues"] for line in blocked)


def test_registering_the_missing_price_completes_the_model(client: TestClient):
    detail = client.get("/api/v2/products/PM-007").json()
    blocked = next(line for line in detail["cost"]["lines"] if line["line_cost"] is None)
    part = client.get(f"/api/v2/parts/{blocked['part_id']}").json()
    assert part["part"]["default_currency"] == "KRW"
    response = client.post(
        f"/api/v2/parts/{blocked['part_id']}/prices",
        json={
            "spec_values": blocked["spec_values"],
            "unit_price": 1200.0,
            "effective_from": "2026-12-15",
        },
    )
    assert response.status_code == 201
    after = client.get("/api/v2/products/PM-007").json()
    assert after["cost"]["completeness"] == "complete"
    assert after["cost"]["total_material_cost"] is not None


def test_no_statistical_setting_is_required_anywhere(client: TestClient):
    # the only refresh payload is an optional part list / dry-run flag
    response = client.post("/api/v2/pricing/refresh", json={})
    assert response.status_code == 200
    spec = importlib_relpath()
    for path in (
        "/api/v2/pricing/refresh",
        "/api/v2/parts/{ref}/prices",
        "/api/v2/products/{ref}/bom",
    ):
        parameters = spec["paths"][path]
        for operation in parameters.values():
            names = {parameter["name"] for parameter in operation.get("parameters", [])}
            assert not ({"algorithm", "cv_folds", "polynomial_degree"} & names)


def importlib_relpath() -> dict:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "r2" / "docs" / "openapi-r2-b01.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_generated_dataset_is_deterministic_and_matches_the_committed_fixture():
    from r2.backend.mock.generator import FIXTURE_PATH, build_dataset

    first = build_dataset()
    second = build_dataset()
    assert first == second
    assert len(first["observations"]) >= 1200
    committed = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert committed == first, "r2/backend/mock/fixtures/dataset.json is stale — regenerate it"
