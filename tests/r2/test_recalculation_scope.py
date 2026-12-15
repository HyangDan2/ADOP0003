"""R2 B0.1 Gate B — 영향 범위와 재계산 증빙 (WO-R2-B01-0002 §4, boundary B-13).

Two questions the Acting PO asked to be provable, not asserted:

1. **영향 범위** — after a price change, exactly the product models that contain
   that part are recalculated; nothing reaches a model that does not use it, and
   nothing is left stale.
2. **재계산 증빙** — each recalculated model has a before/after pair with matching
   totals, a delta that equals the arithmetic, and a line-level explanation whose
   sum equals that delta.
"""

from __future__ import annotations

from tests.r2.r2_helpers import (
    confirmed_line,
    models_using,
    product_costs,
    product_detail,
)


def test_a_price_change_recalculates_exactly_the_models_that_use_the_part(client):
    line, row = confirmed_line(client, "PM-001")
    part_id = line["part_id"]
    costs_before = product_costs(client)
    users = models_using(costs_before, part_id)
    assert users

    response = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 1.1, 4),
            "effective_from": "2026-12-15",
            "source": "erp",
        },
    )
    assert response.status_code == 201
    body = response.json()
    affected = {delta["product_model_id"] for delta in body["affected"]}
    assert affected == users, "only the models that use this part may be recalculated"
    assert [delta["product_model_id"] for delta in body["affected"]] == sorted(affected)

    costs_after = product_costs(client)
    for product_id in users:
        assert costs_after[product_id]["total_material_cost"] != costs_before[product_id]["total_material_cost"]
    for product_id, cost in costs_before.items():
        if product_id in users:
            continue
        assert costs_after[product_id] == {**cost, "computed_at": costs_after[product_id]["computed_at"]}


def test_an_unchanged_value_records_history_without_recalculating_anything(client):
    line, row = confirmed_line(client, "PM-002")
    part_id = line["part_id"]
    costs_before = product_costs(client)
    # same specification, same value, same 적용일: a real revision that changes no number
    response = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": row["unit_price"],
            "effective_from": row["effective_from"],
            "source": "erp",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["observation"]["revision_no"] == row["revision_no"] + 1
    assert body["affected"] == [], "an identical calculation must not claim an affected model"
    assert body["update"]["before_snapshot_ids"] == []
    assert body["update"]["after_snapshot_ids"] == []
    costs_after = product_costs(client)
    for product_id, cost in costs_before.items():
        assert costs_after[product_id]["total_material_cost"] == cost["total_material_cost"]
        assert [item["unit_price"] for item in costs_after[product_id]["lines"]] == [
            item["unit_price"] for item in cost["lines"]
        ]
    # no number moved, but the line now cites the revision that carries it
    updated = next(
        item for item in costs_after["PM-002"]["lines"] if item["bom_line_id"] == line["bom_line_id"]
    )
    assert updated["evidence"]["observation_id"] == body["observation"]["observation_id"]
    assert updated["evidence"]["revision_no"] == body["observation"]["revision_no"]
    detail = client.get(f"/api/v2/updates/{body['update']['update_id']}").json()
    assert detail["line_changes"] == []


def test_every_affected_model_has_a_matching_before_and_after_snapshot(client):
    line, row = confirmed_line(client, "PM-001")
    response = client.post(
        f"/api/v2/parts/{line['part_id']}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 0.8, 4),
            "effective_from": "2026-12-15",
            "source": "erp",
        },
    )
    update_id = response.json()["update"]["update_id"]
    detail = client.get(f"/api/v2/updates/{update_id}").json()
    event = detail["event"]
    assert len(detail["before"]) == len(detail["after"]) == len(event["affected"]) >= 1
    assert event["before_snapshot_ids"] and len(event["before_snapshot_ids"]) == len(event["affected"])
    assert event["after_snapshot_ids"] and len(event["after_snapshot_ids"]) == len(event["affected"])

    by_model_after = {snapshot["product_model_id"]: snapshot for snapshot in detail["after"]}
    by_model_before = {snapshot["product_model_id"]: snapshot for snapshot in detail["before"]}
    for delta in event["affected"]:
        product_id = delta["product_model_id"]
        after = by_model_after[product_id]
        before = by_model_before[product_id]
        assert delta["after_total"] == after["total_material_cost"]
        assert delta["before_total"] == before["total_material_cost"]
        assert abs(delta["delta_amount"] - (after["total_material_cost"] - before["total_material_cost"])) < 0.011
        assert abs(delta["delta_pct"] - delta["delta_amount"] / before["total_material_cost"] * 100) < 1e-3
        # the snapshot keeps the evidence of each line, so the change can be explained later
        assert all(snapshot_line["evidence"] for snapshot_line in after["lines"])


