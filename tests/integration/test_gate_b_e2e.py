"""Gate B end-to-end integration evidence (ADOP0003 / AMRE R1.0).

Everything here runs through the *product* application factory — ``create_app()`` —
backed by the real engines:

* WO-0001 ``SqliteDataEngine`` (SQLite file),
* WO-0002 ``RegressionEngine`` (durable model registry + artifact files),
* WO-0003 ``AdaptiveLearningEngine`` (adaptive state document).

No mock engine, no fixture document. The flows follow the Gate A pass order
(``ADOP0003-PO-GATE-A-PASS-PHASE1-GO-001`` §2) and the Gate B brief:

1. project / factor / combination creation and real measurements,
2. OLS 1차 vs 2차 comparison under REV.01 (same grouped split, 0 formulation
   overlap, same metric, train-only preprocessing, both errors, recorded reason) —
   both "adopted" and "retained" outcomes,
3. batch prediction (PREDICTED rows kept apart from ACTUAL),
4. the 11-step Adaptive Update workflow, promotion and rollback,
5. CSV/XLSX export → import round-trip.

Engine-internal evidence that the frozen wire contract has no field for (split ids,
diagnostics, gate report, 11-step trace) is read from ``app.state`` — the HTTP
response is always the contract shape.
"""

from __future__ import annotations

import base64
import math
import random

import pytest
from fastapi.testclient import TestClient

