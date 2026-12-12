"""Black-box API contract tests against the seeded mock application."""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
MODEL_V2 = "mdl_00000000000000000002"
VISCOSITY = "rsp_00000000000000000001"
RESIN = "fct_00000000000000000001"
ADDITIVE = "fct_00000000000000000002"
TEMP = "fct_00000000000000000003"
SUBSTRATE = "fct_00000000000000000004"
ADDITIVE_TYPE = "fct_00000000000000000005"
PET = "lvl_00000000000000000001"
STD = "lvl_00000000000000000004"


def assert_error(response, code: str) -> dict:  # type: ignore[no-untyped-def]
    body = response.json()
    assert body["code"] == code, body
    assert body["message"]
    assert "timestamp" in body
    assert body["contract_version"] == "R1.0"
    return body


class TestMeta:
    def test_meta_and_header(self, client: TestClient) -> None:
        response = client.get("/api/v1/meta")
        assert response.status_code == 200
        body = response.json()
        assert body["contract_version"] == "R1.0"
        assert body["openapi_version"] == "3.1.0"
        assert body["closed_network"] is True
        assert response.headers["X-Contract-Version"] == "R1.0"
        assert response.headers["X-Request-ID"].startswith("req_")

    def test_request_id_is_echoed(self, client: TestClient) -> None:
        response = client.get("/api/v1/health", headers={"X-Request-ID": "req_test123"})
        assert response.headers["X-Request-ID"] == "req_test123"

    def test_health(self, client: TestClient) -> None:
        body = client.get("/api/v1/health").json()
        assert body["status"] == "ok"
        assert body["seeded"] is True


class TestProjects:
    def test_list_and_detail(self, client: TestClient) -> None:
        page = client.get("/api/v1/projects").json()
        assert page["total"] == 1
        assert page["items"][0]["active_model_version_id"] == MODEL_V1
        detail = client.get(f"/api/v1/projects/{PROJECT}/detail").json()
        assert len(detail["factors"]) == 5
        assert len(detail["responses"]) == 7
        assert detail["active_model_version_id"] == MODEL_V1
        assert detail["counts"]["combination_count"] == 24

    def test_create_update_delete(self, client: TestClient) -> None:
        created = client.post("/api/v1/projects", json={"name": "새 프로젝트"})
        assert created.status_code == 201
        project_id = created.json()["project_id"]
        updated = client.patch(
            f"/api/v1/projects/{project_id}", json={"description": "메모"}
        )
        assert updated.status_code == 200
        assert updated.json()["description"] == "메모"
        assert client.delete(f"/api/v1/projects/{project_id}").status_code == 204
        assert client.get(f"/api/v1/projects/{project_id}").status_code == 404

    def test_unknown_project_error_envelope(self, client: TestClient) -> None:
        response = client.get("/api/v1/projects/prj_00000000000000000009")
        assert response.status_code == 404
        body = assert_error(response, "NOT_FOUND")
        assert "prj_00000000000000000009" in body["message"]

    def test_unknown_route_uses_error_envelope(self, client: TestClient) -> None:
        response = client.get("/api/v1/not-a-route")
        assert response.status_code == 404
        assert_error(response, "NOT_FOUND")

    def test_extra_field_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/projects", json={"name": "x", "unexpected": True}
        )
        assert response.status_code == 422
        body = assert_error(response, "VALIDATION_ERROR")
        assert any(
            "unexpected" in (item["reason"] + (item["field"] or "")).lower()
            or "extra" in item["reason"].lower()
            for item in body["details"]
        )


class TestSchemaAndDesign:
    def test_duplicate_factor_name_is_conflict(self, client: TestClient) -> None:
        response = client.post(
            f"/api/v1/projects/{PROJECT}/factors",
            json={
                "name": "resin_ratio",
                "display_name": "중복",
                "factor_type": "continuous",
                "range": {"min": 0, "max": 1},
            },
        )
        assert response.status_code == 409
        assert_error(response, "CONFLICT")

    def test_percentage_response_defaults(self, client: TestClient) -> None:
        response = client.post(
            f"/api/v1/projects/{PROJECT}/responses",
            json={
                "name": "yield_pct",
                "display_name": "수율",
                "constraint_type": "percentage_0_100",
            },
        )
        assert response.status_code == 201
        assert response.json()["min_value"] == 0.0
        assert response.json()["max_value"] == 100.0

    def test_combination_page_and_search(self, client: TestClient) -> None:
        page = client.get(f"/api/v1/projects/{PROJECT}/combinations?limit=10&offset=5").json()
        assert page["total"] == 24
        assert len(page["items"]) == 10
        assert page["limit"] == 10 and page["offset"] == 5
        excluded = client.get(
            f"/api/v1/projects/{PROJECT}/combinations?exclusion_status=excluded"
        ).json()
        assert excluded["total"] == 1

    def test_bulk_exclusion(self, client: TestClient) -> None:
        combinations = client.get(
            f"/api/v1/projects/{PROJECT}/combinations?limit=2"
        ).json()["items"]
        response = client.post(
            "/api/v1/combinations/bulk-update",
            json={
                "combination_ids": [item["combination_id"] for item in combinations],
                "exclusion_status": "excluded",
                "exclusion_reason": "재시험",
            },
        )
        assert response.status_code == 200
        assert len(response.json()["updated"]) == 2

    def test_generate_is_idempotent(self, client: TestClient) -> None:
        first = client.post(
            f"/api/v1/projects/{PROJECT}/combinations/generate",
            json={"strategy": "full_factorial", "max_combinations": 500},
        )
        assert first.status_code == 201
        second = client.post(
            f"/api/v1/projects/{PROJECT}/combinations/generate",
            json={"strategy": "full_factorial", "max_combinations": 500},
        )
        assert second.status_code == 201
        body = second.json()
        assert body["created"] == []
        assert body["skipped_existing"] > 0
        assert body["truncated"] is True


