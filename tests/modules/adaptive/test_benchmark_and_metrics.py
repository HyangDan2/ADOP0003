"""A02 learning-strategy benchmark (ADR evidence) and A08 operational metrics."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import UpdateRequest
from backend.core.contracts.errors import ValidationError
from backend.modules.adaptive import AdaptiveLearningEngine
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"


def test_benchmark_compares_the_three_strategies(engine: AdaptiveLearningEngine) -> None:
    report = engine.benchmark_strategies(PROJECT)
    assert report["reference_strategy"] == "full_retrain"
    assert report["recommendation"] == "full_retrain"
    assert report["rows"] > 0
    assert report["columns"]
    assert set(report["qualitative"]) == {"full_retrain", "rls", "incremental_sgd"}
    for response_id, payload in report["per_response"].items():
        assert response_id.startswith("rsp_")
        strategies = payload["strategies"]
        assert set(strategies) == {"full_retrain", "rls", "incremental_sgd"}
        for name, result in strategies.items():
            assert result["seconds"] >= 0.0
            assert result["metrics"]["rmse"] >= 0.0
            assert "versus_reference" in result
        assert strategies["full_retrain"]["path_dependent"] is False


def test_rls_reproduces_least_squares_but_adds_state(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="bench")
    report = engine.benchmark_strategies(synthetic.project.project_id)
    for payload in report["per_response"].values():
        rls = payload["strategies"]["rls"]
        # Recursive least squares with a frozen basis and no forgetting reproduces the
        # least-squares solution up to its prior: no accuracy to gain from the extra state.
        assert rls["versus_reference"]["max_difference_relative_to_reference_scale"] < 1e-3
        assert rls["row_order_coefficient_shift"] < 1e-6
        assert report["qualitative"]["rls"]["survives_schema_or_scaling_change"] is False


def test_incremental_sgd_is_path_dependent(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="bench-sgd")
    report = engine.benchmark_strategies(synthetic.project.project_id)
    shifts = [
        payload["strategies"]["incremental_sgd"]["row_order_coefficient_shift"]
        for payload in report["per_response"].values()
    ]
    assert max(shifts) > 1e-6
    for payload in report["per_response"].values():
        sgd = payload["strategies"]["incremental_sgd"]
        assert sgd["path_dependent"] is True
        assert sgd["seconds"] >= payload["strategies"]["full_retrain"]["seconds"] / 100


def test_benchmark_is_deterministic(engine: AdaptiveLearningEngine) -> None:
    first = engine.benchmark_strategies(PROJECT)
    second = engine.benchmark_strategies(PROJECT)
    for response_id in first["per_response"]:
        for name in ("full_retrain", "rls", "incremental_sgd"):
            assert (
                first["per_response"][response_id]["strategies"][name]["metrics"]["rmse"]
                == second["per_response"][response_id]["strategies"][name]["metrics"]["rmse"]
            )


def test_benchmark_rejects_unknown_responses(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(ValidationError):
        engine.benchmark_strategies(PROJECT, response_ids=["rsp_0000000000000000000f"])


# ---------------------------------------------------------------------------
# A08 operational metrics
# ---------------------------------------------------------------------------


def test_operational_metrics_count_successes_failures_and_timings(
    engine: AdaptiveLearningEngine,
) -> None:
    success = engine.request_update(PROJECT, UpdateRequest(auto_promote=True, notes="ok"))
    engine.train_candidate(success.job_id)
    metrics = engine.get_operational_metrics(PROJECT)
    assert metrics["jobs"]["total"] == 1
    assert metrics["jobs"]["succeeded"] == 1
    assert metrics["jobs"]["failed"] == 0
    assert metrics["promotions"] == 1
    assert metrics["rollbacks"] == 0
    timings = metrics["timings_seconds"]
    assert timings["training"]["count"] == 1
    assert timings["reprediction"]["count"] == 1
    assert timings["total"]["last"] >= 0.0
    assert metrics["actual_data"]["current_measurements"] > 0
    assert metrics["actual_data"]["growth_since_first_job"] is not None
    assert metrics["prediction_error_trend"]
    assert metrics["model_performance_trend"]


def test_operational_metrics_record_failures(sabotage_engine) -> None:  # type: ignore[no-untyped-def]
    engine, stub = sabotage_engine
    stub.fail_fit = True
    job = engine.request_update(PROJECT, UpdateRequest(notes="fails"))
    engine.train_candidate(job.job_id)
    metrics = engine.get_operational_metrics(PROJECT)
    assert metrics["jobs"]["failed"] == 1
    assert metrics["jobs"]["succeeded"] == 0
    assert metrics["timings_seconds"]["total"]["count"] == 1


def test_operational_metrics_count_rollbacks_and_holds(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import RollbackModelRequest
    from backend.modules.adaptive import PromotionPolicy

    data, regression = parts
    engine = AdaptiveLearningEngine(
        data, regression, state_path=state_path, policy=PromotionPolicy(min_complete_rows=10_000).validate()
    )
    job = engine.request_update(PROJECT, UpdateRequest(auto_promote=True, notes="held"))
    engine.train_candidate(job.job_id)
    metrics = engine.get_operational_metrics(PROJECT)
    assert metrics["jobs"]["held_promotions"] == 1

    loose = AdaptiveLearningEngine(data, regression, state_path=state_path)
    job2 = loose.request_update(PROJECT, UpdateRequest(auto_promote=True, notes="promote"))
    loose.train_candidate(job2.job_id)
    loose.rollback_model(
        PROJECT,
        RollbackModelRequest(target_model_version_id="mdl_00000000000000000001", reason="metrics"),
    )
    metrics = loose.get_operational_metrics(PROJECT)
    assert metrics["rollbacks"] == 1
    assert metrics["promotions"] >= 1
