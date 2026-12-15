"""R2 B0.1 Gate B — WO-R2-B01-0002: the six unresolved pricing policies.

``PO-GATE_A-PASS-20261215-001`` fixed six behaviours for B0.1. Gate A described
them in a document and left them implicit in the reference prototype; these
tests pin them against the engine, one test per policy, plus a register check so
a policy can never be added or dropped without its evidence.

Each policy also records *how* it must fail: a blocked price keeps its reason,
and nothing is quietly converted, widened or invented.
"""

from __future__ import annotations

from datetime import date

import pytest

from r2.backend.core.contracts.entities import BomLine
from r2.backend.core.contracts.enums import (
    ObservationState,
    PriceBasis,
    RecordOrigin,
)
from r2.backend.service.policy import (
    POLICY_REGISTER,
    SIMILAR_DISTANCE_IS_SYNTHETIC_REFERENCE,
    SIMILAR_MAX_RELATIVE_DISTANCE,
    STALE_PRICE_DAYS,
    fixed_price_source,
    price_age_days,
    price_is_stale,
    similar_distance_allowed,
    similar_substitute_allowed,
)
from r2.backend.service.pricing import (
    latest_active_observation,
    make_quote,
    spec_fingerprint,
    train_pricer,
)
from tests.r2.r2_helpers import (
    confirmed_line,
    first_price_row,
    models_using,
    product_costs,
    product_detail,
)


# ---------------------------------------------------------------------------
# the register itself
# ---------------------------------------------------------------------------


def test_the_six_fixed_policies_are_all_registered_with_their_evidence():
    codes = [policy.code for policy in POLICY_REGISTER]
    assert codes == [
        "P-01-currency-no-conversion",
        "P-02-unit-no-conversion",
        "P-03-latest-effective-observation",
        "P-04-fixed-price-provenance",
        "P-05-part-level-isolation",
        "P-06-similar-needs-evidence",
    ]
    for policy in POLICY_REGISTER:
        assert policy.title.strip(), policy.code
        assert policy.decision.strip(), policy.code
        assert policy.enforcement.strip(), policy.code
        # every policy names the test that pins it, in this file
        assert policy.test.startswith("tests/r2/test_pricing_policy.py::test_policy_"), policy.code
    # nothing in the register is a user-facing setting
    register_fields = set().union(*(set(policy.__dict__) for policy in POLICY_REGISTER))
    assert not ({"algorithm", "cv_folds", "polynomial_degree", "learning_rate"} & register_fields)


# ---------------------------------------------------------------------------
# P-01 — no currency conversion: never add two currencies, always say why
# ---------------------------------------------------------------------------


def test_policy_01_a_foreign_currency_is_blocked_not_added(client):
    # the sample dataset carries one USD part (P-0043) used by a KRW model
    detail = product_detail(client, "PM-008")
    assert detail["cost"]["completeness"] == "incomplete"
    assert detail["cost"]["total_material_cost"] is None
    blocked = [line for line in detail["cost"]["lines"] if line["line_cost"] is None]
    assert blocked
    for line in blocked:
        assert "currency_mismatch" in line["issues"]
        assert "환산" in line["reason"]

    # no model ever adds two currencies: every priced line is in the model's currency
    for cost in product_costs(client).values():
        for line in cost["lines"]:
            if line["line_cost"] is not None:
                assert line["currency"] == cost["currency"]

    # a price in another currency is refused at the door, with the reason
    part, before_detail, row = first_price_row(client)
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
    after_detail = client.get(f"/api/v2/parts/{part['part_id']}").json()
    assert after_detail["observation_count"] == before_detail["observation_count"]


def test_policy_01_a_quote_for_another_currency_carries_no_price(synthetic):
    part = synthetic.part()
    observations = [synthetic.observation(part, size=10.0, price=1000.0)]
    quote = make_quote(part, observations, {"size_mm": 10.0, "grade": "A"}, currency="USD")
    assert quote.basis is PriceBasis.NEEDS_REVIEW
    assert quote.unit_price is None
    assert "currency_mismatch" in [issue.value for issue in quote.issues]
    assert quote.evidence is not None and quote.evidence.kind.value == "none"
    assert "환산" in quote.evidence.note


