"""Fixtures for the WO-0003 adaptive engine tests.

The engine is exercised over the *mock* WO-0001/WO-0002 engines: WO-0003 depends only
on the two protocols, and the mock engines are the contract-conformant stand-ins until
the real ones land (they are imported here, in the tests — never by the module, which
``test_protocol.py`` enforces).

``SabotageRegression`` wraps a regression engine and injects the failures the gate and
the rollback rules must survive: failed training, failed evaluation/도 prediction,
degraded metrics, unstable coefficients and shifted predictions.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

import pytest

from backend.core.contracts.dto import (
    CombinationGenerateRequest,
    CombinationQuery,
    FactorCreate,
    FactorLevelInput,
    MeasurementCreate,
    ProjectCreate,
    ResponseCreate,
)
from backend.core.contracts.entities import Factor, Project, Response
from backend.core.contracts.enums import ConstraintType, FactorType, GenerationStrategy
from backend.core.contracts.errors import InsufficientDataError, OutOfDomainError, ValidationError
from backend.core.contracts.entities import NumericRange

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
MODEL_V2 = "mdl_00000000000000000002"
SNAPSHOT = "snp_00000000000000000001"
VISCOSITY = "rsp_00000000000000000001"
ADHESION = "rsp_00000000000000000002"
HAZE = "rsp_00000000000000000003"


# ---------------------------------------------------------------------------
# Fault injection around a real regression engine
# ---------------------------------------------------------------------------


class SabotageRegression:
    """Delegating regression engine with switchable defects."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.fail_fit = False
        self.fail_evaluate = False
        self.coefficient_scale = 1.0
        self.nan_coefficients = False
        self.prediction_scale = 1.0
        self.prediction_offset = 0.0
        self.metric_scale = 1.0
        self.fail_predict: set[str] = set()
        self.candidate_ids: set[str] = set()
        self.fit_calls = 0
        self.evaluate_calls = 0
        self.predict_calls = 0

    # -- delegation ------------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    @property
    def _last_candidate(self) -> str | None:
        return next(iter(self.candidate_ids)) if self.candidate_ids else None

    def _is_candidate(self, model_version_id: str) -> bool:
        return model_version_id in self.candidate_ids

    # -- overrides -------------------------------------------------------
    def fit_model(self, project_id: str, payload: Any) -> Any:
        self.fit_calls += 1
        if self.fail_fit:
            raise InsufficientDataError("injected training failure")
        model = self.inner.fit_model(project_id, payload)
        self.candidate_ids.add(model.model_version_id)
        return self._distort(model)

    def _distort(self, model: Any) -> Any:
        if model.coefficients is None:
            return model
        if self.coefficient_scale == 1.0 and not self.nan_coefficients:
            return model
        def scale(value: float) -> float:
            if self.nan_coefficients:
                return float("nan")
            return float(value) * self.coefficient_scale
        coefficients = model.coefficients.model_copy(
            update={
                "terms": [
                    term.model_copy(update={"coefficient": scale(term.coefficient)})
                    for term in model.coefficients.terms
                ],
                "intercept": {
                    key: scale(value) for key, value in model.coefficients.intercept.items()
                },
            }
        )
        return model.model_copy(update={"coefficients": coefficients})

    def evaluate_model(self, model_version_id: str, payload: Any) -> Any:
        self.evaluate_calls += 1
        if self.fail_evaluate and self._is_candidate(model_version_id):
            raise ValidationError("injected evaluation failure")
        report = self.inner.evaluate_model(model_version_id, payload)
        if self.metric_scale == 1.0 or not self._is_candidate(model_version_id):
            return report
        metrics = report.metrics
        scaled = metrics.model_copy(
            update={
                "rmse_macro": metrics.rmse_macro * self.metric_scale,
                "response_metrics": {
                    response_id: value.model_copy(
                        update={"rmse": value.rmse * self.metric_scale}
                    )
                    for response_id, value in metrics.response_metrics.items()
                },
            }
        )
        return report.model_copy(update={"metrics": scaled})

    def predict(self, model_version_id: str, payload: Any) -> Any:
        self.predict_calls += 1
        if (
            self._is_candidate(model_version_id)
            and payload.combination_id in self.fail_predict
        ):
            raise OutOfDomainError(f"injected prediction failure: {payload.combination_id}")
        record = self.inner.predict(model_version_id, payload)
        return self._shift(record, model_version_id)

    def batch_predict(self, model_version_id: str, payload: Any) -> Any:
        if self._is_candidate(model_version_id) and self.fail_predict:
            raise ValidationError("injected batch prediction failure")
        result = self.inner.batch_predict(model_version_id, payload)
        records = [self._shift(record, model_version_id) for record in result.records]
        return result.model_copy(update={"records": records})

    def _shift(self, record: Any, model_version_id: str) -> Any:
        if not self._is_candidate(model_version_id):
            return record
        if self.prediction_scale == 1.0 and self.prediction_offset == 0.0:
            return record
        values = {
            response_id: value * self.prediction_scale + self.prediction_offset
            for response_id, value in record.predicted_values.items()
        }
        return record.model_copy(update={"predicted_values": values})


