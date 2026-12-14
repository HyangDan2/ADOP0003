"""A05 policy and engine settings: thresholds are configuration, not code."""

from __future__ import annotations

import json

import pytest

from backend.core.contracts.enums import MetricName
from backend.modules.adaptive.config import (
    SUPPORTED_STRATEGIES,
    EngineSettings,
    PolicyError,
    PromotionPolicy,
)
from backend.core.contracts.enums import UpdateStrategy


def test_default_policy_validates() -> None:
    policy = PromotionPolicy().validate()
    assert policy.metric is MetricName.RMSE
    assert 0.0 <= policy.max_constraint_violation_rate <= 1.0


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_metric_degradation_ratio", 1.5),
        ("max_constraint_violation_rate", -0.1),
        ("max_prediction_shift_ratio", 2.0),
        ("max_shifted_combination_rate", 9.0),
        ("max_coefficient_magnitude", -1.0),
        ("min_complete_rows", 0),
        ("impact_top_rows", 0),
    ],
)
def test_policy_rejects_out_of_range_thresholds(field: str, value: float) -> None:
    with pytest.raises(PolicyError):
        PromotionPolicy(**{field: value}).validate()


def test_policy_round_trips_through_json(tmp_path) -> None:
    policy = PromotionPolicy(
        metric=MetricName.MAE,
        max_metric_degradation_ratio=0.01,
        min_complete_rows=12,
        impact_top_rows=5,
    ).validate()
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy.to_dict()), encoding="utf-8")
    loaded = PromotionPolicy.from_file(path)
    assert loaded == policy
    assert loaded.digest() == policy.digest()


def test_policy_digest_changes_with_a_threshold() -> None:
    first = PromotionPolicy().digest()
    second = PromotionPolicy(max_metric_degradation_ratio=0.11).digest()
    assert first != second
    assert first == PromotionPolicy().digest()


def test_policy_rejects_unknown_keys() -> None:
    with pytest.raises(PolicyError):
        PromotionPolicy.from_dict({"max_metric_degradation_ratio": 0.1, "surprise": 1})


def test_policy_rejects_unknown_metric() -> None:
    with pytest.raises(ValueError):
        PromotionPolicy.from_dict({"metric": "rmsle"})


def test_settings_enforce_contract_page_limits() -> None:
    with pytest.raises(PolicyError):
        EngineSettings(combination_page_size=501)
    with pytest.raises(PolicyError):
        EngineSettings(prediction_batch_size=1001)
    with pytest.raises(PolicyError):
        EngineSettings(measurement_page_size=1001)
    with pytest.raises(PolicyError):
        EngineSettings(max_jobs_per_project=0)


def test_supported_strategies_document_r1_1_scope() -> None:
    """Re-pin for R1.1 (Gate A contract diff §2.1 / §4 f).

    R1.0 executed ``full_retrain`` (with ``challenger`` as its alias) and refused
    ``incremental``/``windowed``. WO-R11-0001 implements the streaming strategies, so
    the executed set is now the whole ``UpdateStrategy`` enum. This is a scope extension,
    not a relaxation: the assertion is still an equality against the enum, and the R1.0
    two strategies remain part of it.
    """

    assert SUPPORTED_STRATEGIES == set(UpdateStrategy)
    assert UpdateStrategy.FULL_RETRAIN in SUPPORTED_STRATEGIES
    assert UpdateStrategy.CHALLENGER in SUPPORTED_STRATEGIES
    assert UpdateStrategy.RLS in SUPPORTED_STRATEGIES
    assert UpdateStrategy.FORGETTING_SGD in SUPPORTED_STRATEGIES
    assert UpdateStrategy.INCREMENTAL in SUPPORTED_STRATEGIES
    assert UpdateStrategy.WINDOWED in SUPPORTED_STRATEGIES