# ---------------------------------------------------------------------------
# P-02 — no unit conversion: only identical units multiply
# ---------------------------------------------------------------------------


def test_policy_02_a_different_unit_is_never_converted(client):
    detail = product_detail(client, "PM-006")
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
    assert all(line["line_cost"] is not None for line in detail["cost"]["lines"])
    assert detail["cost"]["total_material_cost"] is not None

    # the same quantities, but one line now asks for m² where the part is priced per EA
    lines[0]["quantity_unit"] = "M2"
    response = client.put(
        "/api/v2/products/PM-006/bom",
        json={"revision": detail["product"]["revision"], "lines": lines},
    )
    assert response.status_code == 200
    cost = response.json()["cost"]
    assert cost["completeness"] == "incomplete"
    assert cost["total_material_cost"] is None
    mismatched = cost["lines"][0]
    assert mismatched["line_cost"] is None
    assert "unit_mismatch" in mismatched["issues"]
    assert "환산" in mismatched["reason"]
    # the other lines stay priced line by line — nothing was converted to fill the gap
    assert all(line["line_cost"] is not None for line in cost["lines"][1:])


def test_policy_02_a_quote_for_another_unit_carries_no_price(synthetic):
    part = synthetic.part()
    observations = [synthetic.observation(part, size=10.0, price=1000.0)]
    quote = make_quote(part, observations, {"size_mm": 10.0, "grade": "A"}, price_unit="M2")
    assert quote.basis is PriceBasis.NEEDS_REVIEW
    assert quote.unit_price is None
    assert "unit_mismatch" in [issue.value for issue in quote.issues]


# ---------------------------------------------------------------------------
# P-03 — latest value among observations whose 적용일 has arrived; no expiry
# ---------------------------------------------------------------------------


def test_policy_03_only_observations_effective_by_the_calculation_date_apply(client, engine):
    line, row = confirmed_line(client, "PM-001")
    part_id = line["part_id"]
    users = models_using(product_costs(client), part_id)
    assert users, "the fixture must place the probed part in a model"
    leader = sorted(users)[0]
    before = product_costs(client)[leader]

    # a price dated in the future is recorded but must not be used yet
    response = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 3, 4),
            "effective_from": "2027-06-01",
            "source": "contract",
        },
    )
    assert response.status_code == 201
    future = response.json()["observation"]
    assert response.json()["affected"] == []
    after = product_detail(client, leader)["cost"]
    assert after["total_material_cost"] == before["total_material_cost"]

    quote_now = client.post(
        f"/api/v2/parts/{part_id}/estimate", json={"spec_values": row["spec_values"]}
    ).json()["quote"]
    assert quote_now["basis"] == "confirmed"
    assert quote_now["source_observation_id"] == row["observation_id"]
    assert quote_now["evidence"]["effective_from"] == row["effective_from"]

    # the table keeps the 적용일 and marks the not-yet-effective row
    table = client.get(f"/api/v2/parts/{part_id}/price-table").json()
    future_row = next(item for item in table["rows"] if item["observation_id"] == future["observation_id"])
    assert future_row["in_effect"] is False
    assert future_row["effective_from"] == "2027-06-01"

    # from its 적용일 onward it is the value in force
    reproduced = engine.cost_as_of(leader, date(2027, 7, 1))
    later = next(item for item in reproduced.lines if item.part_id == part_id)
    assert later.source_observation_id == future["observation_id"]
    assert later.unit_price == future["unit_price"]


