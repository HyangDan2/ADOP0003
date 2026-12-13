"""The real engine behind the real FastAPI app (drop-in for the mock).

These tests do not touch the mock data engine: they build the product app with
``seed=False`` and replace ``app.state.data`` with ``SqliteDataEngine`` exactly as
the Lead Engineer will during integration. Every response therefore passes through
FastAPI's ``response_model`` validation against the frozen contract.
"""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.modules.data import SqliteDataEngine

API = "/api/v1"


@pytest.fixture()
def api(tmp_path):
    engine = SqliteDataEngine(tmp_path / "api.sqlite3")
    app = create_app(seed=False)
    app.state.data = engine
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client, engine
    finally:
        engine.close()


def seed_schema(client: TestClient) -> dict:
    project = client.post(f"{API}/projects", json={"name": "api project"}).json()
    project_id = project["project_id"]
    temp = client.post(
        f"{API}/projects/{project_id}/factors",
        json={
            "name": "temp",
            "display_name": "Temperature",
            "factor_type": "continuous",
            "range": {"min": 100, "max": 140, "step": 20},
            "discrete_values": [100, 120, 140],
        },
    ).json()
    grade = client.post(
        f"{API}/projects/{project_id}/factors",
        json={
            "name": "grade",
            "factor_type": "categorical",
            "levels": [{"label": "A"}, {"label": "B"}],
        },
    ).json()
    strength = client.post(
        f"{API}/projects/{project_id}/responses",
        json={"name": "strength", "unit": "MPa"},
    ).json()
    purity = client.post(
        f"{API}/projects/{project_id}/responses",
        json={"name": "purity", "constraint_type": "percentage_0_100"},
    ).json()
    return {
        "project_id": project_id,
        "temp": temp,
        "grade": grade,
        "strength": strength,
        "purity": purity,
    }


def test_project_schema_design_and_measurement_flow(api) -> None:
    client, _ = api
    ids = seed_schema(client)
    project_id = ids["project_id"]

    detail = client.get(f"{API}/projects/{project_id}/detail").json()
    assert len(detail["factors"]) == 2
    assert len(detail["responses"]) == 2
    assert detail["counts"]["combination_count"] == 0

    generated = client.post(
        f"{API}/projects/{project_id}/combinations/generate",
        json={"strategy": "full_factorial", "max_combinations": 100},
    )
    assert generated.status_code == 201
    body = generated.json()
    assert body["candidates"] == 6
    assert len(body["created"]) == 6
    combination_id = body["created"][0]["combination_id"]

    created = client.post(
        f"{API}/combinations/{combination_id}/measurements",
        json={"response_id": ids["strength"]["response_id"], "value": 12.5, "repeats": [12.0, 13.0]},
    )
    assert created.status_code == 201
    assert created.json()["value_type"] == "ACTUAL"

    conflict = client.post(
        f"{API}/combinations/{combination_id}/measurements",
        json={"response_id": ids["strength"]["response_id"], "value": 1.0},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CONFLICT"

    page = client.get(f"{API}/projects/{project_id}/combinations?limit=2").json()
    assert page["total"] == 6 and len(page["items"]) == 2
    measurements = client.get(f"{API}/projects/{project_id}/measurements").json()
    assert measurements["total"] == 1


def test_dataset_export_import_and_validation_over_http(api) -> None:
    client, _ = api
    ids = seed_schema(client)
    project_id = ids["project_id"]
    created = client.post(
        f"{API}/projects/{project_id}/combinations/generate",
        json={"max_combinations": 100},
    ).json()["created"]
    for combination in created[:2]:
        client.post(
            f"{API}/combinations/{combination['combination_id']}/measurements",
            json={"response_id": ids["strength"]["response_id"], "value": 5.0},
        )

    exported = client.post(
        f"{API}/projects/{project_id}/dataset/export",
        json={"format": "csv", "include_excluded": True},
    )
    assert exported.status_code == 200
    body = exported.json()
    assert body["row_count"] == 6
    assert len(body["sha256"]) == 64

    preview = client.post(
        f"{API}/projects/{project_id}/dataset/import",
        json={"format": "csv", "data_base64": body["content_base64"], "dry_run": True},
    )
    assert preview.status_code == 200
    assert preview.json()["dry_run"] is True

    report = client.get(f"{API}/projects/{project_id}/dataset/validate").json()
    assert report["coverage"]["actual_measurements"] == 2
    assert report["coverage"]["combination_count"] == 6

    snapshot = client.post(
        f"{API}/projects/{project_id}/snapshots", json={"label": "api snapshot"}
    )
    assert snapshot.status_code == 201
    snapshot_id = snapshot.json()["snapshot_id"]
    listing = client.get(f"{API}/projects/{project_id}/snapshots").json()
    assert listing["total"] == 1
    restored = client.post(
        f"{API}/snapshots/{snapshot_id}/restore", json={"dry_run": True}
    ).json()
    assert restored["restored_combinations"] == 6


def test_contract_errors_use_the_error_envelope(api) -> None:
    client, _ = api
    ids = seed_schema(client)
    duplicate = client.post(
        f"{API}/projects/{ids['project_id']}/factors",
        json={"name": "temp", "factor_type": "continuous", "range": {"min": 0, "max": 1}},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "CONFLICT"
    assert duplicate.json()["contract_version"] == "R1.0"

    unknown = client.get(f"{API}/projects/prj_00000000000000000009")
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "NOT_FOUND"

    missing_level = client.post(
        f"{API}/projects/{ids['project_id']}/factors",
        json={"name": "month", "factor_type": "categorical", "levels": []},
    )
    assert missing_level.status_code == 422
    assert missing_level.json()["code"] == "VALIDATION_ERROR"


def test_import_format_error_over_http(api) -> None:
    client, _ = api
    ids = seed_schema(client)
    response = client.post(
        f"{API}/projects/{ids['project_id']}/dataset/import",
        json={"format": "csv", "data_base64": base64.b64encode(b"\xff\xfe").decode()},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "IMPORT_FORMAT_ERROR"


def test_predicted_measurement_round_trip_over_http(api) -> None:
    client, _ = api
    ids = seed_schema(client)
    combination_id = client.post(
        f"{API}/projects/{ids['project_id']}/combinations/generate",
        json={"max_combinations": 100},
    ).json()["created"][0]["combination_id"]
    predicted = client.post(
        f"{API}/combinations/{combination_id}/measurements",
        json={
            "response_id": ids["strength"]["response_id"],
            "value_type": "PREDICTED",
            "value": 4.2,
            "model_version_id": "mdl_00000000000000000061",
        },
    )
    assert predicted.status_code == 201
    assert predicted.json()["model_version_id"] == "mdl_00000000000000000061"
    actual = client.get(
        f"{API}/projects/{ids['project_id']}/measurements?value_type=ACTUAL"
    ).json()
    assert actual["total"] == 0
