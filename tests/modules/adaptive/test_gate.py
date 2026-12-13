"""A05 promotion gate: every check must be able to block, and never silently pass."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import PromoteModelRequest, UpdateRequest
from backend.core.contracts.errors import (
    ConstraintViolationError,
    ErrorCode,
    InsufficientDataError,
)
from backend.modules.adaptive import AdaptiveLearningEngine, PromotionPolicy
from backend.modules.adaptive.gate import gate_error
from backend.modules.adaptive.records import GateCheck, PromotionGateReport

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def _engine_with(parts, state_path, **policy_overrides) -> AdaptiveLearningEngine:  # type: ignore[no-untyped-def]
    data, regression = parts
    return AdaptiveLearningEngine(
        data,
        regression,
        state_path=state_path,
        policy=PromotionPolicy(**policy_overrides).validate(),
    )


def _run(engine: AdaptiveLearningEngine, **payload):
    job = engine.request_update(PROJECT, UpdateRequest(**payload))
    return engine.train_candidate(job.job_id)


def _checks(engine: AdaptiveLearningEngine, model_id: str) -> dict[str, dict]:
    report = engine.get_gate_report(model_id)
    return {check["name"]: check for check in report["checks"]}


def test_healthy_candidate_passes_every_check(engine: AdaptiveLearningEngine) -> None:
    finished = _run(engine, auto_promote=False)
    checks = _checks(engine, finished.candidate_model_id)
    assert len(checks) == 7
    assert all(check["passed"] for check in checks.values())
    report = engine.get_gate_report(finished.candidate_model_id)
    assert report["passed"] is True
    assert report["forced"] is False
    assert report["policy_digest"] == engine.policy.digest()


def test_degraded_metrics_block_promotion(
    parts, state_path, sabotage_engine  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    strict = AdaptiveLearningEngine(
        engine.data,
        stub,
        state_path=state_path,
        policy=PromotionPolicy(max_metric_degradation_ratio=0.0).validate(),
    )
    stub.metric_scale = 3.0
    finished = _run(strict, auto_promote=True)
    checks = _checks(strict, finished.candidate_model_id)
    assert checks["validation_performance"]["passed"] is False
    assert "worse than the allowed" in checks["validation_performance"]["reason"]
    assert strict.get_active_model(PROJECT).version_label == "v1"
    record = strict.state.models[finished.candidate_model_id]
    assert record.promotion_decision["decision"] == "held"
    assert record.promotion_decision["metric_delta"] is not None


def test_unstable_coefficients_block_promotion(
    parts, state_path, sabotage_engine  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    strict = AdaptiveLearningEngine(
        engine.data,
        stub,
        state_path=state_path,
        policy=PromotionPolicy(max_coefficient_magnitude=10.0).validate(),
    )
    stub.coefficient_scale = 1e6
    finished = _run(strict, auto_promote=True)
    checks = _checks(strict, finished.candidate_model_id)
    assert checks["numerical_stability"]["passed"] is False
    assert strict.get_active_model(PROJECT).version_label == "v1"


def test_non_finite_coefficients_block_promotion(sabotage_engine) -> None:  # type: ignore[no-untyped-def]
    engine, stub = sabotage_engine
    stub.nan_coefficients = True
    finished = _run(engine, auto_promote=True)
    checks = _checks(engine, finished.candidate_model_id)
    assert checks["numerical_stability"]["passed"] is False
    assert "NaN" in checks["numerical_stability"]["reason"]
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_response_constraint_violation_blocks_promotion(sabotage_engine) -> None:  # type: ignore[no-untyped-def]
    engine, stub = sabotage_engine
    stub.prediction_scale = 6.0
    finished = _run(engine, auto_promote=True)
    checks = _checks(engine, finished.candidate_model_id)
    assert checks["response_constraints"]["passed"] is False
    assert checks["response_constraints"]["actual"]["violating_combinations"] > 0
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_excessive_prediction_shift_blocks_promotion(
    parts, state_path, sabotage_engine  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    strict = AdaptiveLearningEngine(
        engine.data,
        stub,
        state_path=state_path,
        policy=PromotionPolicy(
            max_prediction_shift_ratio=1e-9,
            max_shifted_combination_rate=0.1,
            max_constraint_violation_rate=1.0,
        ).validate(),
    )
    stub.prediction_scale = 1.0001
    finished = _run(strict, auto_promote=True)
    checks = _checks(strict, finished.candidate_model_id)
    assert checks["excessive_prediction_shift"]["passed"] is False
    assert checks["excessive_prediction_shift"]["actual"]["shifted_rate"] > 0.1
    assert strict.get_active_model(PROJECT).version_label == "v1"


def test_insufficient_data_blocks_promotion(parts, state_path) -> None:  # type: ignore[no-untyped-def]
    strict = _engine_with(parts, state_path, min_complete_rows=10_000)
    finished = _run(strict, auto_promote=True)
    checks = _checks(strict, finished.candidate_model_id)
    assert checks["data_sufficiency"]["passed"] is False
    assert checks["data_sufficiency"]["code"] == ErrorCode.INSUFFICIENT_DATA.value
    report = strict.get_gate_report(finished.candidate_model_id)
    error = gate_error(PromotionGateReport.from_dict(report))
    assert isinstance(error, InsufficientDataError)
    assert error.http_status == 422


def test_incomplete_reprediction_blocks_promotion(sabotage_engine) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import CombinationQuery
    from backend.core.contracts.enums import ExclusionStatus

    engine, stub = sabotage_engine
    target = engine.data.query_combinations(
        PROJECT, CombinationQuery(exclusion_status=ExclusionStatus.INCLUDED, limit=1)
    ).items[0].combination_id
    original = stub.fit_model

    def fit_and_fail(project_id, payload):  # type: ignore[no-untyped-def]
        model = original(project_id, payload)
        stub.fail_predict = {target}
        return model

    stub.fit_model = fit_and_fail  # type: ignore[assignment]
    finished = _run(engine, auto_promote=True)
    checks = _checks(engine, finished.candidate_model_id)
    assert checks["full_reprediction"]["passed"] is False
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_validate_candidate_raises_and_leaves_the_state_unchanged(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    stub.prediction_scale = 6.0
    finished = _run(engine, auto_promote=False)
    record_before = dict(engine.state.models[finished.candidate_model_id].to_dict())
    with pytest.raises(ConstraintViolationError) as error:
        engine.validate_candidate(finished.candidate_model_id)
    assert error.value.code is ErrorCode.CONSTRAINT_VIOLATION
    assert error.value.http_status == 422
    assert engine.state.models[finished.candidate_model_id].status == "CANDIDATE"
    assert engine.state.gate_reports[finished.candidate_model_id].passed is False
    assert record_before["status"] == "CANDIDATE"
    events = [item["event_type"] for item in engine.get_change_history(PROJECT)]
    assert "GATE_EVALUATED" in events


def test_validate_candidate_with_insufficient_data_raises_the_documented_code(
    parts, state_path  # type: ignore[no-untyped-def]
) -> None:
    strict = _engine_with(parts, state_path, min_complete_rows=10_000)
    finished = _run(strict, auto_promote=False)
    with pytest.raises(InsufficientDataError) as error:
        strict.validate_candidate(finished.candidate_model_id)
    assert error.value.code is ErrorCode.INSUFFICIENT_DATA
    assert strict.state.models[finished.candidate_model_id].status == "CANDIDATE"


def test_validate_candidate_is_idempotent(engine: AdaptiveLearningEngine) -> None:
    finished = _run(engine, auto_promote=False)
    first = engine.validate_candidate(finished.candidate_model_id)
    second = engine.validate_candidate(finished.candidate_model_id)
    assert first.status.value == second.status.value == "VALIDATED"


def test_force_promotion_records_the_bypass_without_claiming_a_pass(
    parts, state_path  # type: ignore[no-untyped-def]
) -> None:
    strict = _engine_with(parts, state_path, min_complete_rows=10_000)
    finished = _run(strict, auto_promote=False)
    promoted = strict.promote_model(
        finished.candidate_model_id,
        PromoteModelRequest(reason="break glass", force=True),
    )
    assert promoted.status.value == "ACTIVE"
    report = strict.get_gate_report(finished.candidate_model_id)
    assert report["passed"] is False
    assert report["forced"] is True
    decision = promoted.promotion_decision
    assert decision is not None
    assert "forced" in decision.reason
    assert decision.decision.value == "promoted"


def test_gate_report_serialises_and_round_trips(engine: AdaptiveLearningEngine) -> None:
    finished = _run(engine, auto_promote=False)
    document = engine.state.gate_reports[finished.candidate_model_id].to_dict()
    restored = PromotionGateReport.from_dict(document)
    assert restored.passed == document["passed"]
    assert [check.name for check in restored.checks] == [
        check["name"] for check in document["checks"]
    ]
    assert all(isinstance(check, GateCheck) for check in restored.checks)


def test_sparse_coefficients_are_not_a_training_failure(engine: AdaptiveLearningEngine) -> None:
    """A lasso model may zero out every term of one response; the intercepts remain."""

    finished = _run(engine, auto_promote=False)
    candidate = engine._view(engine.regression.get_model(finished.candidate_model_id))
    assert candidate.coefficients is not None
    kept_response = candidate.response_schema[0].response_id
    sparse = candidate.model_copy(
        update={
            "coefficients": candidate.coefficients.model_copy(
                update={
                    "terms": [
                        term
                        for term in candidate.coefficients.terms
                        if term.response_id == kept_response
                    ]
                }
            )
        }
    )
    report = engine._gate_report(sparse, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert checks["training_success"].passed is True
    assert checks["numerical_stability"].passed is True


def test_missing_intercept_fails_the_training_check(engine: AdaptiveLearningEngine) -> None:
    finished = _run(engine, auto_promote=False)
    candidate = engine._view(engine.regression.get_model(finished.candidate_model_id))
    assert candidate.coefficients is not None
    broken = candidate.model_copy(
        update={
            "coefficients": candidate.coefficients.model_copy(
                update={"intercept": dict(list(candidate.coefficients.intercept.items())[:1])}
            )
        }
    )
    report = engine._gate_report(broken, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert checks["training_success"].passed is False
    assert "intercept" in checks["training_success"].reason


def test_gate_summary_lists_failed_checks(engine: AdaptiveLearningEngine) -> None:
    report = PromotionGateReport(
        model_version_id="mdl_x",
        base_model_version_id=None,
        checks=(
            GateCheck(
                name="training_success",
                passed=False,
                code="VALIDATION_ERROR",
                actual=None,
                threshold=1,
                reason="no coefficients",
            ),
            GateCheck(
                name="data_sufficiency",
                passed=True,
                code="INSUFFICIENT_DATA",
                actual=10,
                threshold=8,
                reason="ok",
                blocking=False,
            ),
        ),
        passed=False,
        initial_model=True,
        evaluated_at="2026-01-01T00:00:00+00:00",
        policy_digest="abc",
        dataset_fingerprint="def",
    )
    assert "training_success" in report.summary()
    assert "data_sufficiency" not in report.summary()
    assert len(report.failed_checks) == 1
