"""Contract-facing analysis: model comparison and combination impact DTOs."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    CombinationImpactRequest,
    ModelComparisonRequest,
    PredictRequest,
    UpdateRequest,
)
from backend.core.contracts.enums import ImpactStrategy, MetricName
from backend.core.contracts.errors import NotFoundError, ValidationError
from backend.modules.adaptive import AdaptiveLearningEngine
from tests.modules.adaptive.conftest import build_linear_project

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
MODEL_V2 = "mdl_00000000000000000002"
SNAPSHOT = "snp_00000000000000000001"
VISCOSITY = "rsp_00000000000000000001"


def test_compare_models_uses_one_validation_basis(engine: AdaptiveLearningEngine) -> None:
    result = engine.compare_models(
        ModelComparisonRequest(model_ids=[MODEL_V1, MODEL_V2], metric=MetricName.RMSE)
    )
    assert result.metric is MetricName.RMSE
    assert result.snapshot_id == SNAPSHOT
    assert "same validation basis" in result.note
    assert result.winner_model_id in {MODEL_V1, MODEL_V2}
    assert [row.rank for row in result.rows] == [1, 2]
    assert result.rows[0].delta_to_best == 0.0
    assert result.rows[0].metric_value <= result.rows[1].metric_value
    assert result.rows[0].version_label in {"v1", "v2"}


def test_compare_models_honours_an_explicit_snapshot(engine: AdaptiveLearningEngine) -> None:
    result = engine.compare_models(
        ModelComparisonRequest(
            model_ids=[MODEL_V1, MODEL_V2], metric=MetricName.R2, snapshot_id=SNAPSHOT
        )
    )
    assert result.snapshot_id == SNAPSHOT
    assert result.metric is MetricName.R2
    assert result.rows[0].metric_value >= result.rows[1].metric_value


def test_compare_models_rejects_different_projects(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    from backend.core.contracts.dto import FitModelRequest

    data, _ = parts
    other = build_linear_project(data, name="other-compare")
    model = engine.regression.fit_model(
        other.project.project_id,
        FitModelRequest(response_ids=[other.responses[0].response_id]),
    )
    with pytest.raises(ValidationError):
        engine.compare_models(ModelComparisonRequest(model_ids=[MODEL_V1, model.model_version_id]))


def test_compare_models_rejects_unknown_models(engine: AdaptiveLearningEngine) -> None:
    with pytest.raises(NotFoundError):
        engine.compare_models(
            ModelComparisonRequest(model_ids=[MODEL_V1, "mdl_0000000000000000000f"])
        )


# ---------------------------------------------------------------------------
# Combination impact (contract DTO) — main effect / range sweep
# ---------------------------------------------------------------------------


def test_combination_impact_is_computed_from_the_trained_model(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="impact-probe")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    model = engine.get_active_model(project_id)
    x = synthetic.factors[0]
    response_id = synthetic.responses[0].response_id

    report = engine.analyze_combination_impact(
        CombinationImpactRequest(
            model_version_id=model.model_version_id,
            response_id=response_id,
            factor_id=x.factor_id,
            strategy=ImpactStrategy.MAIN_EFFECT,
            top_n=10,
        )
    )
    assert {entry.factor_id for entry in report.entries} == {x.factor_id}
    assert [entry.rank for entry in report.entries] == list(
        range(1, len(report.entries) + 1)
    )
    assert "centre point" in report.note

    # independent recomputation: the same model, the same probe values
    centre = {
        factor.factor_id: (
            (factor.range.min + factor.range.max) / 2.0
            if factor.range is not None
            else factor.levels[0].level_id
        )
        for factor in synthetic.factors
    }
    baseline = engine.regression.predict(
        model.model_version_id, PredictRequest(factor_values=centre, response_ids=[response_id])
    ).predicted_values[response_id]
    for entry in report.entries:
        probe = dict(centre)
        probe[entry.factor_id] = entry.value if entry.value is not None else entry.level_id
        predicted = engine.regression.predict(
            model.model_version_id,
            PredictRequest(factor_values=probe, response_ids=[response_id]),
        ).predicted_values[response_id]
        assert entry.predicted_mean == pytest.approx(predicted, abs=1e-9)
        assert entry.effect == pytest.approx(predicted - baseline, abs=1e-9)


def test_range_sweep_returns_the_sweep_points(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="impact-sweep")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    model = engine.get_active_model(project_id)
    report = engine.analyze_combination_impact(
        CombinationImpactRequest(
            model_version_id=model.model_version_id,
            response_id=synthetic.responses[0].response_id,
            factor_id=synthetic.factors[1].factor_id,
            strategy=ImpactStrategy.RANGE_SWEEP,
            top_n=10,
        )
    )
    assert len(report.entries) == 5
    assert report.entries[0].value is not None


def test_combination_impact_sees_the_direction_of_a_coefficient(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="impact-direction")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    model = engine.get_active_model(project_id)
    x = synthetic.factors[0]
    report = engine.analyze_combination_impact(
        CombinationImpactRequest(
            model_version_id=model.model_version_id,
            response_id=synthetic.responses[0].response_id,
            factor_id=x.factor_id,
        )
    )
    by_value = {entry.value: entry for entry in report.entries}
    assert by_value[x.range.min].effect < 0 < by_value[x.range.max].effect
    assert by_value[x.range.max].effect > by_value[x.range.min].effect


def test_combination_impact_rejects_unknown_response_or_factor(
    engine: AdaptiveLearningEngine, parts  # type: ignore[no-untyped-def]
) -> None:
    data, _ = parts
    synthetic = build_linear_project(data, name="impact-errors")
    project_id = synthetic.project.project_id
    job = engine.request_update(project_id, UpdateRequest(auto_promote=True))
    engine.train_candidate(job.job_id)
    model = engine.get_active_model(project_id)
    with pytest.raises(ValidationError):
        engine.analyze_combination_impact(
            CombinationImpactRequest(
                model_version_id=model.model_version_id,
                response_id="rsp_0000000000000000000f",
            )
        )
    with pytest.raises(ValidationError):
        engine.analyze_combination_impact(
            CombinationImpactRequest(
                model_version_id=model.model_version_id,
                response_id=synthetic.responses[0].response_id,
                factor_id="fct_0000000000000000000f",
            )
        )
    with pytest.raises(NotFoundError):
        engine.analyze_combination_impact(
            CombinationImpactRequest(
                model_version_id="mdl_0000000000000000000f",
                response_id=synthetic.responses[0].response_id,
            )
        )


def test_combination_impact_on_the_fixture_project(engine: AdaptiveLearningEngine) -> None:
    report = engine.analyze_combination_impact(
        CombinationImpactRequest(model_version_id=MODEL_V1, response_id=VISCOSITY, top_n=5)
    )
    assert report.entries
    assert len(report.entries) <= 5
    assert all(entry.factor_id for entry in report.entries)
    assert VISCOSITY in report.note or report.response_id == VISCOSITY