def test_policy_03_a_backdated_correction_replaces_the_value_it_corrects(client):
    part, _detail, row = first_price_row(client, "광학필름")
    backdated = date.fromisoformat(row["effective_from"]).replace(year=2025)
    response = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 1.5, 4),
            "effective_from": backdated.isoformat(),
            "source": "contract",
        },
    )
    assert response.status_code == 201
    corrected = response.json()["observation"]
    assert corrected["revision_no"] == row["revision_no"] + 1
    assert corrected["supersedes"] == row["observation_id"]

    quote = client.post(
        f"/api/v2/parts/{part['part_id']}/estimate", json={"spec_values": row["spec_values"]}
    ).json()["quote"]
    assert quote["source_observation_id"] == corrected["observation_id"]
    assert quote["unit_price"] == corrected["unit_price"]


def test_policy_03_a_voided_revision_leaves_the_previous_value_in_force(synthetic):
    part = synthetic.part()
    first = synthetic.observation(part, size=10.0, price=1000.0, index=1, effective_from=date(2026, 1, 1))
    second = synthetic.observation(
        part,
        size=10.0,
        price=2000.0,
        index=2,
        effective_from=date(2026, 6, 1),
        revision_no=2,
        supersedes=first.observation_id,
    )
    first = first.model_copy(update={"superseded_by": second.observation_id})
    cancelled = second.model_copy(update={"state": ObservationState.VOID})
    chosen = latest_active_observation([first, cancelled], spec_fingerprint(first.spec_values), date(2026, 12, 15))
    assert chosen is not None and chosen.observation_id == first.observation_id


def test_policy_03_a_scheduled_price_is_not_the_parts_current_price(client):
    line, row = confirmed_line(client, "PM-001")
    part_id = line["part_id"]
    before = client.get(f"/api/v2/parts/{part_id}").json()
    scheduled = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 2, 4),
            "effective_from": "2027-03-01",
            "source": "contract",
        },
    ).json()["observation"]
    after = client.get(f"/api/v2/parts/{part_id}").json()
    # the part's current price is the one in force, not the highest 적용일
    assert after["latest_price"] == before["latest_price"]
    assert after["latest_effective_from"] == before["latest_effective_from"]
    listed = next(
        item for item in client.get("/api/v2/parts?limit=200").json()["items"] if item["part_id"] == part_id
    )
    assert listed["latest_price"] == before["latest_price"]
    # the scheduled value stays visible, marked as not yet applied
    table = client.get(f"/api/v2/parts/{part_id}/price-table").json()
    scheduled_row = next(item for item in table["rows"] if item["observation_id"] == scheduled["observation_id"])
    assert scheduled_row["in_effect"] is False


def test_policy_03_revisions_chain_to_the_newest_revision(client):
    line, row = confirmed_line(client, "PM-003")
    part_id, spec = line["part_id"], row["spec_values"]
    scheduled = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": spec,
            "unit_price": round(row["unit_price"] * 2, 4),
            "effective_from": "2027-01-01",
            "source": "contract",
        },
    ).json()["observation"]
    assert scheduled["revision_no"] == row["revision_no"] + 1
    correction = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": spec,
            "unit_price": round(row["unit_price"] * 1.1, 4),
            "effective_from": "2026-12-15",
            "source": "erp",
        },
    ).json()["observation"]
    # the chain grows one revision at a time, whichever 적용일 each revision carries
    assert correction["revision_no"] == scheduled["revision_no"] + 1
    assert correction["supersedes"] == scheduled["observation_id"]
    quote = client.post(f"/api/v2/parts/{part_id}/estimate", json={"spec_values": spec}).json()["quote"]
    assert quote["basis"] == "confirmed"
    assert quote["source_observation_id"] == correction["observation_id"]


def test_policy_03_an_old_price_stays_in_force_and_is_marked_stale(client):
    # the dataset keeps prices older than the marking threshold
    stale_rows: list[tuple[str, dict]] = []
    for item in client.get("/api/v2/parts?limit=200").json()["items"]:
        table = client.get(f"/api/v2/parts/{item['part_id']}/price-table").json()
        for row in table["rows"]:
            if row["stale"]:
                stale_rows.append((item["part_id"], row))
    assert stale_rows, "the sample dataset must contain an old price to mark"
    part_id, row = stale_rows[0]
    assert row["age_days"] >= STALE_PRICE_DAYS
    quote = client.post(f"/api/v2/parts/{part_id}/estimate", json={"spec_values": row["spec_values"]}).json()[
        "quote"
    ]
    # old, but still the price in force — there is no expiry policy
    assert quote["basis"] == "confirmed"
    assert quote["evidence"]["stale"] is True
    assert quote["evidence"]["age_days"] == row["age_days"]
    assert "오래된 가격" in quote["evidence"]["note"]
    assert price_is_stale(price_age_days(date.fromisoformat(row["effective_from"]), date(2026, 12, 15)))
    assert not price_is_stale(price_age_days(date(2026, 12, 15), date(2026, 12, 15)))