def test_a_bulk_update_reaches_each_model_only_through_its_own_part(client):
    detached = client.post(
        "/api/v2/parts",
        json={
            "code": "ZZZ-9101",
            "name": "미사용 부품",
            "category": "TEST",
            "spec_definitions": [
                {"key": "size_mm", "label": "크기", "value_type": "number", "unit": "mm", "sort_order": 0}
            ],
            "default_currency": "KRW",
            "default_price_unit": "EA",
        },
    ).json()
    line_one, row_one = confirmed_line(client, "PM-001")
    line_two, row_two = confirmed_line(client, "PM-004")
    costs_before = product_costs(client)
    users = models_using(costs_before, line_one["part_id"]) | models_using(costs_before, line_two["part_id"])

    response = client.post(
        "/api/v2/prices/bulk",
        json={
            "rows": [
                {
                    "part_id": line_one["part_id"],
                    "spec_values": row_one["spec_values"],
                    "unit_price": round(row_one["unit_price"] * 1.2, 4),
                    "effective_from": "2026-12-15",
                    "source": "erp",
                },
                {
                    "part_id": line_two["part_id"],
                    "spec_values": row_two["spec_values"],
                    "unit_price": round(row_two["unit_price"] * 0.9, 4),
                    "effective_from": "2026-12-15",
                    "source": "erp",
                },
                {
                    "part_id": detached["part_id"],
                    "spec_values": {"size_mm": 5.0},
                    "unit_price": 1000.0,
                    "effective_from": "2026-12-15",
                    "source": "erp",
                },
            ]
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] == 3
    affected = {delta["product_model_id"] for delta in body["affected"]}
    assert affected == users
    costs_after = product_costs(client)
    for product_id, cost in costs_before.items():
        if product_id in users:
            assert costs_after[product_id]["total_material_cost"] != cost["total_material_cost"]
        else:
            assert costs_after[product_id]["total_material_cost"] == cost["total_material_cost"]


def test_a_bom_change_recalculates_only_that_model(client):
    detail = product_detail(client, "PM-006")
    costs_before = product_costs(client)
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
    lines[-1]["quantity"] = lines[-1]["quantity"] * 2
    response = client.put(
        "/api/v2/products/PM-006/bom",
        json={"revision": detail["product"]["revision"], "lines": lines},
    )
    assert response.status_code == 200
    body = response.json()
    assert [delta["product_model_id"] for delta in body["update"]["affected"]] == ["PM-006"]
    costs_after = product_costs(client)
    for product_id, cost in costs_before.items():
        if product_id == "PM-006":
            continue
        assert costs_after[product_id]["total_material_cost"] == cost["total_material_cost"]


def test_recalculating_twice_over_the_same_state_is_a_no_op(client):
    client.post("/api/v2/scenarios/S-01/stage")
    first = client.post("/api/v2/pricing/refresh", json={}).json()
    assert first["affected"]
    second = client.post("/api/v2/pricing/refresh", json={}).json()
    assert second["affected"] == []
    assert second["event"]["before_snapshot_ids"] == []
    assert second["event"]["after_snapshot_ids"] == []


def test_restoring_an_update_puts_back_totals_and_evidence(client):
    line, row = confirmed_line(client, "PM-001")
    costs_before = product_costs(client)
    response = client.post(
        f"/api/v2/parts/{line['part_id']}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 1.3, 4),
            "effective_from": "2026-12-15",
            "source": "erp",
        },
    )
    update_id = response.json()["update"]["update_id"]
    moved = product_costs(client)
    assert moved != costs_before

    restored = client.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "증빙 확인"}).json()
    assert restored["restored_event"]["status"] == "rolled_back"
    after = product_costs(client)
    for product_id, cost in costs_before.items():
        assert after[product_id]["total_material_cost"] == cost["total_material_cost"], product_id
    for product_id in models_using(costs_before, line["part_id"]):
        for line_before, line_after in zip(
            product_costs(client)[product_id]["lines"], costs_before[product_id]["lines"]
        ):
            assert line_after["evidence"]["observation_id"] == line_before["evidence"]["observation_id"]
    # a restored update cannot be restored twice
    assert client.post(f"/api/v2/updates/{update_id}/restore", json={}).status_code == 409