class TestMeasurements:
    def test_predicted_requires_model(self, client: TestClient) -> None:
        combination = client.get(
            f"/api/v1/projects/{PROJECT}/combinations?limit=1"
        ).json()["items"][0]["combination_id"]
        response = client.post(
            f"/api/v1/combinations/{combination}/measurements",
            json={"response_id": VISCOSITY, "value_type": "PREDICTED", "value": 100.0},
        )
        assert response.status_code == 422
        assert_error(response, "VALIDATION_ERROR")

    def test_missing_cannot_carry_value(self, client: TestClient) -> None:
        combination = client.get(
            f"/api/v1/projects/{PROJECT}/combinations?limit=1"
        ).json()["items"][0]["combination_id"]
        response = client.post(
            f"/api/v1/combinations/{combination}/measurements",
            json={"response_id": VISCOSITY, "value_type": "MISSING", "value": 1.0},
        )
        assert response.status_code == 422
        assert_error(response, "VALIDATION_ERROR")

    def test_duplicate_actual_is_conflict(self, client: TestClient) -> None:
        measurements = client.get(
            f"/api/v1/projects/{PROJECT}/measurements?response_id={VISCOSITY}&value_type=ACTUAL&limit=1"
        ).json()["items"]
        existing = measurements[0]
        response = client.post(
            f"/api/v1/combinations/{existing['combination_id']}/measurements",
            json={"response_id": VISCOSITY, "value": existing["value"]},
        )
        assert response.status_code == 409
        assert_error(response, "CONFLICT")

    def test_predicted_filter(self, client: TestClient) -> None:
        page = client.get(
            f"/api/v1/projects/{PROJECT}/measurements?value_type=PREDICTED"
        ).json()
        assert page["total"] == 4
        assert all(item["value_type"] == "PREDICTED" for item in page["items"])


class TestDataset:
    def test_validation_report(self, client: TestClient) -> None:
        body = client.get(f"/api/v1/projects/{PROJECT}/dataset/validate").json()
        assert body["is_valid"] is True
        assert body["error_count"] == 0
        assert body["coverage"]["predicted_measurements"] == 4

    def test_export_import_round_trip(self, client: TestClient) -> None:
        exported = client.post(
            f"/api/v1/projects/{PROJECT}/dataset/export",
            json={"format": "csv", "include_predicted": False},
        )
        assert exported.status_code == 200
        body = exported.json()
        assert body["row_count"] == 23
        assert len(body["sha256"]) == 64
        raw = base64.b64decode(body["content_base64"])
        assert b"combination_id" in raw
        imported = client.post(
            f"/api/v1/projects/{PROJECT}/dataset/import",
            json={"format": "csv", "data_base64": body["content_base64"], "dry_run": True},
        )
        assert imported.status_code == 200
        assert imported.json()["dry_run"] is True

    def test_snapshot_restore_dry_run(self, client: TestClient) -> None:
        body = client.post(
            "/api/v1/snapshots/snp_00000000000000000001/restore", json={"dry_run": True}
        ).json()
        assert body["restored_combinations"] == 24
        assert body["dry_run"] is True

    def test_snapshot_is_listed(self, client: TestClient) -> None:
        page = client.get(f"/api/v1/projects/{PROJECT}/snapshots").json()
        assert page["total"] >= 1