# ---------------------------------------------------------------------------
# P-04 — a fixed price needs stated provenance and never joins the learning data
# ---------------------------------------------------------------------------


def test_policy_04_a_fixed_price_needs_provenance_and_stays_out_of_learning(client, engine):
    # 1) the sample fixed line applies to its own line only, with its provenance
    detail = product_detail(client, "PM-003")
    fixed = next(line for line in detail["cost"]["lines"] if line["price_basis"] == "contract_fixed")
    assert fixed["evidence"]["kind"] == "fixed"
    assert fixed["evidence"]["provenance"] == "sample"
    assert fixed["evidence"]["observation_id"] is None
    part_id = fixed["part_id"]
    assert fixed["unit_price"] not in {obs.unit_price for obs in engine._observations_of(part_id)}
    trained = engine._fit(part_id)
    if trained is not None:
        assert fixed["unit_price"] not in {obs.unit_price for obs in trained.observations}

    # 2) a user part with a fixed price but no provenance is not applied
    created = client.post(
        "/api/v2/parts",
        json={
            "code": "ZZZ-9001",
            "name": "출처 시험 부품",
            "category": "TEST",
            "spec_definitions": [
                {"key": "size_mm", "label": "크기", "value_type": "number", "unit": "mm", "sort_order": 0},
            ],
            "default_currency": "KRW",
            "default_price_unit": "EA",
        },
    )
    assert created.status_code == 201
    user_part = created.json()
    assert user_part["origin"] == "user"
    model = client.post(
        "/api/v2/products",
        json={
            "code": "M-900",
            "name": "출처 시험 모델",
            "currency": "KRW",
            "lines": [
                {
                    "part_id": user_part["part_id"],
                    "spec_values": {"size_mm": 5.0},
                    "quantity": 2,
                    "quantity_unit": "EA",
                    "price_mode": "fixed",
                    "fixed_unit_price": 3000.0,
                    "fixed_currency": "KRW",
                }
            ],
        },
    )
    assert model.status_code == 201
    blocked = model.json()["cost"]["lines"][0]
    assert blocked["line_cost"] is None
    assert "fixed_source_required" in blocked["issues"]
    assert "출처" in blocked["reason"]
    assert model.json()["cost"]["total_material_cost"] is None

    # 3) with provenance it applies — to that line only, outside the observation store
    before_count = client.get(f"/api/v2/parts/{user_part['part_id']}").json()["observation_count"]
    stored = client.put(
        f"/api/v2/products/{model.json()['product']['product_model_id']}/bom",
        json={
            "revision": model.json()["product"]["revision"],
            "lines": [
                {
                    "part_id": user_part["part_id"],
                    "spec_values": {"size_mm": 5.0},
                    "quantity": 2,
                    "quantity_unit": "EA",
                    "price_mode": "fixed",
                    "fixed_unit_price": 3000.0,
                    "fixed_currency": "KRW",
                    "fixed_source": "contract",
                }
            ],
        },
    )
    assert stored.status_code == 200
    line = stored.json()["cost"]["lines"][0]
    assert line["price_basis"] == "contract_fixed"
    assert line["line_cost"] == 6000.0
    assert line["evidence"]["provenance"] == "contract"
    assert line["evidence"]["source"] == "contract"
    assert client.get(f"/api/v2/parts/{user_part['part_id']}").json()["observation_count"] == before_count


