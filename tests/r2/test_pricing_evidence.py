"""R2 B0.1 Gate B — 제품 단가 근거가 화면까지 전달되는지 (WO-R2-B01-0002 §2, §4).

A number a user reads as "단가" must be traceable: which confirmed observation
(with which 적용일 and source), which learned relation, which similar
specification, or which hand-typed BOM price. A number the engine refuses must
say why. These tests read that evidence off the wire, not off the internals.
"""

from __future__ import annotations

from datetime import date

from r2.backend.service.pricing import utcnow
from tests.r2.r2_helpers import confirmed_line, product_costs, product_detail

#: the engine dates its calculations in UTC, so the tests read the same "today"
TODAY = utcnow().date()

KIND_FOR_BASIS = {
    "confirmed": "confirmed",
    "estimated_model": "estimated",
    "estimated_similar": "estimated",
    "contract_fixed": "fixed",
    "needs_review": "none",
}


def test_every_line_carries_evidence_that_matches_its_basis(client):
    checked = 0
    for cost in product_costs(client).values():
        for line in cost["lines"]:
            evidence = line["evidence"]
            assert evidence is not None, line["bom_line_id"]
            assert evidence["basis"] == line["price_basis"]
            assert evidence["kind"] == KIND_FOR_BASIS[line["price_basis"]]
            checked += 1
            if line["line_cost"] is None:
                assert line["reason"], "a blocked line must state its reason"
                assert evidence["note"] == line["reason"]
                assert line["issues"]
                assert evidence["kind"] == "none"
                continue
            assert line["price_basis"] != "needs_review"
            if line["price_basis"] == "confirmed":
                assert evidence["observation_id"] == line["source_observation_id"]
                assert evidence["effective_from"]
                assert evidence["source"]
                assert evidence["age_days"] is not None
                assert evidence["stale"] == (evidence["age_days"] >= 270)
            elif line["price_basis"] == "estimated_model":
                assert evidence["model_id"] == line["model_id"]
                assert evidence["model_trained_at"]
                assert evidence["training_observations"] >= 6
                assert evidence["observation_id"] is None
            elif line["price_basis"] == "contract_fixed":
                assert evidence["provenance"], "a fixed price must state where it came from"
                assert evidence["observation_id"] is None
                assert evidence["model_id"] is None
    assert checked >= 40, "the sample dataset must exercise the evidence path"


def test_a_confirmed_line_shows_its_effective_date_source_and_age(client):
    line, row = confirmed_line(client, "PM-001")
    evidence = line["evidence"]
    assert line["price_basis"] == "confirmed"
    assert evidence["observation_id"] == row["observation_id"]
    assert evidence["effective_from"] == row["effective_from"]
    assert evidence["source"] == row["source"]
    assert evidence["revision_no"] == row["revision_no"]
    assert evidence["as_of"] == TODAY.isoformat()
    expected_age = (TODAY - date.fromisoformat(row["effective_from"])).days
    assert evidence["age_days"] == expected_age
    assert row["age_days"] == expected_age
    assert evidence["stale"] == row["stale"]
    assert "적용일" in evidence["note"]


def test_an_estimated_line_names_the_relation_that_produced_it(client):
    detail = product_detail(client, "PM-004")
    estimated = [line for line in detail["cost"]["lines"] if line["price_basis"] == "estimated_model"]
    assert estimated, "the sample dataset must include a model-estimated line"
    for line in estimated:
        evidence = line["evidence"]
        assert evidence["kind"] == "estimated"
        assert evidence["model_id"] == line["model_id"]
        assert evidence["model_id"].startswith("PM-")
        assert evidence["training_observations"] >= 6
        assert "학습 표본" in evidence["note"]


def test_a_blocked_line_reports_a_reason_the_screen_can_show(client):
    detail = product_detail(client, "PM-007")
    blocked = [line for line in detail["cost"]["lines"] if line["line_cost"] is None]
    assert blocked
    for line in blocked:
        assert line["reason"].strip()
        assert line["issues"]
        assert line["evidence"]["kind"] == "none"
        assert line["evidence"]["note"] == line["reason"]