class TestModels:
    def test_list_and_get(self, client: TestClient) -> None:
        page = client.get(f"/api/v1/projects/{PROJECT}/models").json()
        assert {item["version_label"] for item in page["items"]} >= {"v1", "v2"}
        model = client.get(f"/api/v1/models/{MODEL_V1}").json()
        assert model["status"] == "ACTIVE"
        assert model["evaluation_metrics"]["rmse_macro"] is not None

    def test_predict_combination(self, client: TestClient) -> None:
        combination = client.get(
            f"/api/v1/projects/{PROJECT}/combinations?limit=1"
        ).json()["items"][0]["combination_id"]
        response = client.post(
            f"/api/v1/models/{MODEL_V1}/predict", json={"combination_id": combination}
        )
        assert response.status_code == 201
        record = response.json()
        assert len(record["predicted_values"]) == 7
        assert record["model_version_id"] == MODEL_V1

    def test_predict_out_of_domain_warning(self, client: TestClient) -> None:
        response = client.post(
            f"/api/v1/models/{MODEL_V1}/predict",
            json={
                "factor_values": {
                    RESIN: 90.0,
                    ADDITIVE: 1.75,
                    TEMP: 120.0,
                    SUBSTRATE: PET,
                    ADDITIVE_TYPE: STD,
                }
            },
        )
        assert response.status_code == 201
        warning = response.json()["out_of_domain_warning"]
        assert warning["is_out_of_domain"] is True
        assert RESIN in warning["factor_ids"]

    def test_unknown_level_is_out_of_domain(self, client: TestClient) -> None:
        response = client.post(
            f"/api/v1/models/{MODEL_V1}/predict",
            json={
                "factor_values": {
                    RESIN: 45.0,
                    ADDITIVE: 1.75,
                    TEMP: 120.0,
                    SUBSTRATE: "lvl_00000000000000000099",
                    ADDITIVE_TYPE: STD,
                }
            },
        )
        assert response.status_code == 422
        assert_error(response, "OUT_OF_DOMAIN")

    def test_prediction_validation(self, client: TestClient) -> None:
        body = client.post("/api/v1/predictions/prd_00000000000000000002/validate").json()
        assert body["is_out_of_domain"] is True
        assert body["within_specification"] is False

    def test_evaluate_and_importance(self, client: TestClient) -> None:
        report = client.post(f"/api/v1/models/{MODEL_V1}/evaluate", json={}).json()
        assert report["metrics"]["response_metrics"]
        importance = client.get(
            f"/api/v1/models/{MODEL_V1}/feature-importance"
        ).json()
        assert len(importance["entries"]) == 5
        assert importance["entries"][0]["rank"] == 1

    def test_compare(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/models/compare",
            json={"model_ids": [MODEL_V1, MODEL_V2], "metric": "rmse"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["winner_model_id"] in {MODEL_V1, MODEL_V2}
        assert len(body["rows"]) == 2

    def test_serialize_deserialize(self, client: TestClient) -> None:
        artifact = client.post(f"/api/v1/models/{MODEL_V1}/serialize").json()
        assert len(artifact["checksum"]) == 64
        restored = client.post(
            "/api/v1/models/deserialize",
            json={"artifact": artifact, "project_id": PROJECT},
        )
        assert restored.status_code == 201
        assert restored.json()["status"] == "CANDIDATE"


class TestAdaptive:
    def test_promote_requires_validation(self, client: TestClient) -> None:
        response = client.post(
            f"/api/v1/models/{MODEL_V2}/promote", json={"reason": "try"}
        )
        assert response.status_code == 409
        assert_error(response, "INVALID_STATE_TRANSITION")

    def test_validate_promote_rollback(self, client: TestClient) -> None:
        assert client.post(f"/api/v1/models/{MODEL_V2}/validate").json()["status"] == "VALIDATED"
        promoted = client.post(
            f"/api/v1/models/{MODEL_V2}/promote",
            json={"reason": "better", "expected_active_model_version_id": MODEL_V1},
        )
        assert promoted.status_code == 200
        assert promoted.json()["status"] == "ACTIVE"
        rollback = client.post(
            f"/api/v1/projects/{PROJECT}/models/rollback",
            json={"target_model_version_id": MODEL_V1, "reason": "regression"},
        )
        assert rollback.status_code == 200
        assert rollback.json()["active_model_version_id"] == MODEL_V1

    def test_update_job_flow(self, client: TestClient) -> None:
        job = client.post(
            f"/api/v1/projects/{PROJECT}/update-jobs",
            json={"trigger_type": "manual", "strategy": "full_retrain", "auto_promote": False},
        )
        assert job.status_code == 201
        job_id = job.json()["job_id"]
        trained = client.post(f"/api/v1/update-jobs/{job_id}/train")
        assert trained.status_code == 200
        body = trained.json()
        assert body["status"] == "SUCCEEDED"
        assert body["progress"] == 100.0
        assert body["candidate_model_id"]
        history = client.get(f"/api/v1/projects/{PROJECT}/update-jobs").json()
        assert history["total"] >= 4

    def test_retraining_a_finished_job_is_rejected(self, client: TestClient) -> None:
        response = client.post("/api/v1/update-jobs/job_00000000000000000001/train")
        assert response.status_code == 409
        assert_error(response, "INVALID_STATE_TRANSITION")

    def test_weight_delta_and_impact(self, client: TestClient) -> None:
        delta = client.get(
            f"/api/v1/models/{MODEL_V2}/weight-delta?base_model_version_id={MODEL_V1}"
        )
        assert delta.status_code == 200
        assert delta.json()["max_abs_delta"] >= 0
        impact = client.get(
            f"/api/v1/models/{MODEL_V1}/combination-impact?response_id={VISCOSITY}"
        )
        assert impact.status_code == 200
        assert impact.json()["entries"]
