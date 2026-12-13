"""The eleven-step adaptive update workflow: traceability, decisions and failures."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import UpdateRequest
from backend.core.contracts.enums import JobStatus, JobStep, StepStatus
from backend.modules.adaptive import AdaptiveLearningEngine, PromotionPolicy
from backend.modules.adaptive.records import WORKFLOW_STAGES
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


def _run(engine: AdaptiveLearningEngine, **payload) -> tuple[str, object]:
    job = engine.request_update(PROJECT, UpdateRequest(**payload))
    return job.job_id, engine.train_candidate(job.job_id)


def test_full_workflow_traces_all_eleven_stages(engine: AdaptiveLearningEngine) -> None:
    job_id, finished = _run(engine, auto_promote=True)
    assert finished.status is JobStatus.SUCCEEDED
    assert finished.progress == 100.0
    assert finished.finished_at is not None

    trace = engine.get_job_trace(job_id)["stages"]
    assert [stage["stage"] for stage in trace] == list(WORKFLOW_STAGES)
    for stage in trace:
        assert stage["status"] in {"SUCCEEDED", "SKIPPED"}, stage
        assert stage["finished_at"] is not None
        assert stage["started_at"] is not None
    statuses = {stage["stage"]: stage["status"] for stage in trace}
    assert statuses["atomic_activation"] == "SUCCEEDED"
    assert statuses["impact_analysis"] == "SUCCEEDED"


def test_job_steps_follow_the_contract_order(engine: AdaptiveLearningEngine) -> None:
    _, finished = _run(engine, auto_promote=True)
    steps = finished.steps
    assert [step.step for step in steps] == [
        JobStep.VALIDATE_INPUT,
        JobStep.BUILD_SNAPSHOT,
        JobStep.TRAIN_CANDIDATE,
        JobStep.EVALUATE_CANDIDATE,
        JobStep.COMPARE_MODELS,
        JobStep.VALIDATE_CANDIDATE,
        JobStep.PROMOTE,
        JobStep.FINALIZE,
    ]
    assert all(step.status is StepStatus.SUCCEEDED for step in steps)
    for step in steps:
        assert step.started_at is not None and step.finished_at is not None


def test_step_details_carry_the_step_results(engine: AdaptiveLearningEngine) -> None:
    _, finished = _run(engine, auto_promote=True)
    by_step = {step.step: step.detail for step in finished.steps}

    assert by_step[JobStep.VALIDATE_INPUT]["dataset"]["fingerprint"]
    assert by_step[JobStep.VALIDATE_INPUT]["included_combinations"] > 0
    assert by_step[JobStep.BUILD_SNAPSHOT]["snapshot_id"].startswith("snp_")
    assert by_step[JobStep.TRAIN_CANDIDATE]["candidate_model_id"].startswith("mdl_")
    assert by_step[JobStep.TRAIN_CANDIDATE]["parent_model_version_id"] == MODEL_V1
    assert by_step[JobStep.EVALUATE_CANDIDATE]["basis"]
    assert "comparison" in by_step[JobStep.COMPARE_MODELS]
    assert by_step[JobStep.COMPARE_MODELS]["weight_evolution"] is not None
    gate = by_step[JobStep.VALIDATE_CANDIDATE]["gate"]
    assert [check["name"] for check in gate["checks"]] == [
        "training_success",
        "validation_performance",
        "numerical_stability",
        "response_constraints",
        "excessive_prediction_shift",
        "data_sufficiency",
        "full_reprediction",
    ]
    reprediction = by_step[JobStep.VALIDATE_CANDIDATE]["reprediction"]
    assert reprediction["predicted"] == reprediction["requested"]
    assert by_step[JobStep.PROMOTE]["activated"] is True
    assert by_step[JobStep.PROMOTE]["prediction_snapshot_id"].startswith("psnp_")


def test_progress_is_recorded_while_the_job_runs(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(PROJECT, UpdateRequest())
    finished = engine.train_candidate(job.job_id)
    assert finished.progress == 100.0
    assert [step.step for step in finished.steps][0] is JobStep.VALIDATE_INPUT
    # the job ends SUCCEEDED only with progress 100 (contract invariant)
    assert finished.status is JobStatus.SUCCEEDED


def test_auto_promote_false_keeps_the_candidate_validated(engine: AdaptiveLearningEngine) -> None:
    _, finished = _run(engine, auto_promote=False)
    assert finished.status is JobStatus.SUCCEEDED
    candidate = engine.regression.get_model(finished.candidate_model_id)
    viewed = engine._view(candidate)
    assert viewed.status.value == "VALIDATED"
    promote_step = next(step for step in finished.steps if step.step is JobStep.PROMOTE)
    assert promote_step.status is StepStatus.SKIPPED
    assert "awaits" in promote_step.message
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_impact_and_prediction_snapshot_are_stored(engine: AdaptiveLearningEngine) -> None:
    _, finished = _run(engine, auto_promote=True)
    impact = engine.get_update_impact(finished.candidate_model_id)
    assert impact["candidate_model_id"] == finished.candidate_model_id
    assert impact["base_model_version_id"] == MODEL_V1
    assert impact["combination_count"] > 0
    assert impact["rows"]
    snapshot = engine.get_active_prediction_snapshot(PROJECT)
    assert snapshot["model_version_id"] == finished.candidate_model_id
    assert snapshot["predictions"]


def test_a_failed_training_leaves_the_active_model_untouched(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    active_before = engine.get_active_model(PROJECT)
    snapshot_before = engine.get_active_prediction_snapshot(PROJECT)
    stub.fail_fit = True
    job_id, finished = _run(engine, auto_promote=True)
    assert finished.status is JobStatus.FAILED
    assert finished.error is not None and finished.error.code == "INSUFFICIENT_DATA"
    assert finished.progress < 100.0
    assert finished.finished_at is not None
    assert engine.get_active_model(PROJECT).model_version_id == active_before.model_version_id
    assert engine.get_active_prediction_snapshot(PROJECT) == snapshot_before
    trace = engine.get_job_trace(job_id)["stages"]
    assert any(stage["status"] == "FAILED" for stage in trace)
    assert any(stage["status"] == "SKIPPED" for stage in trace)
    final = finished.steps[-1]
    assert final.step is JobStep.FINALIZE and final.status is StepStatus.FAILED


def test_a_failed_evaluation_blocks_the_update(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    stub.fail_evaluate = True
    _, finished = _run(engine, auto_promote=True)
    assert finished.status is JobStatus.FAILED
    assert "evaluation" in finished.error.message
    assert engine.get_active_model(PROJECT).version_label == "v1"


def test_partial_reprediction_failure_is_not_ignored(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    # make the candidate's prediction of one combination fail, then run
    target = None
    job = engine.request_update(PROJECT, UpdateRequest(auto_promote=True))
    original_fit = stub.fit_model

    def fit_and_sabotage(project_id, payload):  # type: ignore[no-untyped-def]
        model = original_fit(project_id, payload)
        stub.fail_predict = {target} if target else set()
        return model

    stub.fit_model = fit_and_sabotage  # type: ignore[assignment]
    from backend.core.contracts.dto import CombinationQuery
    from backend.core.contracts.enums import ExclusionStatus

    target = engine.data.query_combinations(
        PROJECT, CombinationQuery(exclusion_status=ExclusionStatus.INCLUDED, limit=1)
    ).items[0].combination_id
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    trace = {stage["stage"]: stage for stage in engine.get_job_trace(job.job_id)["stages"]}
    reprediction = trace["full_combination_reprediction"]["detail"]
    assert reprediction["failed_combinations"] == 1
    gate = {check["name"]: check for check in trace["promotion_decision"]["detail"]["gate"]["checks"]}
    assert gate["full_reprediction"]["passed"] is False
    assert trace["promotion_decision"]["detail"]["gate"]["passed"] is False
    assert engine.get_active_model(PROJECT).version_label == "v1"
    promote_step = next(step for step in finished.steps if step.step is JobStep.PROMOTE)
    assert promote_step.status is StepStatus.SKIPPED


def test_held_candidate_is_recorded_with_a_decision(engine: AdaptiveLearningEngine) -> None:
    strict = AdaptiveLearningEngine(
        engine.data,
        engine.regression,
        state_path=engine.settings.state_path,
        policy=PromotionPolicy(min_complete_rows=10_000).validate(),
    )
    _, finished = _run(strict, auto_promote=True)
    assert finished.status is JobStatus.SUCCEEDED
    assert engine.get_active_model(PROJECT).version_label == "v1"
    gate = strict.get_gate_report(finished.candidate_model_id)
    assert gate["passed"] is False
    failed = {check["name"] for check in gate["checks"] if not check["passed"]}
    assert failed == {"data_sufficiency"}
    events = [item["event_type"] for item in strict.get_change_history(PROJECT)]
    assert "CANDIDATE_HELD" in events
    record = strict.state.models[finished.candidate_model_id]
    assert record.status == "CANDIDATE"
    assert record.promotion_decision["decision"] == "held"


def test_initial_model_workflow_uses_the_initial_policy(engine: AdaptiveLearningEngine, parts) -> None:  # type: ignore[no-untyped-def]
    data, _ = parts
    synthetic = build_linear_project(data, name="first-model")
    project_id = synthetic.project.project_id
    job = engine.request_update(
        project_id, UpdateRequest(auto_promote=True, notes="initial model")
    )
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    assert finished.base_model_version_id is None
    gate = engine.get_gate_report(finished.candidate_model_id)
    assert gate["initial_model"] is True
    checks = {check["name"]: check for check in gate["checks"]}
    assert checks["excessive_prediction_shift"]["passed"] is True
    assert checks["excessive_prediction_shift"]["blocking"] is False
    assert gate["passed"] is True
    active = engine.get_active_model(project_id)
    assert active.model_version_id == finished.candidate_model_id
    assert active.status.value == "ACTIVE"
    trace = {stage["stage"]: stage for stage in engine.get_job_trace(job.job_id)["stages"]}
    assert trace["active_model_lookup"]["detail"]["initial_model"] is True
    assert trace["impact_analysis"]["status"] == "SKIPPED"


def test_initial_model_that_is_rejected_leaves_no_active_model(
    sabotage_engine,  # type: ignore[no-untyped-def]
) -> None:
    engine, stub = sabotage_engine
    synthetic = build_linear_project(engine.data, name="bad-first")
    stub.prediction_scale = 5.0
    job = engine.request_update(
        synthetic.project.project_id, UpdateRequest(auto_promote=True)
    )
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    assert engine.get_active_model(synthetic.project.project_id) is None
    gate = engine.get_gate_report(finished.candidate_model_id)
    assert gate["passed"] is False
    assert {check["name"] for check in gate["checks"] if not check["passed"]} >= {
        "response_constraints"
    }


def test_a_job_needs_a_queued_state_to_train(engine: AdaptiveLearningEngine) -> None:
    job = engine.request_update(PROJECT, UpdateRequest())
    engine.train_candidate(job.job_id)
    with pytest.raises(Exception):
        engine.train_candidate(job.job_id)