API = "/api/v1"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def create_project(client: TestClient, name: str) -> str:
    response = client.post(f"{API}/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["project_id"]


def add_continuous_factor(
    client: TestClient, project_id: str, values: list[float], name: str = "x"
) -> str:
    response = client.post(
        f"{API}/projects/{project_id}/factors",
        json={
            "name": name,
            "display_name": name.upper(),
            "factor_type": "continuous",
            "range": {"min": min(values), "max": max(values), "step": 1.0},
            "discrete_values": values,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["factor_id"]


def add_categorical_factor(
    client: TestClient, project_id: str, labels: list[str], name: str = "grade"
) -> str:
    response = client.post(
        f"{API}/projects/{project_id}/factors",
        json={
            "name": name,
            "display_name": name.upper(),
            "factor_type": "categorical",
            "levels": [{"label": label} for label in labels],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["factor_id"]


def add_response(
    client: TestClient,
    project_id: str,
    name: str,
    *,
    constraint_type: str = "continuous",
    min_value: float | None = None,
    max_value: float | None = None,
) -> str:
    payload: dict[str, object] = {
        "name": name,
        "display_name": name.upper(),
        "constraint_type": constraint_type,
    }
    if min_value is not None:
        payload["min_value"] = min_value
    if max_value is not None:
        payload["max_value"] = max_value
    response = client.post(f"{API}/projects/{project_id}/responses", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["response_id"]


def generate_full_factorial(client: TestClient, project_id: str, limit: int = 500) -> list[dict]:
    response = client.post(
        f"{API}/projects/{project_id}/combinations/generate",
        json={"strategy": "full_factorial", "max_combinations": limit},
    )
    assert response.status_code == 201, response.text
    return response.json()["created"]


def bulk_measure(client: TestClient, project_id: str, rows: list[dict]) -> None:
    response = client.post(
        f"{API}/projects/{project_id}/measurements/bulk", json={"rows": rows}
    )
    assert response.status_code == 201, response.text
    assert not response.json()["errors"], response.json()["errors"]


def single_response_project(
    client: TestClient,
    *,
    name: str,
    truth,
    levels: int = 12,
    seed: int = 7,
) -> dict[str, object]:
    """One continuous factor ``x`` (0..levels-1) and one response ``y = truth(x)``."""

    project_id = create_project(client, name)
    values = [float(index) for index in range(levels)]
    factor_id = add_continuous_factor(client, project_id, values)
    response_id = add_response(client, project_id, "y")
    combinations = generate_full_factorial(client, project_id)
    rng = random.Random(seed)
    rows = [
        {
            "combination_id": combination["combination_id"],
            "response_id": response_id,
            "value": truth(float(combination["factor_values"][factor_id]), rng),
        }
        for combination in combinations
    ]
    bulk_measure(client, project_id, rows)
    return {
        "project_id": project_id,
        "factor_id": factor_id,
        "response_id": response_id,
        "combination_ids": [combination["combination_id"] for combination in combinations],
    }


def fit(client: TestClient, project_id: str, response_id: str, *, degree: int) -> dict:
    response = client.post(
        f"{API}/projects/{project_id}/models/fit",
        json={
            "algorithm": "ols",
            "response_ids": [response_id],
            "preprocessing": {"polynomial_degree": degree},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 1. product app on the real engines
# ---------------------------------------------------------------------------
class TestProductAppWiring:
    def test_seeded_app_serves_real_sqlite(self, api, workspace):
        client, app = api
        health = client.get(f"{API}/health").json()
        assert health["seeded"] is True

        # The database file really exists and is a SQLite database.
        database = workspace / "amre.sqlite3"
        assert database.is_file() and database.stat().st_size > 0
        assert database.read_bytes()[:15] == b"SQLite format 3"

        projects = client.get(f"{API}/projects").json()
        assert projects["total"] == 1
        project = projects["items"][0]
        detail = client.get(f"{API}/projects/{project['project_id']}/detail").json()
        assert len(detail["factors"]) == 5
        assert len(detail["responses"]) == 6
        assert detail["counts"]["combination_count"] == 108
        # Real measurements with real provenance split (ACTUAL / PREDICTED / MISSING).
        assert detail["counts"]["measurement_actual"] > 600
        assert detail["counts"]["measurement_predicted"] > 0
        assert detail["counts"]["measurement_missing"] > 0

        measurements = client.get(
            f"{API}/projects/{project['project_id']}/measurements?value_type=PREDICTED"
        ).json()
        assert measurements["total"] == detail["counts"]["measurement_predicted"]

        validation = client.get(
            f"{API}/projects/{project['project_id']}/dataset/validate"
        ).json()
        assert validation["is_valid"] is True and validation["error_count"] == 0

    def test_seed_false_is_a_clean_database(self, empty_api):
        client, _ = empty_api
        assert client.get(f"{API}/projects").json()["total"] == 0
        assert client.get(f"{API}/health").json()["seeded"] is False

    def test_seed_is_idempotent_across_restart(self, workspace):
        from tests.integration.conftest import build_client

        first, first_app = build_client(seed=True)
        project_id = first.get(f"{API}/projects").json()["items"][0]["project_id"]
        first_app.state.engines.close()

        second, second_app = build_client(seed=True)
        try:
            projects = second.get(f"{API}/projects").json()
            assert projects["total"] == 1
            assert projects["items"][0]["project_id"] == project_id
            detail = second.get(f"{API}/projects/{project_id}/detail").json()
            assert detail["counts"]["combination_count"] == 108
        finally:
            second_app.state.engines.close()


# ---------------------------------------------------------------------------
# 2. design -> measurements -> 1차/2차 comparison
# ---------------------------------------------------------------------------
class TestDegreeComparison:
    def test_degree_two_adopted_when_it_lowers_grouped_validation_error(self, api):
        client, app = api
        made = single_response_project(
            client,
            name="quadratic truth",
            truth=lambda x, rng: round(2.0 + 0.5 * x + 0.3 * x * x + rng.uniform(-0.05, 0.05), 6),
        )
        model = fit(client, made["project_id"], made["response_id"], degree=2)

        comparison = model["degree_comparison"]
        assert comparison["metric"] == "rmse"
        assert comparison["split_method"] == "group_by_formulation"
        assert comparison["formulation_key"] == "combination_id"
        assert comparison["compared_degrees"] == [1, 2]
        assert comparison["decision"] == "adopted"
        assert comparison["selected_degree"] == 2
        assert model["preprocessing_config"]["polynomial_degree"] == 2
        first_error = comparison["validation_error"]["1"]
        second_error = comparison["validation_error"]["2"]
        assert math.isfinite(first_error) and math.isfinite(second_error)
        assert second_error < first_error
        assert "2차" in comparison["reason"] and "RMSE" in comparison["reason"]

        diagnostics = app.state.regression.get_training_diagnostics(
            model["model_version_id"]
        )
        split = diagnostics["split"]
        assert split["method"] == "group_by_formulation"
        assert split["overlap"] == 0
        assert not set(split["train_formulation_ids"]) & set(
            split["validation_formulation_ids"]
        )
        assert sorted(split["train_formulation_ids"] + split["validation_formulation_ids"]) == sorted(
            made["combination_ids"]
        )
        evaluations = diagnostics["degree"]["comparison"]["evaluations"]
        assert set(evaluations) == {"1", "2"}
        # Same split for both degrees: identical train/validation rows, only the design
        # (feature count) changes.
        assert evaluations["1"]["train_rows"] == evaluations["2"]["train_rows"]
        assert evaluations["1"]["validation_rows"] == evaluations["2"]["validation_rows"]
        assert evaluations["2"]["feature_count"] > evaluations["1"]["feature_count"]
        assert diagnostics["reproducibility"]["evaluation_preprocessing"] == "train split only"
        assert diagnostics["degree"]["comparison"]["overlap"] == 0

    def test_degree_two_retained_when_the_second_degree_cannot_be_estimated(self, api):
        """REV.01: 2차는 "검증 오차를 줄일 때만" 채택한다 — 못 줄이면 1차 유지 + 사유.

        Every continuous factor here has two levels, so x² is the same column as x: the
        2차 design is collinear and OLS refuses it (R1.0 does not paper over an
        unidentifiable design). The comparison therefore keeps degree 1 and records the
        exact reason instead of adopting a model it cannot validate.
        """

        client, app = api
        project_id = create_project(client, "retained degree")
        factor_ids = [
            add_continuous_factor(client, project_id, [0.0, 1.0], name=name)
            for name in ("a", "b", "c")
        ]
        response_id = add_response(client, project_id, "y")
        combinations = generate_full_factorial(client, project_id)
        rows = [
            {
                "combination_id": combination["combination_id"],
                "response_id": response_id,
                "value": round(
                    1.0
                    + 2.0
                    * sum(float(combination["factor_values"][fid]) for fid in factor_ids),
                    6,
                ),
            }
            for combination in combinations
        ]
        bulk_measure(client, project_id, rows)

        model = fit(client, project_id, response_id, degree=2)
        comparison = model["degree_comparison"]
        assert comparison["decision"] == "retained"
        assert comparison["selected_degree"] == 1
        assert model["preprocessing_config"]["polynomial_degree"] == 1
        assert comparison["validation_error"]["2"] is None
        assert comparison["validation_error"]["1"] is not None
        assert "1차항을 유지" in comparison["reason"]
        assert "identifiable" in comparison["reason"]
        diagnostics = app.state.regression.get_training_diagnostics(
            model["model_version_id"]
        )
        assert diagnostics["split"]["overlap"] == 0
        assert diagnostics["degree"]["effective"] == 1

    def test_degree_two_is_adopted_only_on_a_strict_improvement(self, api):
        """No domain threshold is invented: the rule is a strict validation comparison."""

        client, _ = api
        made = single_response_project(
            client, name="linear invariant", truth=lambda x, rng: round(1.0 + 2.0 * x, 6)
        )
        model = fit(client, made["project_id"], made["response_id"], degree=2)
        comparison = model["degree_comparison"]
        first_error = comparison["validation_error"]["1"]
        second_error = comparison["validation_error"]["2"]
        assert first_error is not None and second_error is not None
        if comparison["decision"] == "adopted":
            assert comparison["selected_degree"] == 2
            assert second_error < first_error
        else:
            assert comparison["selected_degree"] == 1
            assert second_error >= first_error
        assert comparison["reason"]

    def test_degree_one_request_records_the_user_choice(self, api):
        client, _ = api
        made = single_response_project(
            client, name="default degree", truth=lambda x, rng: round(3.0 - x, 6)
        )
        model = fit(client, made["project_id"], made["response_id"], degree=1)
        comparison = model["degree_comparison"]
        assert comparison["selected_degree"] == 1
        assert comparison["decision"] == "retained"
        assert comparison["validation_error"] == {}
        assert "1차" in comparison["reason"]

    def test_unsupported_degree_is_rejected_without_contract_change(self, api):
        client, _ = api
        made = single_response_project(
            client, name="degree scope", truth=lambda x, rng: float(x)
        )
        response = client.post(
            f"{API}/projects/{made['project_id']}/models/fit",
            json={
                "algorithm": "ols",
                "response_ids": [made["response_id"]],
                "preprocessing": {"polynomial_degree": 3},
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------------
# 3. batch prediction
# ---------------------------------------------------------------------------
class TestBatchPrediction:
    def test_batch_prediction_is_kept_apart_from_actual(self, api):
        client, app = api
        made = single_response_project(
            client, name="predict", truth=lambda x, rng: round(5.0 + 1.5 * x, 6)
        )
        model = fit(client, made["project_id"], made["response_id"], degree=1)
        actual_before = client.get(
            f"{API}/projects/{made['project_id']}/measurements?value_type=ACTUAL"
        ).json()["total"]

        items = [{"combination_id": cid} for cid in made["combination_ids"][:5]]
        response = client.post(
            f"{API}/models/{model['model_version_id']}/predict/batch",
            json={"items": items, "batch_id": "gate-b"},
        )
        assert response.status_code == 201, response.text
        batch = response.json()
        assert batch["batch_id"] == "gate-b"
        assert len(batch["records"]) == 5
        assert batch["out_of_domain_count"] == 0
        assert batch["constraint_violation_count"] == 0
        for record in batch["records"]:
            assert record["model_version_id"] == model["model_version_id"]
            assert set(record["predicted_values"]) == {made["response_id"]}
        # A batch prediction is an event, not a measurement: ACTUAL data is untouched.
        assert (
            client.get(f"{API}/projects/{made['project_id']}/measurements?value_type=ACTUAL").json()[
                "total"
            ]
            == actual_before
        )

        # The Workbench writes predictions back explicitly, as PREDICTED rows.
        rows = [
            {
                "combination_id": record["combination_id"],
                "response_id": made["response_id"],
                "value_type": "PREDICTED",
                "value": record["predicted_values"][made["response_id"]],
                "model_version_id": model["model_version_id"],
            }
            for record in batch["records"]
        ]
        written = client.post(
            f"{API}/projects/{made['project_id']}/measurements/bulk", json={"rows": rows}
        )
        assert written.status_code == 201, written.text
        assert len(written.json()["created"]) == 5
        predicted = client.get(
            f"{API}/projects/{made['project_id']}/measurements?value_type=PREDICTED"
        ).json()
        assert predicted["total"] == 5
        assert (
            client.get(f"{API}/projects/{made['project_id']}/measurements?value_type=ACTUAL").json()[
                "total"
            ]
            == actual_before
        )

        # Training only ever sees ACTUAL rows: the five PREDICTED rows are ignored.
        frame = app.state.data.build_training_frame(made["project_id"])
        assert frame.predicted_measurements_ignored == 5
        assert len(frame.rows) == len(made["combination_ids"])
        assert all(row.combination_id in made["combination_ids"] for row in frame.rows)

        # Single prediction + validation endpoints work on the same model.
        single = client.post(
            f"{API}/models/{model['model_version_id']}/predict",
            json={"combination_id": made["combination_ids"][0]},
        )
        assert single.status_code == 201
        record = single.json()
        assert len(record["predicted_values"]) == 1
        fetched = client.get(f"{API}/predictions/{record['prediction_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["model_version_id"] == model["model_version_id"]
        validated = client.post(f"{API}/predictions/{record['prediction_id']}/validate")
        assert validated.status_code == 200
        assert validated.json()["is_out_of_domain"] is False


# ---------------------------------------------------------------------------
# 4. adaptive update: 11 steps, promotion, rollback
# ---------------------------------------------------------------------------
def _adaptive_project(client: TestClient) -> dict[str, object]:
    """3 factors / 2 responses (no sum-100 group) with 36 formulations measured."""

    project_id = create_project(client, "adaptive update")
    factor_a = add_continuous_factor(client, project_id, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0], name="a")
    factor_b = add_continuous_factor(client, project_id, [0.0, 0.5, 1.0], name="b")
    factor_g = add_categorical_factor(client, project_id, ["STD", "HIGH"], name="grade")
    response_y1 = add_response(client, project_id, "y1")
    response_y2 = add_response(
        client, project_id, "y2", constraint_type="bounded", min_value=0.0, max_value=500.0
    )
    combinations = generate_full_factorial(client, project_id, limit=200)
    detail = client.get(f"{API}/projects/{project_id}/detail").json()
    labels = {level["level_id"]: level["label"] for level in detail["factors"][2]["levels"]}
    rows = []
    for combination in combinations:
        values = combination["factor_values"]
        a = float(values[factor_a])
        b = float(values[factor_b])
        grade = labels[values[factor_g]]
        rows.append(
            {
                "combination_id": combination["combination_id"],
                "response_id": response_y1,
                "value": round(10.0 + 2.0 * a + 5.0 * b + (1.0 if grade == "HIGH" else 0.0), 3),
            }
        )
        rows.append(
            {
                "combination_id": combination["combination_id"],
                "response_id": response_y2,
                "value": round(100.0 + 10.0 * a + 20.0 * b, 3),
            }
        )
    bulk_measure(client, project_id, rows)
    return {
        "project_id": project_id,
        "combination_count": len(combinations),
        "response_y1": response_y1,
    }


def _run_job(client: TestClient, project_id: str, *, auto_promote: bool, notes: str) -> tuple[str, dict]:
    request = client.post(
        f"{API}/projects/{project_id}/update-jobs",
        json={
            "trigger_type": "manual",
            "strategy": "full_retrain",
            "auto_promote": auto_promote,
            "notes": notes,
        },
    )
    assert request.status_code == 201, request.text
    job = request.json()
    assert job["status"] == "QUEUED"
    trained = client.post(f"{API}/update-jobs/{job['job_id']}/train")
    assert trained.status_code == 200, trained.text
    return job["job_id"], trained.json()


class TestAdaptiveUpdate:
    def test_eleven_step_workflow_promotion_and_rollback(self, api):
        client, app = api
        made = _adaptive_project(client)
        project_id = made["project_id"]

        # -- first update: bootstrap the operating model ---------------------
        job_id, first = _run_job(client, project_id, auto_promote=True, notes="bootstrap")
        assert first["status"] == "SUCCEEDED"
        assert first["progress"] == 100.0
        assert first["error"] is None
        base_model = first["candidate_model_id"]
        assert base_model

        stages = [stage["stage"] for stage in app.state.adaptive.get_job_trace(job_id)["stages"]]
        assert stages == [
            "register_actual_measurement",
            "dataset_snapshot",
            "active_model_lookup",
            "train_candidate",
            "compare_models",
            "quality_and_constraint_verification",
            "full_combination_reprediction",
            "impact_analysis",
            "promotion_decision",
            "atomic_activation",
            "change_history",
        ]
        statuses = {stage["stage"]: stage["status"] for stage in app.state.adaptive.get_job_trace(job_id)["stages"]}
        assert statuses["atomic_activation"] == "SUCCEEDED"
        assert all(status in {"SUCCEEDED", "SKIPPED"} for status in statuses.values())

        gate = app.state.adaptive.get_gate_report(base_model)
        assert [check["name"] for check in gate["checks"]] == [
            "training_success",
            "validation_performance",
            "numerical_stability",
            "response_constraints",
            "excessive_prediction_shift",
            "data_sufficiency",
            "full_reprediction",
        ]
        assert all(check["passed"] for check in gate["checks"])

        # Lifecycle overlay: the API reports the WO-0003 status, not WO-0002's CANDIDATE.
        assert client.get(f"{API}/models/{base_model}").json()["status"] == "ACTIVE"
        detail = client.get(f"{API}/projects/{project_id}/detail").json()
        assert detail["active_model_version_id"] == base_model

        # -- new data arrives: 8 real ACTUAL values move by +8% ---------------
        actuals = client.get(
            f"{API}/projects/{project_id}/measurements?value_type=ACTUAL&limit=8"
        ).json()["items"]
        for measurement in actuals:
            payload: dict[str, object] = {}
            if measurement["repeats"]:
                repeats = [round(value * 1.08, 6) for value in measurement["repeats"]]
                payload = {"repeats": repeats, "value": round(sum(repeats) / len(repeats), 6)}
            elif measurement["value"] is not None:
                payload = {"value": round(float(measurement["value"]) * 1.08, 6)}
            else:  # pragma: no cover - ACTUAL rows always carry a value
                continue
            patched = client.patch(
                f"{API}/measurements/{measurement['measurement_id']}", json=payload
            )
            assert patched.status_code == 200, patched.text

        job2_id, second = _run_job(client, project_id, auto_promote=False, notes="new data")
        assert second["status"] == "SUCCEEDED"
        candidate = second["candidate_model_id"]
        assert candidate and candidate != base_model

        trace2 = app.state.adaptive.get_job_trace(job2_id)["stages"]
        assert len(trace2) == 11
        assert {stage["stage"]: stage["status"] for stage in trace2}["atomic_activation"] == "SKIPPED"
        gate2 = app.state.adaptive.get_gate_report(candidate)
        assert all(check["passed"] for check in gate2["checks"]), gate2
        # The workflow validates the candidate (gate passed) but leaves activation to
        # the operator because auto_promote was false: no silent model swap.
        assert client.get(f"{API}/models/{candidate}").json()["status"] == "VALIDATED"
        assert (
            client.get(f"{API}/projects/{project_id}/detail").json()["active_model_version_id"]
            == base_model
        )

        validated = client.post(f"{API}/models/{candidate}/validate")
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "VALIDATED"
        promoted = client.post(
            f"{API}/models/{candidate}/promote",
            json={"reason": "lower validation error", "expected_active_model_version_id": base_model},
        )
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["status"] == "ACTIVE"
        assert promoted.json()["promotion_decision"]["compared_to_model_id"] == base_model
        assert client.get(f"{API}/projects/{project_id}/detail").json()["active_model_version_id"] == candidate
        active_rows = client.get(f"{API}/projects/{project_id}/models?status=ACTIVE").json()
        assert [item["model_version_id"] for item in active_rows["items"]] == [candidate]

        # Weight delta and impact analysis read the real coefficients/predictions.
        delta = client.get(
            f"{API}/models/{candidate}/weight-delta?base_model_version_id={base_model}"
        )
        assert delta.status_code == 200, delta.text
        assert delta.json()["max_abs_delta"] >= 0.0
        impact = client.get(
            f"{API}/models/{candidate}/combination-impact?response_id={made['response_y1']}"
        )
        assert impact.status_code == 200, impact.text
        assert impact.json()["entries"]
        internal_impact = app.state.adaptive.get_update_impact(candidate)
        assert internal_impact["compared_combination_count"] >= 1
        assert internal_impact["affected_count"] >= 1
        assert internal_impact["rows"]

        # -- rollback restores the previous operating model -------------------
        rollback = client.post(
            f"{API}/projects/{project_id}/models/rollback",
            json={"target_model_version_id": base_model, "reason": "e2e rollback"},
        )
        assert rollback.status_code == 200, rollback.text
        body = rollback.json()
        assert body["previous_active_model_version_id"] == candidate
        assert body["active_model_version_id"] == base_model
        assert candidate in body["archived_model_ids"]
        assert client.get(f"{API}/projects/{project_id}/detail").json()["active_model_version_id"] == base_model
        assert client.get(f"{API}/models/{candidate}").json()["status"] == "ARCHIVED"
        snapshot = app.state.adaptive.get_active_prediction_snapshot(project_id)
        assert snapshot is not None
        assert len(snapshot["combinations"]) == made["combination_count"]

        # Real measurements are never lost by promotion/rollback.
        assert (
            client.get(f"{API}/projects/{project_id}/measurements?value_type=ACTUAL").json()["total"]
            == made["combination_count"] * 2
        )
        history = client.get(f"{API}/projects/{project_id}/update-jobs").json()
        assert history["total"] == 2
        assert {job["status"] for job in history["items"]} == {"SUCCEEDED"}

    def test_models_and_jobs_survive_a_restart(self, workspace):
        from tests.integration.conftest import build_client

        first, first_app = build_client(seed=True)
        made = _adaptive_project(first)
        job_id, result = _run_job(first, made["project_id"], auto_promote=True, notes="restart")
        model_id = result["candidate_model_id"]
        first_app.state.engines.close()

        second, second_app = build_client(seed=True)
        try:
            model = second.get(f"{API}/models/{model_id}")
            assert model.status_code == 200, model.text
            assert model.json()["status"] == "ACTIVE"
            detail = second.get(f"{API}/projects/{made['project_id']}/detail").json()
            assert detail["active_model_version_id"] == model_id
            jobs = second.get(f"{API}/projects/{made['project_id']}/update-jobs").json()
            assert jobs["total"] == 1
            assert jobs["items"][0]["job_id"] == job_id
            # WO-0001 data is on disk too: the same 36 formulations are still there.
            assert detail["counts"]["combination_count"] == made["combination_count"]
        finally:
            second_app.state.engines.close()


# ---------------------------------------------------------------------------
# 5. export / import
# ---------------------------------------------------------------------------
class TestDatasetTransfer:
    def _clone_schema(self, client: TestClient, source_id: str) -> str:
        detail = client.get(f"{API}/projects/{source_id}/detail").json()
        target_id = create_project(client, "round-trip target")
        for factor in detail["factors"]:
            payload: dict[str, object] = {
                "name": factor["name"],
                "display_name": factor["display_name"],
                "factor_type": factor["factor_type"],
            }
            if factor["factor_type"] == "continuous":
                payload["range"] = factor["range"]
            else:
                payload["levels"] = [{"label": level["label"]} for level in factor["levels"]]
            created = client.post(f"{API}/projects/{target_id}/factors", json=payload)
            assert created.status_code == 201, created.text
        for response in detail["responses"]:
            payload = {
                "name": response["name"],
                "display_name": response["display_name"],
                "constraint_type": response["constraint_type"],
            }
            if response["constraint_type"] == "bounded":
                payload["min_value"] = response["min_value"]
                payload["max_value"] = response["max_value"]
            if response["constraint_type"] == "sum_100_group":
                payload["group_id"] = response["group_id"]
            created = client.post(f"{API}/projects/{target_id}/responses", json=payload)
            assert created.status_code == 201, created.text
        return target_id

    def test_csv_and_xlsx_export_import_round_trip(self, api):
        client, _ = api
        project_id = client.get(f"{API}/projects").json()["items"][0]["project_id"]
        target_id = self._clone_schema(client, project_id)

        for dataset_format in ("csv", "xlsx"):
            exported = client.post(
                f"{API}/projects/{project_id}/dataset/export",
                json={"format": dataset_format, "include_predicted": False},
            )
            assert exported.status_code == 200, exported.text
            body = exported.json()
            assert body["row_count"] == 106
            assert len(body["sha256"]) == 64
            raw = base64.b64decode(body["content_base64"])
            assert raw
            if dataset_format == "xlsx":
                assert raw[:2] == b"PK"
            else:
                assert b"combination_id" in raw

            # Same project: every row is recognised and skipped as a duplicate.
            replay = client.post(
                f"{API}/projects/{project_id}/dataset/import",
                json={
                    "format": dataset_format,
                    "data_base64": body["content_base64"],
                    "dry_run": True,
                },
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["dry_run"] is True
            assert replay.json()["imported_measurements"] == 0
            assert replay.json()["skipped_rows"] > 0
            assert replay.json()["validation"]["is_valid"] is True

        # Real import into the cloned project recreates the dataset.
        exported = client.post(
            f"{API}/projects/{project_id}/dataset/export",
            json={"format": "csv", "include_predicted": False},
        ).json()
        imported = client.post(
            f"{API}/projects/{target_id}/dataset/import",
            json={"format": "csv", "data_base64": exported["content_base64"], "dry_run": False},
        )
        assert imported.status_code == 200, imported.text
        body = imported.json()
        assert body["dry_run"] is False
        assert body["imported_combinations"] == 106
        assert body["imported_measurements"] > 600
        assert body["snapshot"] is not None
        counts = client.get(f"{API}/projects/{target_id}/detail").json()["counts"]
        assert counts["combination_count"] == 106
        assert counts["measurement_actual"] > 600


# ---------------------------------------------------------------------------
# 6. the seeded sample project through the whole workflow
# ---------------------------------------------------------------------------
class TestSampleProjectWorkflow:
    def test_sample_project_bootstrap_passes_every_gate_check(self, api):
        """The out-of-the-box seed data can be trained, gated and promoted offline."""

        client, app = api
        project_id = client.get(f"{API}/projects").json()["items"][0]["project_id"]
        job_id, result = _run_job(client, project_id, auto_promote=True, notes="sample bootstrap")
        assert result["status"] == "SUCCEEDED"
        candidate = result["candidate_model_id"]
        gate = app.state.adaptive.get_gate_report(candidate)
        assert all(check["passed"] or not check["blocking"] for check in gate["checks"]), gate
        assert gate["checks"][-1]["name"] == "full_reprediction"
        assert gate["checks"][-1]["passed"] is True
        assert client.get(f"{API}/models/{candidate}").json()["status"] == "ACTIVE"
        assert (
            client.get(f"{API}/projects/{project_id}/detail").json()["active_model_version_id"]
            == candidate
        )

    def test_gate_detects_a_broken_sum_100_group(self, api):
        """A single-member edit of a SUM_100_GROUP response is caught by the gate.

        R1.0 predicts group members independently, so the promotion gate recomputes the
        group sum from the predictions. Editing only one member of the pair makes the
        fitted models disagree with the constraint for every formulation, and the
        candidate is held (not promoted) instead of silently becoming the operating
        model. This documents the observed behaviour; a policy/contract change is the
        PO's decision, not something this integration modifies.
        """

        client, app = api
        project_id = client.get(f"{API}/projects").json()["items"][0]["project_id"]
        detail = client.get(f"{API}/projects/{project_id}/detail").json()
        group = [
            response
            for response in detail["responses"]
            if response["constraint_type"] == "sum_100_group"
        ]
        assert len(group) == 2
        target = group[0]["response_id"]
        measurements = client.get(
            f"{API}/projects/{project_id}/measurements?response_id={target}&value_type=ACTUAL&limit=8"
        ).json()["items"]
        assert measurements
        for measurement in measurements:
            patched = client.patch(
                f"{API}/measurements/{measurement['measurement_id']}",
                json={"value": round(float(measurement["value"]) * 1.02, 6)},
            )
            assert patched.status_code == 200, patched.text

        _, result = _run_job(client, project_id, auto_promote=True, notes="broken group")
        assert result["status"] == "SUCCEEDED"
        candidate = result["candidate_model_id"]
        checks = {check["name"]: check for check in app.state.adaptive.get_gate_report(candidate)["checks"]}
        assert checks["response_constraints"]["passed"] is False
        assert "response constraint" in checks["response_constraints"]["reason"]
        # Held, not promoted: the operating model pointer stays empty.
        assert client.get(f"{API}/models/{candidate}").json()["status"] == "CANDIDATE"
        assert client.get(f"{API}/projects/{project_id}/detail").json()["active_model_version_id"] is None
        rejected = client.post(f"{API}/models/{candidate}/validate")
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "CONSTRAINT_VIOLATION"