@pytest.fixture()
def sabotaged(regression_engine):  # type: ignore[no-untyped-def]
    return SabotageRegression(regression_engine)


# ---------------------------------------------------------------------------
# Synthetic project with a known linear truth
# ---------------------------------------------------------------------------


@dataclass
class Synthetic:
    project: Project
    factors: list[Factor]
    responses: list[Response]
    combination_ids: list[str]
    noise: float
    truth: dict[str, float] = field(default_factory=dict)


def build_linear_project(
    data: Any,
    *,
    name: str = "synthetic-linear",
    noise: float = 0.05,
    seed: int = 7,
    points: tuple[float, ...] = (0.0, 1.0, 2.0, 3.0),
    measure: bool = True,
    measure_limit: int | None = None,
) -> Synthetic:
    """Two continuous factors, one two-level categorical, one continuous response.

    ``z = 10 + 2x + 3y + 5*(mode=b) + noise`` — a known truth so the tests can verify
    coefficients, deltas and predictions numerically instead of trusting the engine.
    """

    project = data.create_project(ProjectCreate(name=name, description="synthetic"))
    x = data.define_factor(
        project.project_id,
        FactorCreate(
            name="x",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=3.0),
            discrete_values=list(points),
        ),
    )
    y = data.define_factor(
        project.project_id,
        FactorCreate(
            name="y",
            factor_type=FactorType.CONTINUOUS,
            range=NumericRange(min=0.0, max=3.0),
            discrete_values=list(points),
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
    combos = data.query_combinations(
        project.project_id, CombinationQuery(limit=500)
    ).items
    level_b = mode.levels[1].level_id
    rng = random.Random(seed)
    z_values: dict[str, float] = {}
    for index, combination in enumerate(combos):
        value = (
            10.0
            + 2.0 * float(combination.factor_values[x.factor_id])
            + 3.0 * float(combination.factor_values[y.factor_id])
            + (5.0 if combination.factor_values[mode.factor_id] == level_b else 0.0)
        )
        if noise:
            value += rng.uniform(-noise, noise)
        z_values[combination.combination_id] = value
    if measure:
        limit = measure_limit if measure_limit is not None else len(combos)
        for combination_id in [item.combination_id for item in combos[:limit]]:
            data.register_measurement(
                combination_id,
                MeasurementCreate(response_id=response.response_id, value=z_values[combination_id]),
            )
    return Synthetic(
        project=project,
        factors=[x, y, mode],
        responses=[response],
        combination_ids=[item.combination_id for item in combos],
        noise=noise,
        truth={"intercept": 10.0, "x": 2.0, "y": 3.0, "mode_b": 5.0},
    )


# ---------------------------------------------------------------------------
# Engine fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def parts(seeded_store, data_engine, regression_engine):  # type: ignore[no-untyped-def]
    """Seeded data + regression engines sharing one store."""

    return data_engine, regression_engine


@pytest.fixture()
def state_path(tmp_path):  # type: ignore[no-untyped-def]
    return tmp_path / "adaptive" / "state.json"


@pytest.fixture()
def engine(parts, state_path):  # type: ignore[no-untyped-def]
    from backend.modules.adaptive import AdaptiveLearningEngine

    data, regression = parts
    return AdaptiveLearningEngine(data, regression, state_path=state_path)


@pytest.fixture()
def sabotage_engine(parts, state_path):  # type: ignore[no-untyped-def]
    from backend.modules.adaptive import AdaptiveLearningEngine

    data, regression = parts
    stub = SabotageRegression(regression)
    return AdaptiveLearningEngine(data, stub, state_path=state_path), stub
