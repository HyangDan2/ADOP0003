"""WO-R2-B01-0001 — SQLite 영속화 · 재시작 · 원자적 보존 · 데이터 경로 물리 분리.

These are the Gate B proofs the order asks for (PO-GATE_A-PASS-20261215-001):

1. the in-memory reference state is now real SQLite rows (parts · spec definitions ·
   price facts · product models · BOM · learned weights · update history · snapshot
   metadata);
2. a **process restart** — a new engine/store on the same file — keeps every one of
   them, including the learned weights (they are read, not retrained);
3. a write failure or exception preserves the previous state atomically
   (transaction rollback, no partial row, no orphan history entry);
4. the operational and demo databases are physically separate and cannot be crossed.

Restart is simulated in-process the way durability has to be proven: the first
engine is disposed (``store.close()``), then a **new** ``SqliteStore`` and a **new**
engine are opened on the same file. Nothing is carried over in Python objects.

Multi-process concurrency and large-volume performance stay NOT RUN (Gate A list);
this file proves file durability and atomicity, not throughput.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from r2.backend.api.app import FIXTURE, create_app
from r2.backend.storage import store as store_module
from r2.backend.storage.db import utcnow
from r2.backend.storage.paths import DataMode, StoragePathError, StoragePaths
from r2.backend.storage.store import DataModeMismatchError, SqliteStore

DATASET = json.loads(FIXTURE.read_text(encoding="utf-8"))

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _app(data_dir: Path, mode: str = "demo"):
    return create_app(data_dir=data_dir, data_mode=mode)


def _part_with_prices(client: TestClient, category: str = "PCB") -> dict:
    return client.get(f"/api/v2/parts?category={category}&limit=1").json()["items"][0]


def _first_price_row(client: TestClient, part_id: str) -> dict:
    return client.get(f"/api/v2/parts/{part_id}/price-table").json()["rows"][0]


def _products(client: TestClient) -> dict[str, float | None]:
    return {
        item["product_model_id"]: item["total_material_cost"]
        for item in client.get("/api/v2/products?limit=200").json()["items"]
    }


def _db_rows(path: str, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """Read the file with a plain sqlite3 connection (outside the store)."""
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        return list(connection.execute(sql, params))
    finally:
        connection.close()


VOLATILE_KEYS = {"computed_at", "generated_at"}


def _stable(value):
    """Drop the timestamps a response regenerates on every request.

    What has to be identical after a restart is the data (prices, lines, weights,
    history); the moment a derived projection was rendered is not.
    """
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


# ---------------------------------------------------------------------------
# 1. the state really lives in SQLite
# ---------------------------------------------------------------------------


def test_the_engine_state_is_stored_as_normalised_sqlite_rows(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store

    store_stats = store.stats()
    assert store_stats["mode"] == "demo"
    assert store_stats["journal_mode"] == "wal"
    assert store_stats["schema_version"] == 1
    assert store_stats["foreign_keys"] is True
    assert Path(store_stats["database"]).exists()

    expected_tables = {
        "parts",
        "spec_definitions",
        "price_observations",
        "products",
        "bom_lines",
        "cost_snapshots",
        "update_events",
        "undo_records",
        "pricing_models",
    }
    assert expected_tables <= set(store_stats["tables"])

    counts = store_stats["rows"]
    health = client.get("/api/v2/meta/health").json()["dataset"]
    assert counts["parts"] == health["parts"] == 100
    # every committed fact is a row; the dashboard counts only active ones, and the
    # 3 facts the sample set marks void stay stored (이력 보존)
    assert counts["price_observations"] == 1224
    assert health["price_observations"] == 1221
    assert _db_rows(store.db.path, "SELECT count(*) AS n FROM price_observations WHERE state = 'void'")[0]["n"] == 3
    assert counts["products"] == health["product_models"] == 8
    assert counts["spec_definitions"] >= 300  # 3 spec columns × 100 parts, at minimum
    assert counts["bom_lines"] == 46
    # learned weights are rows too: only the parts whose data supports a model
    assert 0 < counts["pricing_models"] < counts["parts"]

    # the rows are queryable domain data, not one opaque blob
    rows = _db_rows(store_stats["database"], "SELECT part_id, category FROM parts ORDER BY part_id LIMIT 3")
    assert [row["part_id"] for row in rows] == ["P-0001", "P-0002", "P-0003"]
    assert _db_rows(store_stats["database"], "SELECT count(*) AS n FROM spec_definitions")[0]["n"] >= 300
    store.close()


def test_a_price_write_becomes_an_observation_row_and_an_update_row(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client)
    row = _first_price_row(client, part["part_id"])

    response = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={"spec_values": row["spec_values"], "unit_price": round(row["unit_price"] * 1.05, 4), "effective_from": "2026-12-15"},
    )
    assert response.status_code == 201
    observation_id = response.json()["observation"]["observation_id"]
    update_id = response.json()["update"]["update_id"]

    stored = _db_rows(
        store.db.path,
        "SELECT observation_id, part_id, unit_price, revision_no, supersedes, present FROM price_observations WHERE observation_id = ?",
        (observation_id,),
    )
    assert len(stored) == 1
    assert stored[0]["part_id"] == part["part_id"]
    assert stored[0]["revision_no"] == row["revision_no"] + 1
    assert stored[0]["supersedes"] == row["observation_id"]
    assert stored[0]["present"] == 1
    assert _db_rows(store.db.path, "SELECT status, kind FROM update_events WHERE update_id = ?", (update_id,))[0][
        "kind"
    ] == "price_revise"
    assert store.integrity_report()["integrity"] == "ok"
    store.close()


# ---------------------------------------------------------------------------
# 2. restart keeps everything (데이터 온전성)
# ---------------------------------------------------------------------------


def test_restart_keeps_parts_specs_prices_products_and_bom(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    part = _part_with_prices(client)
    price_row = _first_price_row(client, part["part_id"])
    client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={"spec_values": price_row["spec_values"], "unit_price": round(price_row["unit_price"] * 1.07, 4), "effective_from": "2026-12-15"},
    )
    before = {
        "parts": client.get("/api/v2/parts?limit=200").json()["items"],
        "part_detail": client.get(f"/api/v2/parts/{part['part_id']}").json(),
        "price_table": client.get(f"/api/v2/parts/{part['part_id']}/price-table").json(),
        "products": client.get("/api/v2/products?limit=200").json()["items"],
        "product_detail": client.get("/api/v2/products/PM-001").json(),
        "chart": client.get("/api/v2/dashboard").json(),
    }
    app.state.store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    after = {
        "parts": client2.get("/api/v2/parts?limit=200").json()["items"],
        "part_detail": client2.get(f"/api/v2/parts/{part['part_id']}").json(),
        "price_table": client2.get(f"/api/v2/parts/{part['part_id']}/price-table").json(),
        "products": client2.get("/api/v2/products?limit=200").json()["items"],
        "product_detail": client2.get("/api/v2/products/PM-001").json(),
        "chart": client2.get("/api/v2/dashboard").json(),
    }

    assert after["parts"] == before["parts"]  # 100 parts with their spec schema
    assert _stable(after["part_detail"]) == _stable(before["part_detail"])  # latest price + diagnostics
    assert after["price_table"] == before["price_table"]  # full revision chain
    assert after["products"] == before["products"]
    assert _stable(after["product_detail"]) == _stable(before["product_detail"])  # BOM lines + costs
    assert after["chart"]["summary"] == before["chart"]["summary"]
    assert after["chart"]["observation_trend"] == before["chart"]["observation_trend"]
    assert _stable(after["chart"]["product_costs"]) == _stable(before["chart"]["product_costs"])
    restarted.state.store.close()


def test_restart_reuses_the_stored_weights_instead_of_retraining(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client, "LED")
    before = client.get(f"/api/v2/parts/{part['part_id']}").json()["diagnostics"]
    assert before is not None
    stored_before = _db_rows(
        store.db.path,
        "SELECT model_id, coefficients, trained_at, training_fingerprint, n_observations, rmse FROM pricing_models WHERE part_id = ?",
        (part["part_id"],),
    )[0]
    restart_moment = utcnow()
    store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    after = client2.get(f"/api/v2/parts/{part['part_id']}").json()["diagnostics"]
    stored_after = _db_rows(
        restarted.state.store.db.path,
        "SELECT model_id, coefficients, trained_at, training_fingerprint FROM pricing_models WHERE part_id = ?",
        (part["part_id"],),
    )[0]

    assert after == before
    # same fitted model, and its timestamp predates this process: it was read, not refit
    assert stored_after["trained_at"] == stored_before["trained_at"]
    assert utcnow() > restart_moment
    assert after["trained_at"] == stored_after["trained_at"].replace("+00:00", "Z")
    assert after["model_id"] == stored_before["model_id"]
    assert json.loads(stored_after["coefficients"]) == json.loads(stored_before["coefficients"])
    assert after["metrics"]["n_observations"] == stored_before["n_observations"]
    restarted.state.store.close()


def test_restart_after_a_future_effective_price_keeps_the_stored_model(data_dir: Path):
    """D-01 회귀: 미래 적용일 등록 뒤 재시작 2회가 같은 모델을 그대로 읽는다."""
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client, "LED")
    row = _first_price_row(client, part["part_id"])
    spec = dict(row["spec_values"])
    spec["size_mm"] = round(float(spec["size_mm"]) + 0.1, 2)
    future = (utcnow().date() + timedelta(days=25)).isoformat()
    created = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={
            "spec_values": spec,
            "unit_price": round(float(row["unit_price"]) * 1.10, 2),
            "effective_from": future,
        },
    )
    assert created.status_code == 201
    sql = (
        "SELECT trained_at, training_fingerprint, n_observations, coefficients "
        "FROM pricing_models WHERE part_id = ?"
    )
    after_register = _db_rows(store.db.path, sql, (part["part_id"],))[0]
    store.close()

    for _ in range(2):
        restarted = _app(data_dir)
        stored = _db_rows(restarted.state.store.db.path, sql, (part["part_id"],))[0]
        assert stored["trained_at"] == after_register["trained_at"]
        assert stored["training_fingerprint"] == after_register["training_fingerprint"]
        assert stored["n_observations"] == after_register["n_observations"]
        assert stored["coefficients"] == after_register["coefficients"]
        restarted.state.store.close()


def test_a_stored_model_retrains_when_the_future_effective_date_arrives(
    data_dir: Path, monkeypatch
):
    """D-01 회귀: 적용일이 도래하면 지문이 달라져 그 날 재학습한다."""
    from r2.backend.service import pricing
    from r2.backend.storage import persistent_engine

    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client, "LED")
    row = _first_price_row(client, part["part_id"])
    spec = dict(row["spec_values"])
    spec["size_mm"] = round(float(spec["size_mm"]) + 0.1, 2)
    effective = utcnow().date() + timedelta(days=25)
    created = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={
            "spec_values": spec,
            "unit_price": round(float(row["unit_price"]) * 1.10, 2),
            "effective_from": effective.isoformat(),
        },
    )
    assert created.status_code == 201
    sql = (
        "SELECT trained_at, training_fingerprint, n_observations "
        "FROM pricing_models WHERE part_id = ?"
    )
    before = _db_rows(store.db.path, sql, (part["part_id"],))[0]
    store.close()

    arrived = datetime(effective.year, effective.month, effective.day, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(pricing, "utcnow", lambda: arrived)
    monkeypatch.setattr(persistent_engine, "utcnow", lambda: arrived)

    restarted = _app(data_dir)
    after = _db_rows(restarted.state.store.db.path, sql, (part["part_id"],))[0]
    assert after["trained_at"] != before["trained_at"]
    assert after["training_fingerprint"] != before["training_fingerprint"]
    assert after["n_observations"] == before["n_observations"] + 1
    restarted.state.store.close()


def test_restart_keeps_update_history_snapshots_and_restore_material(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    client.post("/api/v2/scenarios/S-01/stage")
    refresh = client.post("/api/v2/pricing/refresh", json={}).json()
    update_id = refresh["event"]["update_id"]
    detail_before = client.get(f"/api/v2/updates/{update_id}").json()
    assert detail_before["restorable"] is True
    assert len(detail_before["before"]) == len(detail_before["after"]) == len(refresh["affected"]) >= 1
    history_before = client.get("/api/v2/updates").json()["items"]
    app.state.store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    detail_after = client2.get(f"/api/v2/updates/{update_id}").json()
    assert client2.get("/api/v2/updates").json()["items"] == history_before
    assert detail_after["event"] == detail_before["event"]
    assert detail_after["before"] == detail_before["before"]  # snapshot metadata survived
    assert detail_after["after"] == detail_before["after"]
    assert detail_after["restorable"] is True  # undo material survived
    restarted.state.store.close()


def test_bom_change_persists_and_keeps_the_previous_revision(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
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
    lines[0]["quantity"] = lines[0]["quantity"] * 2
    response = client.put(
        "/api/v2/products/PM-006/bom",
        json={"revision": detail["product"]["revision"], "lines": lines},
    )
    assert response.status_code == 200
    new_cost = response.json()["cost"]

    revisions = {
        row["product_revision"]: row["present"]
        for row in _db_rows(
            store.db.path,
            "SELECT product_revision, present FROM bom_lines WHERE product_model_id = 'PM-006' "
            "GROUP BY product_revision, present",
        )
    }
    assert revisions == {0: 0, 1: 1}  # the previous revision is retired, not deleted
    app.state.store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    after = client2.get("/api/v2/products/PM-006").json()
    assert after["product"]["revision"] == 1
    assert _stable(after["cost"]) == _stable(new_cost)
    restarted.state.store.close()


def test_restore_after_restart_returns_the_previous_totals(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    before = _products(client)
    client.post("/api/v2/scenarios/S-01/stage")
    update_id = client.post("/api/v2/pricing/refresh", json={}).json()["event"]["update_id"]
    affected = _products(client)
    assert affected != before
    app.state.store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    assert _products(client2) == affected  # the update is still applied after restart
    restored = client2.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "restart 뒤 복원"})
    assert restored.status_code == 200
    assert restored.json()["event"]["kind"] == "restore"
    assert _products(client2) == before
    assert client2.get(f"/api/v2/updates/{update_id}").json()["restorable"] is False
    restarted.state.store.close()


def test_staged_sample_batch_survives_restart_and_still_refreshes(data_dir: Path):
    app = _app(data_dir)
    client = TestClient(app)
    staged = client.post("/api/v2/scenarios/S-02/stage").json()
    assert staged["staged"] == 5
    before = _products(client)
    app.state.store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    pending = client2.get("/api/v2/scenarios").json()["pending"]
    assert pending["pending"] is True and pending["rows"] == 5
    refresh = client2.post("/api/v2/pricing/refresh", json={}).json()
    assert refresh["event"]["status"] == "succeeded"
    assert _products(client2) != before
    assert client2.get("/api/v2/scenarios").json()["pending"]["pending"] is False
    restarted.state.store.close()


# ---------------------------------------------------------------------------
# 3. atomic preservation on failure
# ---------------------------------------------------------------------------


def test_failed_write_rolls_back_every_row_of_the_transaction(data_dir: Path, monkeypatch):
    app = _app(data_dir)
    client = TestClient(app, raise_server_exceptions=False)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client)
    price_row = _first_price_row(client, part["part_id"])
    before = {
        "rows": store.db.count("price_observations"),
        "updates": store.db.count("update_events"),
        "history": client.get(f"/api/v2/parts/{part['part_id']}/price-table").json(),
        "latest": client.get(f"/api/v2/parts/{part['part_id']}").json()["latest_price"],
        "totals": _products(client),
    }

    original = store_module.records.update_event_row

    def explode(event):  # fails after prices/products/snapshots were already written
        raise RuntimeError("injected failure while writing the update history")

    monkeypatch.setattr(store_module.records, "update_event_row", explode)
    try:
        response = client.post(
            f"/api/v2/parts/{part['part_id']}/prices",
            json={"spec_values": price_row["spec_values"], "unit_price": round(price_row["unit_price"] * 1.09, 4), "effective_from": "2026-12-15"},
        )
    finally:
        monkeypatch.setattr(store_module.records, "update_event_row", original)

    assert response.status_code == 500
    assert store.db.count("price_observations") == before["rows"]  # no partial observation
    assert store.db.count("update_events") == before["updates"]  # no orphan history entry
    assert store.db.count("cost_snapshots") == 0
    assert client.get(f"/api/v2/parts/{part['part_id']}/price-table").json() == before["history"]
    assert client.get(f"/api/v2/parts/{part['part_id']}").json()["latest_price"] == before["latest"]
    assert _products(client) == before["totals"]
    assert len(app.state.engine.observations) == before["rows"]  # memory re-read from the file
    assert store.integrity_report() == {"integrity": "ok", "foreign_key_violations": []}

    # the store is still usable and applies the retry exactly once
    retry = client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={"spec_values": price_row["spec_values"], "unit_price": round(price_row["unit_price"] * 1.09, 4), "effective_from": "2026-12-15"},
    )
    assert retry.status_code == 201
    assert retry.json()["observation"]["revision_no"] == price_row["revision_no"] + 1
    assert store.db.count("price_observations") == before["rows"] + 1
    assert store.db.count("update_events") == before["updates"] + 1
    store.close()


def test_failed_restore_leaves_state_and_history_untouched(data_dir: Path, monkeypatch):
    app = _app(data_dir)
    client = TestClient(app, raise_server_exceptions=False)
    store: SqliteStore = app.state.store
    client.post("/api/v2/scenarios/S-01/stage")
    update_id = client.post("/api/v2/pricing/refresh", json={}).json()["event"]["update_id"]
    before = {
        "totals": _products(client),
        "present": store.db.count("price_observations", "present = 1"),
        "retired": store.db.count("price_observations", "present = 0"),
        "history": client.get("/api/v2/updates").json()["items"],
    }

    original = store_module.records.update_event_row

    def explode(event):
        raise RuntimeError("injected failure during restore")

    monkeypatch.setattr(store_module.records, "update_event_row", explode)
    try:
        response = client.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "fault"})
    finally:
        monkeypatch.setattr(store_module.records, "update_event_row", original)

    assert response.status_code == 500
    assert store.db.count("price_observations", "present = 1") == before["present"]
    assert store.db.count("price_observations", "present = 0") == before["retired"]
    assert _products(client) == before["totals"]
    assert client.get("/api/v2/updates").json()["items"] == before["history"]
    assert client.get(f"/api/v2/updates/{update_id}").json()["restorable"] is True

    retry = client.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "retry"})
    assert retry.status_code == 200
    assert client.get(f"/api/v2/updates/{update_id}").json()["restorable"] is False
    store.close()


def test_a_restored_price_fact_is_retired_not_deleted(data_dir: Path):
    """History is append-only: the undo takes the row out of the working set only."""
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    ids_before = {
        row["observation_id"]
        for row in _db_rows(store.db.path, "SELECT observation_id FROM price_observations")
    }
    client.post("/api/v2/scenarios/S-01/stage")
    refresh = client.post("/api/v2/pricing/refresh", json={}).json()
    update_id = refresh["event"]["update_id"]
    ids_after_update = {
        row["observation_id"]
        for row in _db_rows(store.db.path, "SELECT observation_id FROM price_observations")
    }
    created = ids_after_update - ids_before
    assert len(created) == len(refresh["affected"]) == 3
    assert store.db.count("price_observations", "present = 0") == 0
    rows_before_restore = store.db.count("price_observations")

    client.post(f"/api/v2/updates/{update_id}/restore", json={"reason": "audit"})

    assert store.db.count("price_observations") == rows_before_restore  # no row deleted
    retired = {
        row["observation_id"]: row["voided_by"]
        for row in _db_rows(
            store.db.path, "SELECT observation_id, voided_by FROM price_observations WHERE present = 0"
        )
    }
    restore_event = client.get("/api/v2/updates").json()["items"][0]
    assert restore_event["kind"] == "restore"
    assert set(retired) == created  # exactly the facts the update had added
    assert set(retired.values()) == {restore_event["update_id"]}
    assert store.db.count("price_observations", "present = 1") == rows_before_restore - len(created)
    assert store.integrity_report()["integrity"] == "ok"
    store.close()


# ---------------------------------------------------------------------------
# 4. demo vs operational: physically separate, cannot cross
# ---------------------------------------------------------------------------


def test_demo_and_operations_databases_are_different_files(data_dir: Path):
    demo = StoragePaths.resolve(data_dir, "demo")
    ops = StoragePaths.resolve(data_dir, "ops")
    assert demo.database != ops.database
    assert demo.database.parent != ops.database.parent
    assert demo.database.parent.name == "demo" and ops.database.parent.name == "ops"
    assert demo.other_database == ops.database and ops.other_database == demo.database

    demo_store = SqliteStore.open(demo)
    demo_store.import_dataset(DATASET)
    ops_store = SqliteStore.open(ops)
    assert demo_store.db.path != ops_store.db.path
    assert Path(demo_store.db.path).exists() and Path(ops_store.db.path).exists()
    assert demo_store.dataset_meta()["data_mode"] == "demo"
    assert ops_store.dataset_meta()["data_mode"] == "ops"
    assert demo_store.has_data() and not ops_store.has_data()
    demo_store.close()
    ops_store.close()


def test_operations_mode_starts_empty_and_refuses_sample_data(data_dir: Path):
    app = _app(data_dir, "ops")
    client = TestClient(app)
    store: SqliteStore = app.state.store

    health = client.get("/api/v2/meta/health").json()
    assert health["dataset"]["origin"] == "operational"
    assert health["dataset"]["parts"] == 0
    assert store.dataset_meta().get("dataset_id") is None
    dashboard = client.get("/api/v2/dashboard").json()
    assert dashboard["product_costs"] == []
    assert dashboard["summary"]["managed_parts"] == 0

    with pytest.raises(DataModeMismatchError):
        store.import_dataset(DATASET)
    assert store.db.count("parts") == 0
    assert store.db.count("price_observations") == 0
    store.close()


def test_opening_a_demo_file_in_operations_mode_is_refused(data_dir: Path):
    demo_paths = StoragePaths.resolve(data_dir, "demo")
    seed = SqliteStore.open(demo_paths)
    seed.import_dataset(DATASET)
    seed.close()

    with pytest.raises(DataModeMismatchError):
        SqliteStore.open_at(demo_paths.database, mode="ops")

    ops_paths = StoragePaths.resolve(data_dir, "ops")
    ops_store = SqliteStore.open(ops_paths)
    ops_store.close()
    with pytest.raises(DataModeMismatchError):
        SqliteStore.open_at(ops_paths.database, mode="demo")


def test_operations_database_keeps_its_own_data_across_restart(data_dir: Path):
    demo_app = _app(data_dir, "demo")
    demo_client = TestClient(demo_app)
    demo_counts = demo_client.get("/api/v2/meta/health").json()["dataset"]
    demo_app.state.store.close()

    app = _app(data_dir, "ops")
    client = TestClient(app)
    created = client.post(
        "/api/v2/parts",
        json={
            "code": "OPS-0001",
            "name": "실운영 부품",
            "category": "LED",
            "default_currency": "KRW",
            "default_price_unit": "EA",
            "spec_definitions": [
                {"key": "size_mm", "label": "크기", "value_type": "number", "unit": "mm"}
            ],
        },
    )
    assert created.status_code == 201
    part_id = created.json()["part_id"]
    registered = client.post(
        f"/api/v2/parts/{part_id}/prices",
        json={"spec_values": {"size_mm": 5.0}, "unit_price": 1234.0, "effective_from": "2026-12-15"},
    )
    assert registered.status_code == 201
    app.state.store.close()

    restarted = _app(data_dir, "ops")
    client2 = TestClient(restarted)
    assert client2.get("/api/v2/meta/health").json()["dataset"]["parts"] == 1
    detail = client2.get(f"/api/v2/parts/{part_id}").json()
    assert detail["latest_price"] == 1234.0
    assert detail["part"]["code"] == "OPS-0001"
    # and the demo database of the same data directory is untouched by it
    demo = SqliteStore.open(StoragePaths.resolve(data_dir, "demo"))
    assert demo.has_data()
    assert all(part.code != "OPS-0001" for part in demo.load_state().parts.values())
    assert len(demo.load_state().parts) == demo_counts["parts"]
    demo.close()
    restarted.state.store.close()


def test_a_collapsed_data_layout_is_refused(tmp_path):
    """Configuration cannot point both modes at one directory or file."""
    single = tmp_path / "demo"
    single.mkdir()
    (single / "shared.sqlite3").write_text("", encoding="utf-8")
    with pytest.raises(StoragePathError):
        StoragePaths._assert_separate(single / "same.sqlite3", single / "same.sqlite3")
    with pytest.raises(StoragePathError):
        StoragePaths._assert_separate(single / "a.sqlite3", single / "b.sqlite3")
    with pytest.raises(StoragePathError):
        StoragePaths.resolve(tmp_path, "production")  # unknown mode


# ---------------------------------------------------------------------------
# 5. schema and referential integrity
# ---------------------------------------------------------------------------


def test_demo_reset_restores_the_sample_state(data_dir: Path):
    """``R2_DEMO_RESET`` must be able to drop a used demo database (FK order included)."""
    app = _app(data_dir)
    client = TestClient(app)
    store: SqliteStore = app.state.store
    part = _part_with_prices(client)
    row = _first_price_row(client, part["part_id"])
    client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={"spec_values": row["spec_values"], "unit_price": round(row["unit_price"] * 1.11, 4), "effective_from": "2026-12-15"},
    )
    client.post("/api/v2/scenarios/S-01/stage")
    client.post("/api/v2/pricing/refresh", json={})
    assert store.db.count("update_events") > 0
    assert store.db.count("pricing_models") > 0

    store.reset_demo(DATASET)
    state = store.load_state()
    assert len(state.parts) == 100
    assert len(state.products) == 8
    assert sum(len(lines) for lines in state.bom.values()) == 46
    assert store.db.count("price_observations") == 1224  # the sample facts, none of the edits
    assert store.db.count("update_events") == 0
    assert store.db.count("cost_snapshots") == 0
    assert store.db.count("undo_records") == 0
    assert state.pending_rows == []
    assert store.integrity_report() == {"integrity": "ok", "foreign_key_violations": []}
    store.close()

    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    assert client2.get("/api/v2/meta/health").json()["dataset"]["parts"] == 100
    assert client2.get("/api/v2/updates").json()["items"] == []
    restarted.state.store.close()


def test_demo_reset_env_reseeds_the_demo_database_at_startup(data_dir: Path, monkeypatch):
    """``R2_DEMO_RESET`` is the product path for '샘플 초기화'."""
    app = _app(data_dir)
    client = TestClient(app)
    part = _part_with_prices(client)
    row = _first_price_row(client, part["part_id"])
    client.post(
        f"/api/v2/parts/{part['part_id']}/prices",
        json={"spec_values": row["spec_values"], "unit_price": round(row["unit_price"] * 1.2, 4), "effective_from": "2026-12-15"},
    )
    app.state.store.close()

    monkeypatch.setenv("R2_DEMO_RESET", "1")
    restarted = _app(data_dir)
    client2 = TestClient(restarted)
    assert client2.get("/api/v2/meta/health").json()["dataset"]["price_observations"] == 1221
    assert client2.get("/api/v2/updates").json()["items"] == []
    assert restarted.state.store.db.count("price_observations") == 1224
    restarted.state.store.close()


def test_schema_migrations_are_forward_only_and_idempotent(data_dir: Path):
    paths = StoragePaths.resolve(data_dir, "demo")
    first = SqliteStore.open(paths)
    migrations = first.db.applied_migrations()
    assert [migration["version"] for migration in migrations] == ["1"]
    assert first.db.schema_version() == 1
    first.close()

    second = SqliteStore.open(paths)
    assert len(second.db.applied_migrations()) == 1  # re-running applies nothing
    assert second.db.schema_version() == 1
    second.close()


def test_foreign_keys_are_enforced_by_the_file(data_dir: Path):
    store = SqliteStore.open(StoragePaths.resolve(data_dir, "demo"))
    store.import_dataset(DATASET)
    assert store.db.foreign_keys_enabled()
    with pytest.raises(sqlite3.IntegrityError):
        store.db.connection().execute(
            "INSERT INTO bom_lines(product_model_id, product_revision, bom_line_id, part_id, spec_values, "
            "quantity, quantity_unit, price_mode) VALUES ('NO-SUCH-MODEL', 0, 'L01', 'P-0001', '{}', 1, 'EA', 'auto')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.db.connection().execute(
            "INSERT INTO price_observations(observation_id, part_id, spec_fingerprint, spec_values, unit_price, "
            "currency, price_unit, effective_from, source, recorded_at, revision_no, state, origin) "
            "VALUES ('PO-X', 'NO-SUCH-PART', 'f', '{}', 1.0, 'KRW', 'EA', '2026-12-15', 'manual', "
            "'2026-12-15T00:00:00+00:00', 1, 'active', 'user')"
        )
    assert store.integrity_report() == {"integrity": "ok", "foreign_key_violations": []}
    store.close()


def test_r2_code_does_not_import_the_frozen_r1_tree():
    """R2 stays independent of ``backend/`` (the R1.x files are untouched, 0 lines)."""
    root = Path(__file__).resolve().parents[2] / "r2"
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith(("import backend", "from backend")):
                offenders.append(f"{path.relative_to(root)}: {stripped}")
    assert offenders == []
