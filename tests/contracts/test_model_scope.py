"""Model scope — the linear family, polynomial features preserved.

``ADOP0003-PO-GATE-A-CLARIFY-002`` and its REV.01 fixed the R1.0 model basis to
WO-0002 R02 (OLS/multiple linear regression, Ridge, Lasso). Only ``ols``,
``ridge`` and ``lasso`` were accepted; ``elastic_net``, ``polynomial``,
``random_forest`` and ``gradient_boosting`` are request validation errors (422).

R1.1 (``ADOP0003-CO-0003`` WO-R11-0002) adds ``huber`` to the same linear family as
the robust-regression candidate. The expected set below is therefore re-pinned to
exactly four values — an equality, not a relaxed membership check — and the four
unsupported values must still be 422. Tree models remain outside the contract.

Polynomial terms and interactions are *feature settings*, not algorithms: degree
defaults to 1 (1차항), the user may explicitly select degree 2, and
``include_interactions`` is an independent option. The selected settings are
recorded on the model version and replayed identically for prediction. R1.1 also
makes the schema state the accepted degree range (1 or 2); 3·4차는 DTO에서 422다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.core.contracts.dto import (
    FitModelRequest,
    PredictRequest,
    PreprocessingRequestInput,
)
from backend.core.contracts.entities import DegreeComparison, ModelVersion
from backend.core.contracts.enums import (
    AlgorithmName,
    FactorType,
    PolynomialDegreeDecision,
    ValidationSplitMethod,
)

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "docs" / "architecture" / "API_SPEC.json"
FRONTEND_TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
SNAPSHOT = "snp_00000000000000000001"
VISCOSITY = "rsp_00000000000000000001"
RESPONSES = [f"rsp_{index:020d}" for index in range(1, 8)]

R11_ROBUST_ALGORITHMS = {"huber"}
SUPPORTED_ALGORITHMS = {"ols", "ridge", "lasso"} | R11_ROBUST_ALGORITHMS
UNSUPPORTED_ALGORITHMS = (
    "elastic_net",
    "polynomial",
    "random_forest",
    "gradient_boosting",
)


# ---------------------------------------------------------------------------
# 1. Algorithm surface — enum, OpenAPI, frontend mirror, request validation
# ---------------------------------------------------------------------------


def test_algorithm_enum_matches_r1_0_scope() -> None:
    values = {member.value for member in AlgorithmName}
    assert values == SUPPORTED_ALGORITHMS
    for name in UNSUPPORTED_ALGORITHMS:
        assert name not in values


def test_openapi_algorithm_enum_matches_r1_0_scope() -> None:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    enum = spec["components"]["schemas"]["AlgorithmName"]["enum"]
    assert sorted(enum) == sorted(SUPPORTED_ALGORITHMS)
    serialized = json.dumps(spec)
    for name in UNSUPPORTED_ALGORITHMS:
        # Wire values appear as JSON strings; ``polynomial_degree`` is a feature field.
        assert f'"{name}"' not in serialized, name


def test_frontend_mirror_matches_r1_0_scope() -> None:
    text = FRONTEND_TYPES.read_text(encoding="utf-8")
    for name in SUPPORTED_ALGORITHMS:
        assert f"'{name}'" in text, name
    for name in UNSUPPORTED_ALGORITHMS:
        assert f"'{name}'" not in text, name


@pytest.mark.parametrize("algorithm", UNSUPPORTED_ALGORITHMS)
def test_fit_request_rejects_unsupported_algorithms(algorithm: str) -> None:
    with pytest.raises(ValidationError):
        FitModelRequest(algorithm=algorithm, response_ids=[VISCOSITY])


@pytest.mark.parametrize("algorithm", UNSUPPORTED_ALGORITHMS)
def test_api_rejects_unsupported_algorithms(client: TestClient, algorithm: str) -> None:
    response = client.post(
        f"/api/v1/projects/{PROJECT}/models/fit",
        json={"algorithm": algorithm, "response_ids": [VISCOSITY]},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("algorithm", sorted(SUPPORTED_ALGORITHMS))
def test_fit_request_accepts_supported_algorithms(algorithm: str) -> None:
    request = FitModelRequest(algorithm=algorithm, response_ids=[VISCOSITY])
    assert request.algorithm.value == algorithm


def test_api_impurity_importance_is_422(client: TestClient) -> None:
    """Impurity importance is tree-only, and R1.0 has no tree model."""

    response = client.get(f"/api/v1/models/{MODEL_V1}/feature-importance?method=impurity")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert "tree-based model" in body["message"]


# ---------------------------------------------------------------------------
# 2. Polynomial features and interactions — settings, not algorithms
# ---------------------------------------------------------------------------


def test_default_feature_settings_are_degree_1_without_interactions() -> None:
    request = FitModelRequest(algorithm="ols", response_ids=[VISCOSITY])
    assert request.preprocessing.polynomial_degree == 1
    assert request.preprocessing.include_interactions is False


def test_degree_2_is_an_explicit_selection() -> None:
    request = FitModelRequest(
        algorithm="ols",
        response_ids=[VISCOSITY],
        preprocessing=PreprocessingRequestInput(polynomial_degree=2),
    )
    assert request.preprocessing.polynomial_degree == 2

    with pytest.raises(ValidationError):
        PreprocessingRequestInput(polynomial_degree=0)


def test_openapi_documents_feature_settings() -> None:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    schemas = spec["components"]["schemas"]
    request = schemas["PreprocessingRequestInput"]["properties"]
    record = schemas["PreprocessingConfig"]["properties"]
    for properties in (request, record):
        assert properties["polynomial_degree"]["default"] == 1
        assert properties["include_interactions"]["default"] is False
    comparison = schemas["DegreeComparison"]["properties"]
    assert comparison["split_method"]["default"] == ValidationSplitMethod.GROUP_BY_FORMULATION.value
    assert comparison["metric"]["default"] == "rmse"
    assert comparison["formulation_key"]["default"] == "combination_id"


def test_frontend_mirror_documents_feature_settings() -> None:
    text = FRONTEND_TYPES.read_text(encoding="utf-8")
    assert "polynomial_degree" in text
    assert "include_interactions" in text
    assert "degree_comparison" in text
    assert "'group_by_formulation'" in text
    assert "'adopted'" in text and "'retained'" in text


def test_fit_records_degree_and_interaction_settings(seeded_engines) -> None:
    _, regression, _ = seeded_engines
    model = regression.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=RESPONSES,
            snapshot_id=SNAPSHOT,
            preprocessing=PreprocessingRequestInput(
                polynomial_degree=2, include_interactions=True
            ),
        ),
    )

    assert model.algorithm is AlgorithmName.OLS
    assert model.preprocessing_config.polynomial_degree == 2
    assert model.preprocessing_config.include_interactions is True

    columns = [column for entry in model.feature_schema for column in entry.columns]
    assert any(column.endswith("^2") for column in columns)
    continuous = [
        entry.name
        for entry in model.feature_schema
        if entry.factor_type is FactorType.CONTINUOUS
    ]
    expected_interactions = {
        f"{first}*{second}"
        for index, first in enumerate(continuous)
        for second in continuous[index + 1 :]
    }
    terms = {term.term for term in (model.coefficients.terms if model.coefficients else [])}
    assert expected_interactions <= terms
    assert not any("*" in column for column in columns), (
        "interaction terms are generated columns, not entries inside a factor's own columns"
    )


def test_default_fit_has_no_higher_terms(seeded_engines) -> None:
    _, regression, _ = seeded_engines
    model = regression.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=RESPONSES, snapshot_id=SNAPSHOT),
    )
    columns = [column for entry in model.feature_schema for column in entry.columns]
    assert not any("^" in column or "*" in column for column in columns)
    assert model.preprocessing_config.polynomial_degree == 1
    assert model.preprocessing_config.include_interactions is False


def test_prediction_replays_the_recorded_feature_settings(seeded_engines) -> None:
    _, regression, _ = seeded_engines
    model = regression.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=RESPONSES,
            snapshot_id=SNAPSHOT,
            preprocessing=PreprocessingRequestInput(
                polynomial_degree=2, include_interactions=True
            ),
        ),
    )
    combination = next(
        item
        for item in regression.store.combinations.values()
        if item.exclusion_status.value == "included"
    )
    record = regression.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )

    for response_id, predicted in record.predicted_values.items():
        assert predicted == pytest.approx(
            _reference_prediction(model, combination.factor_values, response_id), rel=1e-9, abs=1e-9
        )


def _reference_prediction(model: ModelVersion, factor_values: dict, response_id: str) -> float:
    """Independent design-matrix replay of the recorded preprocessing settings."""

    values: dict[str, float] = {}
    continuous: list[str] = []
    for entry in model.feature_schema:
        value = factor_values[entry.factor_id]
        if entry.factor_type is FactorType.CATEGORICAL:
            known = {level.level_id for level in entry.levels}
            assert value in known
            for level in entry.levels:
                values[f"{entry.name}={level.label}"] = 1.0 if value == level.level_id else 0.0
        else:
            number = float(value)
            continuous.append(entry.name)
            for column in entry.columns:
                degree = int(column.rsplit("^", 1)[1]) if "^" in column else 1
                values[column] = number**degree
    if model.preprocessing_config.include_interactions:
        for index, first in enumerate(continuous):
            for second in continuous[index + 1 :]:
                values[f"{first}*{second}"] = values[first] * values[second]

    columns = [column for entry in model.feature_schema for column in entry.columns]
    if model.preprocessing_config.include_interactions:
        columns += [column for column, _, _ in _interaction_triples(continuous)]
    stats = {stat.column: stat for stat in model.feature_stats}
    design = [1.0] + [
        (values[column] - stats[column].mean) / (stats[column].std or 1.0) for column in columns
    ]

    assert model.coefficients is not None
    total = model.coefficients.intercept.get(response_id, 0.0)
    for term in model.coefficients.terms:
        if term.response_id != response_id:
            continue
        total += term.coefficient * design[columns.index(term.term) + 1]
    return total


def _interaction_triples(names: list[str]) -> list[tuple[str, str, str]]:
    return [
        (f"{first}*{second}", first, second)
        for index, first in enumerate(names)
        for second in names[index + 1 :]
    ]


# ---------------------------------------------------------------------------
# 3. 1차 vs 2차 comparison record (REV.01 §2)
# ---------------------------------------------------------------------------


def test_degree_comparison_adopts_degree_2_only_on_lower_error() -> None:
    record = DegreeComparison(
        validation_error={"1": 3.4, "2": 2.9},
        selected_degree=2,
        decision=PolynomialDegreeDecision.ADOPTED,
    )
    assert record.split_method is ValidationSplitMethod.GROUP_BY_FORMULATION
    assert record.formulation_key == "combination_id"
    assert record.compared_degrees == [1, 2]

    with pytest.raises(ValidationError):
        DegreeComparison(
            validation_error={"1": 2.9, "2": 3.4},
            selected_degree=2,
            decision=PolynomialDegreeDecision.ADOPTED,
        )


def test_degree_comparison_retains_degree_1_with_reason() -> None:
    record = DegreeComparison(
        validation_error={"1": 2.9, "2": 3.4},
        selected_degree=1,
        decision=PolynomialDegreeDecision.RETAINED,
        reason="2차항이 검증 오차를 줄이지 못했다",
    )
    assert record.selected_degree == 1

    with pytest.raises(ValidationError):
        DegreeComparison(
            validation_error={"1": None, "2": None},
            selected_degree=1,
            decision=PolynomialDegreeDecision.RETAINED,
        )


def test_model_record_carries_the_degree_comparison() -> None:
    fixtures = json.loads(
        (ROOT / "samples" / "mock_fixtures" / "fixtures.json").read_text(encoding="utf-8")
    )
    models = [ModelVersion.model_validate(item) for item in fixtures["models"]]
    reference = models[1]
    assert all(model.degree_comparison is None for model in models)
    record = DegreeComparison(
        validation_error={"1": 2.5, "2": 2.1},
        selected_degree=2,
        decision=PolynomialDegreeDecision.ADOPTED,
    )
    stamped = reference.model_copy(update={"degree_comparison": record})
    reloaded = ModelVersion.model_validate(stamped.model_dump(mode="json"))
    assert reloaded.degree_comparison == record