def test_policy_04_a_fixed_price_source_comes_from_the_line_or_the_dataset(synthetic):
    sample_part = synthetic.part(origin=RecordOrigin.SAMPLE)
    user_part = synthetic.part(part_id="P-TST-02", code="TST-0002", origin=RecordOrigin.USER)
    # a dataset line is attributed to that dataset; a user line must state its own source
    assert fixed_price_source(sample_part, _bom_line(fixed_source=None)) == "sample"
    assert fixed_price_source(user_part, _bom_line(fixed_source=None)) is None
    assert fixed_price_source(user_part, _bom_line(fixed_source="contract")) == "contract"


# ---------------------------------------------------------------------------
# P-05 — price evidence and learning never cross part ids
# ---------------------------------------------------------------------------


def test_policy_05_price_evidence_never_crosses_part_ids(client, engine):
    line, row = confirmed_line(client, "PM-001")
    part_id = line["part_id"]
    neighbour = next(
        item
        for item in client.get("/api/v2/parts?limit=200").json()["items"]
        if item["part_id"] != part_id
    )
    neighbour_table = client.get(f"/api/v2/parts/{neighbour['part_id']}/price-table").json()
    neighbour_probe = {"spec_values": neighbour_table["rows"][0]["spec_values"]}
    neighbour_quote_before = client.post(
        f"/api/v2/parts/{neighbour['part_id']}/estimate", json=neighbour_probe
    ).json()["quote"]
    costs_before = product_costs(client)
    pricers_before = {
        checked: (pricer.model.model_dump(mode="json") if pricer else None)
        for checked, pricer in engine._pricers.items()
        if checked != part_id
    }

    response = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={
            "spec_values": row["spec_values"],
            "unit_price": round(row["unit_price"] * 1.4, 4),
            "effective_from": "2026-12-15",
            "source": "contract",
        },
    )
    assert response.status_code == 201

    users = models_using(costs_before, part_id)
    assert users, "the fixture must use the probed part in at least one model"
    for product_id, cost in costs_before.items():
        after = product_detail(client, product_id)["cost"]
        if product_id in users:
            assert after["total_material_cost"] != cost["total_material_cost"], product_id
        else:
            assert after["total_material_cost"] == cost["total_material_cost"], product_id
            assert [line["unit_price"] for line in after["lines"]] == [
                line["unit_price"] for line in cost["lines"]
            ]

    # another part's quote and learned relation are untouched by this part's evidence
    neighbour_quote_after = client.post(
        f"/api/v2/parts/{neighbour['part_id']}/estimate", json=neighbour_probe
    ).json()["quote"]
    for quote in (neighbour_quote_before, neighbour_quote_after):
        quote.pop("computed_at")
    assert neighbour_quote_after == neighbour_quote_before
    for checked, snapshot in pricers_before.items():
        current = engine._pricers[checked]
        assert (current.model.model_dump(mode="json") if current else None) == snapshot, checked


def test_policy_05_a_foreign_part_observation_is_refused_not_shared(synthetic):
    part_a = synthetic.part(part_id="P-TST-A", code="TSTA-001")
    part_b = synthetic.part(part_id="P-TST-B", code="TSTB-001")
    obs_b = synthetic.observation(part_b, size=10.0, price=1000.0)
    with pytest.raises(ValueError) as error:
        train_pricer(part_a, [obs_b])
    assert "격리" in str(error.value)
    with pytest.raises(ValueError):
        make_quote(part_a, [obs_b], {"size_mm": 10.0, "grade": "A"})