def test_a_new_price_moves_the_line_evidence_not_just_the_total(client):
    line, row = confirmed_line(client, "PM-001")
    part_id, spec = line["part_id"], row["spec_values"]
    new_price = round(row["unit_price"] * 1.25, 4)
    response = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": spec,
            "unit_price": new_price,
            "effective_from": "2026-12-15",
            "source": "erp",
            "source_ref": "PO-2026-12",
        },
    )
    assert response.status_code == 201
    update_id = response.json()["update"]["update_id"]
    detail = client.get(f"/api/v2/updates/{update_id}").json()


    moved = [
        change
        for change in detail["line_changes"]
        if change["part_id"] == part_id and change["bom_line_id"] == line["bom_line_id"]
    ]
    assert moved, "the changed line must appear in the recalculation evidence"
    change = moved[0]
    assert change["after_observation_id"] == response.json()["observation"]["observation_id"]
    assert change["before_basis"] == "confirmed" and change["after_basis"] == "confirmed"
    assert change["after_unit_price"] == new_price
    assert abs((change["after_unit_price"] - change["before_unit_price"]) - change["delta_unit_price"]) < 1e-6
    assert abs(
        (change["after_line_cost"] - change["before_line_cost"]) - change["delta_line_cost"]
    ) < 0.011
    assert abs(change["delta_line_cost"] - line["quantity"] * change["delta_unit_price"]) < 0.02

    # every line change belongs to a model the update reports as affected
    affected = {delta["product_model_id"] for delta in detail["event"]["affected"]}
    assert {change["product_model_id"] for change in detail["line_changes"]} <= affected

    # and the line-level deltas explain the product-level delta
    for delta in detail["event"]["affected"]:
        explained = sum(
            change["delta_line_cost"] or 0.0
            for change in detail["line_changes"]
            if change["product_model_id"] == delta["product_model_id"]
        )
        assert abs(explained - delta["delta_amount"]) < 0.02, delta["product_model_id"]


def test_a_missing_price_appearing_is_explained_without_inventing_a_before_number(client):
    detail = product_detail(client, "PM-007")
    assert detail["cost"]["completeness"] == "incomplete"
    blocked = next(item for item in detail["cost"]["lines"] if item["line_cost"] is None)
    response = client.post(
        f"/api/v2/parts/{blocked['part_id']}/prices",
        json={"spec_values": blocked["spec_values"], "unit_price": 1200.0, "effective_from": "2026-12-15"},
    )
    assert response.status_code == 201
    update_id = response.json()["update"]["update_id"]
    detail_after = client.get(f"/api/v2/updates/{update_id}").json()
    change = next(
        item for item in detail_after["line_changes"] if item["bom_line_id"] == blocked["bom_line_id"]
    )
    assert change["before_basis"] == "needs_review"
    assert change["after_basis"] == "confirmed"
    assert change["before_unit_price"] is None and change["after_unit_price"] == 1200.0
    # there was no priced before-state, so no "change" number is claimed for it
    assert change["delta_unit_price"] is None and change["delta_line_cost"] is None
    assert change["after_observation_id"] == response.json()["observation"]["observation_id"]
    assert detail_after["event"]["affected"][0]["delta_amount"] is None
    assert product_detail(client, "PM-007")["cost"]["completeness"] == "complete"


def test_the_price_table_keeps_the_effective_date_and_marks_its_age(client):
    part = client.get("/api/v2/parts?category=LED&limit=1").json()["items"][0]
    table = client.get(f"/api/v2/parts/{part['part_id']}/price-table").json()
    assert table["rows"]
    for row in table["rows"]:
        assert row["in_effect"] is True
        assert row["age_days"] == (TODAY - date.fromisoformat(row["effective_from"])).days
        assert row["stale"] == (row["age_days"] >= 270)
    # the date itself is never hidden — that is how the user sees an outdated price
    assert all(row["effective_from"] for row in table["rows"])
    assert table["distinct_spec_count"] == len(table["rows"])
