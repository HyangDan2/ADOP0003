"""WO-R11-0001 — streaming strategies inside the adaptive update workflow.

These tests run the real update pipeline (``request_update`` → ``train_candidate`` →
gate → promotion) over the mock data and regression engines and check the parts the
work order makes contractual:

* a strategy request records its parameters on the job and is deduplicated by key,
* the candidate that reaches the gate is the *strategy's* model (its own
  ``update_strategy`` and ``training_diagnostics``), not a full retrain wearing a label,
* a diverged or insufficiently accurate strategy falls back to the full-retrain
  reference with an explicit event — never silently (Gate A §6.10),
* the gate blocks a strategy candidate whose recorded evidence misses the bound,
* replay is deterministic, survives a restart, and picks up corrected and deleted
  measurements on the next run,
* a strategy rejected by its controlled comparison cannot be requested back.
"""

from __future__ import annotations

import random
from typing import Any

import numpy as np
import pytest

from backend.core.contracts.dto import (
    CombinationGenerateRequest,
    CombinationQuery,
    FactorCreate,
    FactorLevelInput,
    FitModelRequest,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    ProjectCreate,
    ResponseCreate,
    SnapshotCreateRequest,
    UpdateRequest,
)
from backend.core.contracts.entities import NumericRange
from backend.core.contracts.enums import (
    ConstraintType,
    FactorType,
    GenerationStrategy,
    JobStatus,
    JobStep,
    ModelLifecycleStatus,
    UpdateStrategy,
)
from backend.core.contracts.errors import ValidationError
from backend.modules.adaptive import AdaptiveLearningEngine
from backend.modules.adaptive import strategies as st
from tests.modules.adaptive.conftest import build_linear_project


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def linear_engine(parts, state_path):
    """An engine whose project is well conditioned and has one ACTIVE full retrain."""

    data, regression = parts
    synthetic = build_linear_project(data, name="strategy-engine")
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    boot = engine.request_update(
        synthetic.project.project_id, UpdateRequest(auto_promote=True, notes="bootstrap")
    )
    finished = engine.train_candidate(boot.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    assert engine.get_active_model(synthetic.project.project_id) is not None
    return engine, synthetic


def _job_step(job, step: JobStep):
    for entry in job.steps:
        if entry.step is step:
            return entry
    raise AssertionError(f"step {step} missing from {[item.step for item in job.steps]}")


def _run(engine, project_id, **payload):
    job = engine.request_update(project_id, UpdateRequest(**payload))
    return job, engine.train_candidate(job.job_id)


# ---------------------------------------------------------------------------
# request intake
# ---------------------------------------------------------------------------


def test_strategy_request_records_its_parameters(linear_engine) -> None:
    engine, synthetic = linear_engine
    job = engine.request_update(
        synthetic.project.project_id,
        UpdateRequest(
            strategy=UpdateStrategy.FORGETTING_SGD,
            learning_rate=0.05,
            forgetting_factor=0.9,
            idempotency_key="r11-sgd-1",
        ),
    )
    assert job.strategy is UpdateStrategy.FORGETTING_SGD
    assert job.learning_rate == pytest.approx(0.05)
    assert job.forgetting_factor == pytest.approx(0.9)
    assert job.idempotency_key == "r11-sgd-1"


def test_parameters_of_another_strategy_are_refused_at_intake(linear_engine) -> None:
    engine, synthetic = linear_engine
    before = engine.get_update_history(synthetic.project.project_id).total
    with pytest.raises(ValidationError) as error:
        engine.request_update(
            synthetic.project.project_id,
            UpdateRequest(strategy=UpdateStrategy.FULL_RETRAIN, forgetting_factor=0.9),
        )
    assert "forgetting_factor" in str(error.value)
    assert engine.get_update_history(synthetic.project.project_id).total == before
    events = [item["event_type"] for item in engine.get_change_history(synthetic.project.project_id)]
    assert "UPDATE_STRATEGY_REJECTED" in events


def test_idempotency_key_returns_one_job(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    first = engine.request_update(
        project_id,
        UpdateRequest(strategy=UpdateStrategy.RLS, idempotency_key="same-key"),
    )
    second = engine.request_update(
        project_id,
        UpdateRequest(strategy=UpdateStrategy.RLS, idempotency_key="same-key", notes="retry"),
    )
    assert second.job_id == first.job_id
    assert engine.get_update_history(project_id).total == 2  # bootstrap + one job


def test_identical_requests_with_different_parameters_are_not_deduplicated(
    linear_engine,
) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    first = engine.request_update(project_id, UpdateRequest(strategy=UpdateStrategy.RLS))
    second = engine.request_update(
        project_id, UpdateRequest(strategy=UpdateStrategy.RLS, forgetting_factor=0.9)
    )
    assert second.job_id != first.job_id


# ---------------------------------------------------------------------------
# the candidate really is the strategy's model
# ---------------------------------------------------------------------------


def test_rls_job_produces_a_strategy_candidate(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    base = engine.get_active_model(project_id)
    job, finished = _run(
        engine,
        project_id,
        strategy=UpdateStrategy.RLS,
        forgetting_factor=1.0,
        auto_promote=True,
    )
    assert finished.status is JobStatus.SUCCEEDED
    candidate_id = finished.candidate_model_id
    assert candidate_id and candidate_id != base.model_version_id
    model = engine.regression.get_model(candidate_id)
    assert model.update_strategy == UpdateStrategy.RLS.value
    diagnostics = model.training_diagnostics
    assert diagnostics["strategy"] == UpdateStrategy.RLS.value
    assert diagnostics["numerical"]["diverged"] is False
    assert diagnostics["numerical"]["condition_number"] is not None
    assert diagnostics["rows_used"] > 0
    assert model.parent_model_version_id == base.model_version_id

    train = _job_step(finished, JobStep.TRAIN_CANDIDATE)
    assert train.detail["strategy"]["fallback"] is False
    assert train.detail["strategy"]["strategy"] == UpdateStrategy.RLS.value
    assert train.detail["strategy"]["rows_used"] == diagnostics["rows_used"]


def test_rls_coefficients_are_the_replayed_least_squares_solution(linear_engine) -> None:
    """RLS with no forgetting is the OLS solution of the same ordered rows."""

    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    _job, finished = _run(
        engine, project_id, strategy=UpdateStrategy.RLS, forgetting_factor=1.0
    )
    model = engine.regression.get_model(finished.candidate_model_id)
    basis = engine._strategy_basis(model, [entry.response_id for entry in model.response_schema])
    for response_id, beta in st.fit_strategy(UpdateStrategy.FULL_RETRAIN, basis).coefficients.items():
        terms = {
            term.term: term.coefficient
            for term in model.coefficients.terms
            if term.response_id == response_id
        }
        actual = np.asarray([model.coefficients.intercept[response_id]] + [terms[column] for column in basis.columns])
        assert float(np.max(np.abs(actual - beta))) <= 1e-9


def _shuffled_forgetting_project(data: Any, *, seed: int = 11) -> Any:
    """A 128-row project measured in a shuffled order (two 8-level factors, one flag).

    The size is what matters: the covariance-form recursion lost positive definiteness
    after 84–87 rows at λ=0.90, so a stream shorter than that could not reproduce the
    correction order's failure end to end.
    """

    project = data.create_project(ProjectCreate(name="forgetting-rls", description="rls"))
    levels = [float(value) for value in range(8)]
    x = data.define_factor(
        project.project_id,
        FactorCreate(
            name="x",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=7.0),
            discrete_values=levels,
        ),
    )
    y = data.define_factor(
        project.project_id,
        FactorCreate(
            name="y",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=7.0),
            discrete_values=levels,
        ),
    )
    mode = data.define_factor(
        project.project_id,
        FactorCreate(
            name="mode",
            factor_type=FactorType.CATEGORICAL,
            levels=[FactorLevelInput(label="a"), FactorLevelInput(label="b")],
        ),
    )
    response = data.define_response(
        project.project_id,
        ResponseCreate(
            name="z",
            display_name="Z",
            constraint_type=ConstraintType.CONTINUOUS,
            min_value=0.0,
            max_value=100.0,
        ),
    )
    data.generate_combinations(
        project.project_id,
        CombinationGenerateRequest(
            strategy=GenerationStrategy.FULL_FACTORIAL, max_combinations=200
        ),
    )
    combinations = data.query_combinations(
        project.project_id, CombinationQuery(limit=500)
    ).items
    level_b = mode.levels[1].level_id
    # sort first: the mock store's insertion ids are random, and the stream order (and so
    # the noise draw and the shuffle) must not depend on them
    combinations = sorted(
        combinations,
        key=lambda item: (
            float(item.factor_values[x.factor_id]),
            float(item.factor_values[y.factor_id]),
            str(item.factor_values[mode.factor_id]),
        ),
    )
    rng = random.Random(seed)
    order = list(combinations)
    rng.shuffle(order)
    for index, combination in enumerate(order):
        value = (
            10.0
            + 2.0 * float(combination.factor_values[x.factor_id])
            + 3.0 * float(combination.factor_values[y.factor_id])
            + (5.0 if combination.factor_values[mode.factor_id] == level_b else 0.0)
            + rng.uniform(-0.05, 0.05)
        )
        data.register_measurement(
            combination.combination_id,
            MeasurementCreate(
                response_id=response.response_id,
                value=value,
                timestamp=f"2026-12-01T00:{index // 60:02d}:{index % 60:02d}+00:00",
            ),
        )
    return project


def test_a_forgetting_rls_job_is_not_discarded_as_diverged(parts, state_path) -> None:
    """PO-CORRECTION_ORDER-20261215-002: λ < 1 on well conditioned data is not a divergence.

    Before the correction this job fell back with ``the run diverged (recursive update
    lost a positive definite denominator)`` at row 84 of ``rows_used``: the requested
    strategy was never evaluated on its own merits. After it, the same request records a
    clean numerical block, and any fallback is the designed accuracy criterion.
    """

    data, regression = parts
    project = _shuffled_forgetting_project(data)
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    project_id = project.project_id
    boot = engine.request_update(project_id, UpdateRequest(auto_promote=True, notes="bootstrap"))
    assert engine.train_candidate(boot.job_id).status is JobStatus.SUCCEEDED

    _job, finished = _run(
        engine,
        project_id,
        strategy=UpdateStrategy.RLS,
        forgetting_factor=0.90,
        auto_promote=True,
    )
    assert finished.status is JobStatus.SUCCEEDED
    evidence = _job_step(finished, JobStep.TRAIN_CANDIDATE).detail["strategy"]
    assert evidence["rows_used"] == 128
    numerical = evidence["numerical"]
    assert numerical["diverged"] is False, numerical["message"]
    assert numerical["condition_number_finite"] is True
    assert numerical["rank_deficient"] is False
    assert numerical["recursion_delta"] is not None
    if evidence["fallback"]:
        # a real forgetting estimator on stationary data may lose the accuracy bound; that
        # is a decision about accuracy, never a numerical failure dressed up as one
        assert "accuracy" in evidence["fallback_reason"]
        assert "diverged" not in evidence["fallback_reason"]


def test_a_forgetting_rls_job_that_wins_promotes_its_own_model(parts, state_path) -> None:
    """With a factor the accuracy bound accepts, the RLS model is the promoted candidate."""

    data, regression = parts
    project = _shuffled_forgetting_project(data, seed=11)
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    project_id = project.project_id
    boot = engine.request_update(project_id, UpdateRequest(auto_promote=True, notes="bootstrap"))
    assert engine.train_candidate(boot.job_id).status is JobStatus.SUCCEEDED

    _job, finished = _run(
        engine,
        project_id,
        strategy=UpdateStrategy.RLS,
        forgetting_factor=0.99,
        auto_promote=True,
    )
    evidence = _job_step(finished, JobStep.TRAIN_CANDIDATE).detail["strategy"]
    assert evidence["fallback"] is False, evidence.get("fallback_reason")
    model = engine.regression.get_model(finished.candidate_model_id)
    assert model.update_strategy == UpdateStrategy.RLS.value
    assert model.training_diagnostics["numerical"]["diverged"] is False
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert "UPDATE_STRATEGY_FALLBACK" not in events
    assert "STRATEGY_CANDIDATE_CREATED" in events


def test_windowed_with_the_whole_history_matches_the_reference(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    reference = engine._strategy_basis(
        engine.get_active_model(project_id),
        [entry.response_id for entry in engine.get_active_model(project_id).response_schema],
    )
    window = reference.n_rows
    _job, finished = _run(
        engine,
        project_id,
        strategy=UpdateStrategy.WINDOWED,
        window_size=window,
        auto_promote=True,
    )
    model = engine.regression.get_model(finished.candidate_model_id)
    assert model.update_strategy == UpdateStrategy.WINDOWED.value
    train = _job_step(finished, JobStep.TRAIN_CANDIDATE)
    assert train.detail["strategy"]["fallback"] is False
    assert train.detail["strategy"]["degradation_vs_reference"] == pytest.approx(0.0, abs=1e-9)


def test_promoted_strategy_model_becomes_active(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    _job, finished = _run(
        engine, project_id, strategy=UpdateStrategy.RLS, auto_promote=True
    )
    active = engine.get_active_model(project_id)
    assert active.model_version_id == finished.candidate_model_id
    assert active.status is ModelLifecycleStatus.ACTIVE
    assert engine.state.active_prediction_snapshot.get(project_id)
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert "STRATEGY_CANDIDATE_CREATED" in events
    assert "MODEL_PROMOTED" in events


def test_a_strategy_candidate_waits_for_approval_without_auto_promote(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    base = engine.get_active_model(project_id)
    _job, finished = _run(engine, project_id, strategy=UpdateStrategy.RLS, auto_promote=False)
    assert finished.status is JobStatus.SUCCEEDED
    record = engine.state.models[finished.candidate_model_id]
    assert record.status == ModelLifecycleStatus.VALIDATED.value
    assert engine.get_active_model(project_id).model_version_id == base.model_version_id


# ---------------------------------------------------------------------------
# explicit fallback (Gate A §6.10)
# ---------------------------------------------------------------------------


def test_diverged_strategy_falls_back_loudly(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    base = engine.get_active_model(project_id)
    _job, finished = _run(
        engine,
        project_id,
        strategy=UpdateStrategy.FORGETTING_SGD,
        learning_rate=1_000.0,
    )
    assert finished.status is JobStatus.SUCCEEDED
    train = _job_step(finished, JobStep.TRAIN_CANDIDATE)
    evidence = train.detail["strategy"]
    assert evidence["fallback"] is True
    assert "diverged" in evidence["fallback_reason"]
    assert finished.candidate_model_id != base.model_version_id
    fallback_model = engine.regression.get_model(finished.candidate_model_id)
    assert fallback_model.update_strategy is None  # the reference, not a fake strategy model
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert "UPDATE_STRATEGY_FALLBACK" in events
    completed = [
        item
        for item in engine.get_change_history(project_id)
        if item["event_type"] == "UPDATE_COMPLETED"
    ]
    assert completed[-1]["detail"]["strategy_fallback"] is True


def test_an_strategy_requested_with_too_little_data_falls_back(engine: AdaptiveLearningEngine) -> None:
    """The seeded fixture design is rank deficient and holds a single response block."""

    job = engine.request_update(
        "prj_00000000000000000001",
        UpdateRequest(strategy=UpdateStrategy.WINDOWED, window_size=4),
    )
    finished = engine.train_candidate(job.job_id)
    assert finished.status is JobStatus.SUCCEEDED
    evidence = _job_step(finished, JobStep.TRAIN_CANDIDATE).detail["strategy"]
    # Either the strategy was usable or it fell back with a reason; never a silent swap.
    assert evidence["strategy"] == UpdateStrategy.WINDOWED.value
    if evidence["fallback"]:
        assert evidence["fallback_reason"]


# ---------------------------------------------------------------------------
# gate evidence
# ---------------------------------------------------------------------------


def _strategy_candidate(engine: AdaptiveLearningEngine, synthetic, *, diagnostics: dict):
    """Register a strategy candidate with hand-written evidence for the gate tests."""

    project_id = synthetic.project.project_id
    base = engine.get_active_model(project_id)
    snapshot = engine.data.create_snapshot(
        project_id, SnapshotCreateRequest(label="gate-evidence")
    )
    reference = engine._fit_candidate(project_id, snapshot.snapshot_id, base)
    basis = engine._strategy_basis(
        reference, [entry.response_id for entry in reference.response_schema]
    )
    fit = st.fit_strategy(UpdateStrategy.RLS, basis)
    return st.materialise_strategy_model(
        engine.regression,
        reference=reference,
        basis=basis,
        fit=fit,
        strategy=UpdateStrategy.RLS,
        parent_model_version_id=base.model_version_id,
        snapshot_id=snapshot.snapshot_id,
        diagnostics=diagnostics,
    )


def test_gate_blocks_a_strategy_beyond_the_accuracy_bound(linear_engine) -> None:
    engine, synthetic = linear_engine
    candidate = _strategy_candidate(
        engine,
        synthetic,
        diagnostics={
            "strategy": "rls",
            "numerical": {
                "condition_number": 2.0,
                "condition_number_finite": True,
                "diverged": False,
                "degradation_vs_reference": 0.20,
                "degradation_finite": True,
                "drift": {"detected": False},
            },
        },
    )
    report = engine._gate_report(candidate, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert report.passed is False
    assert checks["numerical_stability"].passed is False
    assert "bound" in checks["numerical_stability"].reason


def test_gate_allows_the_drift_bound_for_a_drifting_stream(linear_engine) -> None:
    engine, synthetic = linear_engine
    candidate = _strategy_candidate(
        engine,
        synthetic,
        diagnostics={
            "strategy": "rls",
            "numerical": {
                "condition_number": 2.0,
                "condition_number_finite": True,
                "diverged": False,
                "degradation_vs_reference": 0.02,
                "degradation_finite": True,
                "drift": {"detected": True, "kind": "residual_shift"},
            },
        },
    )
    report = engine._gate_report(candidate, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert checks["numerical_stability"].passed is True
    assert checks["numerical_stability"].actual["drift"]["detected"] is True


def test_gate_blocks_a_diverged_strategy(linear_engine) -> None:
    engine, synthetic = linear_engine
    candidate = _strategy_candidate(
        engine,
        synthetic,
        diagnostics={
            "strategy": "forgetting_sgd",
            "numerical": {
                "condition_number": 2.0,
                "condition_number_finite": True,
                "diverged": True,
                "message": "weighted loss became non-finite",
                "degradation_vs_reference": 0.0,
                "degradation_finite": True,
                "drift": {"detected": False},
            },
        },
    )
    report = engine._gate_report(candidate, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert report.passed is False
    assert checks["numerical_stability"].passed is False
    assert "diverged" in checks["numerical_stability"].reason


def test_gate_blocks_a_strategy_without_a_finite_condition_number(linear_engine) -> None:
    engine, synthetic = linear_engine
    candidate = _strategy_candidate(
        engine,
        synthetic,
        diagnostics={
            "strategy": "rls",
            "numerical": {
                "condition_number": None,
                "condition_number_finite": False,
                "diverged": False,
                "degradation_vs_reference": 0.0,
                "degradation_finite": True,
                "drift": {"detected": False},
            },
        },
    )
    report = engine._gate_report(candidate, refresh=True)
    checks = {check.name: check for check in report.checks}
    assert checks["numerical_stability"].passed is False
    assert "condition number" in checks["numerical_stability"].reason


# ---------------------------------------------------------------------------
# replay: corrected data, deleted data, determinism, restart
# ---------------------------------------------------------------------------


def _measurements(data, project_id):
    return data.query_measurements(project_id, MeasurementQuery(limit=1000)).items


def _strategy_digest(engine, finished) -> str:
    return _job_step(finished, JobStep.TRAIN_CANDIDATE).detail["strategy"]["coefficient_digest"]


def test_corrected_measurement_is_picked_up_by_the_replay(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    _job, first = _run(engine, project_id, strategy=UpdateStrategy.RLS)

    measurement = _measurements(engine.data, project_id)[0]
    engine.data.update_measurement(
        measurement.measurement_id,
        MeasurementUpdate(value=float(measurement.effective_value) + 25.0),
    )
    _job, second = _run(engine, project_id, strategy=UpdateStrategy.RLS)
    evidence = _job_step(second, JobStep.TRAIN_CANDIDATE).detail["strategy"]
    assert evidence["fallback"] is False
    delta = _job_step(second, JobStep.VALIDATE_INPUT).detail["dataset"]["delta"]
    assert delta["changed_measurements"] >= 1

    # the second candidate equals a from-scratch replay of the corrected data
    model = engine.regression.get_model(second.candidate_model_id)
    basis = engine._strategy_basis(model, [entry.response_id for entry in model.response_schema])
    replay = st.fit_strategy(UpdateStrategy.RLS, basis)
    assert replay.digest() == evidence["coefficient_digest"]
    # ... and it is a different answer from the pre-correction run
    assert _strategy_digest(engine, first) != _strategy_digest(engine, second)


def test_deleted_measurement_narrows_the_stream(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    _job, first = _run(engine, project_id, strategy=UpdateStrategy.RLS)
    rows_before = _job_step(first, JobStep.TRAIN_CANDIDATE).detail["strategy"]["rows_used"]

    measurement = _measurements(engine.data, project_id)[0]
    engine.data.delete_measurement(measurement.measurement_id)
    _job, second = _run(engine, project_id, strategy=UpdateStrategy.RLS)
    evidence = _job_step(second, JobStep.TRAIN_CANDIDATE).detail["strategy"]
    assert evidence["rows_used"] == rows_before - 1
    delta = _job_step(second, JobStep.VALIDATE_INPUT).detail["dataset"]["delta"]
    assert delta["removed_measurements"] >= 1

    model = engine.regression.get_model(second.candidate_model_id)
    basis = engine._strategy_basis(model, [entry.response_id for entry in model.response_schema])
    assert st.fit_strategy(UpdateStrategy.RLS, basis).digest() == evidence["coefficient_digest"]


def test_identical_runs_reproduce_the_same_coefficients(parts, state_path) -> None:
    data, regression = parts
    synthetic = build_linear_project(data, name="replay")
    engine = AdaptiveLearningEngine(
        data, regression, state_path=state_path, settings=None
    )
    project_id = synthetic.project.project_id
    boot = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(boot.job_id)
    _job, first = _run(engine, project_id, strategy=UpdateStrategy.RLS, notes="run-1")
    _job, second = _run(engine, project_id, strategy=UpdateStrategy.RLS, notes="run-2")
    assert _strategy_digest(engine, first) == _strategy_digest(engine, second)


def test_a_restart_reproduces_the_same_answer_and_keeps_the_verdicts(parts, state_path) -> None:
    data, regression = parts
    synthetic = build_linear_project(data, name="restart")
    engine = AdaptiveLearningEngine(data, regression, state_path=state_path)
    project_id = synthetic.project.project_id
    boot = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(boot.job_id)
    engine.evaluate_strategies(project_id=project_id)
    _job, before_restart = _run(
        engine, project_id, strategy=UpdateStrategy.RLS, notes="before-restart"
    )

    restarted = AdaptiveLearningEngine(data, regression, state_path=state_path)
    assert restarted.get_strategy_verdicts() == engine.get_strategy_verdicts()
    _job, after_restart = _run(
        restarted, project_id, strategy=UpdateStrategy.RLS, notes="after-restart"
    )
    assert _strategy_digest(restarted, after_restart) == _strategy_digest(engine, before_restart)
    # the job that was finished before the restart is still readable and unchanged
    history = restarted.get_update_history(project_id, limit=10)
    assert before_restart.job_id in {job.job_id for job in history.items}


# ---------------------------------------------------------------------------
# strategy selection (a rejected strategy cannot come back by accident)
# ---------------------------------------------------------------------------


def test_evaluate_strategies_records_verdicts(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    report = engine.evaluate_strategies(project_id=project_id)
    assert report["synthetic"] is True
    verdicts = engine.get_strategy_verdicts()
    assert set(verdicts) == {"rls", "forgetting_sgd", "windowed"}
    assert all(verdict["status"] == "validated" for verdict in verdicts.values())
    stored = engine.get_strategy_report()
    assert stored["report"]["reference_strategy"] == "full_retrain"
    assert stored["verdicts"] == verdicts
    assert "full_retrain" in stored["supported_strategies"]
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert "STRATEGY_COMPARISON_EVALUATED" in events


def test_a_rejected_strategy_is_refused_until_it_is_re_evaluated(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    engine.state.strategy_verdicts["windowed"] = {
        "status": "rejected",
        "reasons": ["stationary re-prediction ratio 1.4 exceeded 1.005"],
    }
    engine._save()
    with pytest.raises(ValidationError) as error:
        engine.request_update(project_id, UpdateRequest(strategy=UpdateStrategy.WINDOWED))
    assert "rejected by the controlled comparison" in str(error.value)
    events = [item["event_type"] for item in engine.get_change_history(project_id)]
    assert "UPDATE_STRATEGY_REJECTED" in events
    # the reference strategy and the other candidates stay available
    assert engine.request_update(project_id, UpdateRequest()).status is JobStatus.QUEUED
    assert (
        engine.request_update(
            project_id, UpdateRequest(strategy=UpdateStrategy.RLS)
        ).status
        is JobStatus.QUEUED
    )


# ---------------------------------------------------------------------------
# challenger
# ---------------------------------------------------------------------------


def test_challenger_records_a_challenger_evaluation(linear_engine) -> None:
    engine, synthetic = linear_engine
    project_id = synthetic.project.project_id
    _job, finished = _run(engine, project_id, strategy=UpdateStrategy.CHALLENGER)
    compare = _job_step(finished, JobStep.COMPARE_MODELS)
    challenger = compare.detail["comparison"]["challenger"]
    assert challenger["strategy"] == UpdateStrategy.CHALLENGER.value
    assert challenger["champion_model_version_id"]
    assert challenger["challenger_model_version_id"] == finished.candidate_model_id
    assert challenger["metric"] == "rmse"
    assert isinstance(challenger["beats_champion"], bool)