def test_policy_05_two_parts_with_the_same_schema_learn_separately(synthetic):
    part_a = synthetic.part(part_id="P-TST-C", code="TSTC-001")
    part_b = synthetic.part(part_id="P-TST-D", code="TSTD-001")
    rows = [(10.0, 1000.0), (20.0, 1800.0), (30.0, 2600.0), (40.0, 3300.0), (50.0, 4100.0), (60.0, 4700.0)]
    obs_a = [synthetic.observation(part_a, size=size, price=price) for size, price in rows]
    obs_b = [
        obs.model_copy(update={"observation_id": f"{obs.observation_id}-B", "part_id": part_b.part_id})
        for obs in obs_a
    ]
    trained_a = train_pricer(part_a, obs_a, as_of=date(2026, 12, 15))
    trained_b = train_pricer(part_b, obs_b, as_of=date(2026, 12, 15))
    assert trained_a is not None and trained_b is not None
    assert trained_a.model.model_id != trained_b.model.model_id

    # new evidence for one part moves only that part's relation
    extra = synthetic.observation(part_a, size=70.0, price=9000.0, effective_from=date(2026, 11, 1))
    retrained_a = train_pricer(part_a, obs_a + [extra], as_of=date(2026, 12, 15))
    retrained_b = train_pricer(part_b, obs_b, as_of=date(2026, 12, 15))
    assert retrained_a is not None and retrained_b is not None
    assert retrained_a.model.training_fingerprint != trained_a.model.training_fingerprint
    assert retrained_b.model.training_fingerprint == trained_b.model.training_fingerprint
    assert retrained_b.model.coefficients == trained_b.model.coefficients


# ---------------------------------------------------------------------------
# P-06 — a similar specification is a sample-world reference, not a tolerance
# ---------------------------------------------------------------------------


def test_policy_06_similar_substitution_is_a_sample_reference_only(synthetic):
    assert SIMILAR_MAX_RELATIVE_DISTANCE == 0.25
    assert SIMILAR_DISTANCE_IS_SYNTHETIC_REFERENCE is True
    assert similar_distance_allowed(0.25)
    assert not similar_distance_allowed(0.2501)

    sample_part = synthetic.part(part_id="P-TST-S", code="TSTS-001")
    observations = [
        synthetic.observation(sample_part, size=10.0, price=1000.0, index=11, effective_from=date(2026, 1, 1)),
        synthetic.observation(sample_part, size=20.0, price=1800.0, index=12, effective_from=date(2026, 2, 1)),
        synthetic.observation(sample_part, size=30.0, price=2600.0, index=13, effective_from=date(2026, 3, 1)),
    ]
    assert similar_substitute_allowed(sample_part)

    # close enough in the sample world: the reference neighbour is used, and says so
    close = make_quote(sample_part, observations, {"size_mm": 12.0, "grade": "A"}, as_of=date(2026, 12, 15))
    assert close.basis is PriceBasis.ESTIMATED_SIMILAR
    assert close.unit_price == 1000.0
    assert close.evidence is not None and close.evidence.similar_distance <= 0.25
    assert "합성 시험용" in close.evidence.note

    # a real part with the same evidence may not use it: 확인 필요, with the reason
    real_part = synthetic.part(part_id="P-TST-R", code="TSTR-001", origin=RecordOrigin.USER)
    assert not similar_substitute_allowed(real_part)
    real_observations = [obs.model_copy(update={"part_id": real_part.part_id}) for obs in observations]
    blocked = make_quote(real_part, real_observations, {"size_mm": 12.0, "grade": "A"}, as_of=date(2026, 12, 15))
    assert blocked.basis is PriceBasis.NEEDS_REVIEW
    assert blocked.unit_price is None
    assert "similar_needs_approval" in [issue.value for issue in blocked.issues]
    assert "0.25" in blocked.notes[0]

    # …and far enough apart is refused even in the sample world
    far = make_quote(sample_part, observations, {"size_mm": 44.0, "grade": "A"}, as_of=date(2026, 12, 15))
    assert far.basis is PriceBasis.NEEDS_REVIEW
    assert far.unit_price is None


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _bom_line(*, fixed_source: str | None) -> BomLine:
    return BomLine(
        bom_line_id="L1",
        product_model_id="PM-T",
        part_id="P-TST-01",
        spec_values={"size_mm": 5.0, "grade": "A"},
        quantity=1,
        quantity_unit="EA",
        price_mode="fixed",
        fixed_unit_price=1000.0,
        fixed_currency="KRW",
        fixed_source=fixed_source,
    )
