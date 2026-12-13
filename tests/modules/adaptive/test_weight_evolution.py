"""A03 weight evolution: coefficients, intercepts, factor impact, history, comparability."""

from __future__ import annotations

import math

import pytest

from backend.core.contracts.dto import (
    FitModelRequest,
    PreprocessingRequestInput,
    UpdateRequest,
)
from backend.core.contracts.errors import ValidationError
from backend.modules.adaptive import AdaptiveLearningEngine
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"


@pytest.fixture()
def trained(engine: AdaptiveLearningEngine, parts):  # type: ignore[no-untyped-def]
    data, _ = parts
    synthetic = build_linear_project(data, name="weights")
    project_id = synthetic.project.project_id
    first = engine.request_update(project_id, UpdateRequest(auto_promote=True, notes="base"))
    engine.train_candidate(first.job_id)
    base = engine.get_active_model(project_id)
    second = engine.request_update(project_id, UpdateRequest(auto_promote=False, notes="candidate"))
    finished = engine.train_candidate(second.job_id)
    candidate = engine.regression.get_model(finished.candidate_model_id)
    return engine, project_id, base, candidate


def test_weight_delta_matches_the_trained_coefficients(trained) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import WeightDeltaRequest

    engine, project_id, base, candidate = trained
    report = engine.analyze_weight_delta(
        WeightDeltaRequest(
            candidate_model_id=candidate.model_version_id,
            base_model_version_id=base.model_version_id,
            top_n=200,
        )
    )
    base_coefficients = {
        (term.response_id, term.term): term.coefficient
        for term in engine.regression.get_coefficients(base.model_version_id).terms
    }
    candidate_coefficients = {
        (term.response_id, term.term): term.coefficient
        for term in engine.regression.get_coefficients(candidate.model_version_id).terms
    }
    assert report.entries
    for entry in report.entries:
        key = (entry.response_id, entry.term)
        assert entry.base_coefficient == pytest.approx(base_coefficients[key], abs=1e-12)
        assert entry.candidate_coefficient == pytest.approx(
            candidate_coefficients[key], abs=1e-12
        )
        assert entry.delta == pytest.approx(
            candidate_coefficients[key] - base_coefficients[key], abs=1e-12
        )
        if abs(base_coefficients[key]) > 1e-12:
            assert entry.relative_delta == pytest.approx(
                entry.delta / abs(base_coefficients[key]), abs=1e-9
            )
    expected_l1 = sum(
        abs(candidate_coefficients[key] - base_coefficients[key]) for key in base_coefficients
    )
    assert report.l1_delta == pytest.approx(expected_l1, rel=1e-9)
    assert report.max_abs_delta == pytest.approx(
        max(abs(entry.delta) for entry in report.entries), abs=1e-12
    )
    assert "intercept delta" in report.summary


def test_weight_evolution_reports_intercept_and_factor_impact(trained) -> None:  # type: ignore[no-untyped-def]
    engine, _, base, candidate = trained
    report = engine.get_weight_evolution(candidate.model_version_id, base.model_version_id)
    base_intercepts = engine.regression.get_coefficients(base.model_version_id).intercept
    candidate_intercepts = engine.regression.get_coefficients(
        candidate.model_version_id
    ).intercept
    for response_id, values in report.intercept.items():
        assert values["base"] == pytest.approx(base_intercepts[response_id])
        assert values["candidate"] == pytest.approx(candidate_intercepts[response_id])
        assert values["delta"] == pytest.approx(
            candidate_intercepts[response_id] - base_intercepts[response_id]
        )
    assert report.factor_impact
    for factor_id, values in report.factor_impact.items():
        assert factor_id.startswith("fct_")
        assert values["delta"] == pytest.approx(values["candidate"] - values["base"])
    # the factor impact covers every factor of the model schema
    schema_factors = {entry.factor_id for entry in candidate.feature_schema}
    assert schema_factors <= set(report.factor_impact)


def test_weight_evolution_carries_the_coefficient_history(trained) -> None:  # type: ignore[no-untyped-def]
    engine, _, base, candidate = trained
    report = engine.get_weight_evolution(candidate.model_version_id, base.model_version_id)
    history = list(report.history)
    ids = [item["model_version_id"] for item in history]
    assert base.model_version_id in ids
    assert candidate.model_version_id in ids
    assert history[-1]["coefficient_count"] > 0
    assert "l1_delta_vs_previous" in history[-1]
    assert history[-1]["update_strategy"] == "full_retrain"


def test_schema_or_scaling_change_flags_incomparable_coefficients(trained) -> None:  # type: ignore[no-untyped-def]
    engine, project_id, base, _ = trained
    degree_two = engine.regression.fit_model(
        project_id,
        FitModelRequest(
            response_ids=[entry.response_id for entry in base.response_schema],
            snapshot_id=base.snapshot_id,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    report = engine.get_weight_evolution(degree_two.model_version_id, base.model_version_id)
    assert report.comparable is False
    assert any("polynomial degree" in reason for reason in report.incomparability_reasons)
    assert all(term.status == "incomparable" for term in report.terms)
    assert "not directly comparable" in report.summary
    from backend.core.contracts.dto import WeightDeltaRequest

    dto = engine.analyze_weight_delta(
        WeightDeltaRequest(
            candidate_model_id=degree_two.model_version_id,
            base_model_version_id=base.model_version_id,
        )
    )
    assert "not directly comparable" in dto.summary


def test_weight_evolution_rejects_models_from_other_projects(trained, parts) -> None:  # type: ignore[no-untyped-def]
    engine, _, base, _ = trained
    data, _ = parts
    other = build_linear_project(data, name="other-weights")
    model = engine.regression.fit_model(
        other.project.project_id,
        FitModelRequest(response_ids=[other.responses[0].response_id]),
    )
    with pytest.raises(ValidationError):
        engine.get_weight_evolution(model.model_version_id, base.model_version_id)


def test_weight_delta_can_be_scoped_to_one_response(trained) -> None:  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import WeightDeltaRequest

    engine, _, base, candidate = trained
    response_id = candidate.response_schema[0].response_id
    report = engine.analyze_weight_delta(
        WeightDeltaRequest(
            candidate_model_id=candidate.model_version_id,
            base_model_version_id=base.model_version_id,
            response_id=response_id,
        )
    )
    assert report.entries
    assert {entry.response_id for entry in report.entries} == {response_id}


def test_coefficients_are_finite_and_deltas_are_small_for_repeated_fits(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    """Re-fitting the same data must reproduce the same coefficients (deterministic)."""

    data, _ = parts
    synthetic = build_linear_project(data, name="determinism")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    base = engine.get_active_model(project_id)
    again = engine.regression.fit_model(
        project_id,
        FitModelRequest(
            response_ids=[entry.response_id for entry in base.response_schema],
            snapshot_id=base.snapshot_id,
        ),
    )
    report = engine.get_weight_evolution(again.model_version_id, base.model_version_id)
    assert math.isfinite(report.l1_delta)
    assert report.l1_delta == pytest.approx(0.0, abs=1e-9)
    assert report.comparable is True
