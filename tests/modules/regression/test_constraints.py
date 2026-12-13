"""R07 response constraints: detect, never clip, auditable sum-100 correction."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import FitModelRequest, PredictRequest
from backend.core.contracts.enums import ConstraintType
from backend.modules.regression import (
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"


def _bounded_project():
    return build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "adhesion",
                lambda values: 3.0 + 0.5 * values["x"],
                constraint_type=ConstraintType.BOUNDED,
                min_value=0.0,
                max_value=5.0,
            )
        ],
        n_formulations=6,
    )


def _percentage_project():
    return build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "conversion",
                lambda values: 50.0 + 8.0 * values["x"],
                constraint_type=ConstraintType.PERCENTAGE_0_100,
            )
        ],
        n_formulations=6,
    )


def _sum_project():
    return build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "organic",
                lambda values: 40.0 + 2.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
            ),
            SyntheticResponse(
                "inorganic",
                lambda values: 30.0 + 1.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
            ),
        ],
        n_formulations=6,
    )


def test_bounded_violation_is_reported_not_clipped() -> None:
    dataset = _bounded_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["adhesion"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    record = engine.predict(
        model.model_version_id,
        PredictRequest(factor_values={dataset.factor_ids["x"]: 10.0}),
    )
    assert record.predicted_values[response_id] == pytest.approx(8.0, abs=1e-8)
    violations = [item for item in record.constraint_violation if item.constraint_type is ConstraintType.BOUNDED]
    assert violations, "a bounded response above max must be reported"
    assert violations[0].max_value == 5.0
    assert violations[0].value == pytest.approx(8.0, abs=1e-8)
    validation = engine.validate_prediction(record.prediction_id)
    assert validation.within_specification is False


def test_percentage_violation_is_reported() -> None:
    dataset = _percentage_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["conversion"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    record = engine.predict(
        model.model_version_id,
        PredictRequest(factor_values={dataset.factor_ids["x"]: 10.0}),
    )
    assert record.predicted_values[response_id] == pytest.approx(130.0, abs=1e-8)
    assert any(
        item.constraint_type is ConstraintType.PERCENTAGE_0_100
        for item in record.constraint_violation
    )


def test_sum_100_group_violation_is_reported_without_adjustment_by_default() -> None:
    dataset = _sum_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_ids = list(dataset.response_ids.values())
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=response_ids)
    )
    record = engine.predict(
        model.model_version_id,
        PredictRequest(factor_values={dataset.factor_ids["x"]: 5.0}),
    )
    assert sum(record.predicted_values.values()) == pytest.approx(85.0, abs=1e-8)
    sums = [
        item
        for item in record.constraint_violation
        if item.constraint_type is ConstraintType.SUM_100_GROUP
    ]
    assert len(sums) == 1
    assert sums[0].value == pytest.approx(85.0, abs=1e-8)
    assert sums[0].group_id == "cured"


def test_proportional_correction_preserves_ratios_and_is_auditable() -> None:
    dataset = _sum_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_ids = list(dataset.response_ids.values())
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            hyperparameters={"constraints": {"sum_100_correction": "proportional"}},
        ),
    )
    record = engine.predict(
        model.model_version_id,
        PredictRequest(factor_values={dataset.factor_ids["x"]: 5.0}),
    )
    delivered = record.predicted_values
    assert sum(delivered.values()) == pytest.approx(100.0, abs=1e-9)
    raw_ratio = (40.0 + 2.0 * 5.0) / (30.0 + 1.0 * 5.0)
    assert delivered[response_ids[0]] / delivered[response_ids[1]] == pytest.approx(raw_ratio, rel=1e-9)
    assert not record.constraint_violation
    explanation = engine.explain_prediction(record.prediction_id)
    assert explanation.adjustments
    assert sum(item.raw_value for item in explanation.adjustments) == pytest.approx(85.0, abs=1e-9)
    raw = {item.response_id: item.raw_value for item in explanation.adjustments}
    assert raw[response_ids[0]] == pytest.approx(50.0, abs=1e-8)
    assert explanation.group_sums["cured"] == pytest.approx(100.0, abs=1e-9)


def test_within_range_prediction_is_within_specification() -> None:
    dataset = _bounded_project()
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    response_id = dataset.response_ids["adhesion"]
    model = engine.fit_model(PROJECT, FitModelRequest(algorithm="ols", response_ids=[response_id]))
    record = engine.predict(
        model.model_version_id,
        PredictRequest(factor_values={dataset.factor_ids["x"]: 1.0}),
    )
    validation = engine.validate_prediction(record.prediction_id)
    assert validation.within_specification is True
    assert validation.constraint_violation == []
