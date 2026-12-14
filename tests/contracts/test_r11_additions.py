"""R1.1 additive contract — robust regression, recursive strategies, intervals.

``ADOP0003-CO-0003`` Gate A adds contract surface without changing any R1.0 payload:

* ``AlgorithmName`` gains ``huber`` (robust regression candidate, WO-R11-0002);
  tree models stay outside the contract.
* ``UpdateStrategy`` gains ``rls`` and ``forgetting_sgd`` (WO-R11-0001), and
  ``UpdateRequest``/``UpdateJob`` carry ``idempotency_key``, ``forgetting_factor``,
  ``window_size`` and ``learning_rate`` (WO-R11-0003).
* ``EvaluationMetrics``, ``ModelVersion``, ``ModelCoefficients`` and
  ``PredictionRecord`` gain optional fields: adjusted R² · constraint violation rate ·
  interval coverage, training diagnostics · update strategy, raw terms, prediction and
  confidence intervals · interval level · constraint handling.

* An R1.0 record parses from its R1.0 payload and re-serialises to it plus nulls, so an
  R1.0 client keeps working and nothing already stored changes meaning.
* ``API_SPEC.json`` documents every addition as optional and the frontend mirror follows.

This module pins that compatibility instead of assuming it, and pins the shared R1.1
shape fixture (``samples/mock_fixtures/r11_fixtures.json``) the four R1.1 streams build on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.core.contracts.dto import PreprocessingRequestInput, UpdateRequest
from backend.core.contracts.entities import (
    EvaluationMetrics,
    ModelCoefficients,
    ModelVersion,
    PredictionRecord,
    UpdateJob,
)
from backend.core.contracts.enums import AlgorithmName, UpdateStrategy
from backend.core.contracts.version import CONTRACT_REVISION, CONTRACT_VERSION
from backend.modules.regression.algorithms import (
    UNIMPLEMENTED_ALGORITHMS,
    resolve_hyperparameters,
)

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "docs" / "architecture" / "API_SPEC.json"
R11_PATH = ROOT / "samples" / "mock_fixtures" / "r11_fixtures.json"
MANIFEST_PATH = ROOT / "docs" / "architecture" / "CONTRACT_MANIFEST.json"
FRONTEND_TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"
FRONTEND_WIRE = ROOT / "frontend" / "src" / "api" / "wire.ts"

PROJECT = "prj_00000000000000000001"
VISCOSITY = "rsp_00000000000000000001"
ORGANIC = "rsp_00000000000000000005"
INORGANIC = "rsp_00000000000000000006"

MODEL_R11_KEYS = ("training_diagnostics", "update_strategy")
COEFFICIENT_R11_KEYS = ("raw_terms",)
PREDICTION_R11_KEYS = (
    "prediction_interval_lower",
    "prediction_interval_upper",
    "confidence_interval_lower",
    "confidence_interval_upper",
    "interval_level",
    "constraint_applied",
)
JOB_R11_KEYS = ("idempotency_key", "forgetting_factor", "window_size", "learning_rate")
METRICS_R11_KEYS = ("adjusted_r2_macro", "constraint_violation_rate", "interval_coverage")

CONTRACT_ALGORITHMS = {"ols", "ridge", "lasso", "huber"}
TREE_ALGORITHMS = ("random_forest", "gradient_boosting")
R11_STRATEGIES = {"rls", "forgetting_sgd"}


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def r11_document() -> dict:
    return json.loads(R11_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. The revision is recorded, and the R1.0 pins stay truthful
# ---------------------------------------------------------------------------


def test_revision_is_recorded_without_moving_the_wire_version() -> None:
    assert CONTRACT_VERSION == "R1.0", "R1.1 is additive; the wire version must not move"
    assert CONTRACT_REVISION == "R1.1"


def test_manifest_pins_the_revision_and_the_r11_fixture() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["contract_version"] == "R1.0"
    assert manifest["contract_revision"] == "R1.1"
    assert "samples/mock_fixtures/r11_fixtures.json" in manifest["files"]
    assert "samples/mock_fixtures/fixtures.json" in manifest["files"]


# ---------------------------------------------------------------------------
# 2. Algorithm and strategy scope
# ---------------------------------------------------------------------------


def test_algorithm_enum_adds_huber_only() -> None:
    assert {member.value for member in AlgorithmName} == CONTRACT_ALGORITHMS
    for name in TREE_ALGORITHMS:
        assert name not in {member.value for member in AlgorithmName}


def test_strategy_enum_adds_the_two_recursive_candidates() -> None:
    values = {member.value for member in UpdateStrategy}
    assert values == {"full_retrain", "incremental", "windowed", "challenger"} | R11_STRATEGIES


def test_openapi_exposes_the_same_algorithm_and_strategy_values(spec: dict) -> None:
    schemas = spec["components"]["schemas"]
    assert sorted(schemas["AlgorithmName"]["enum"]) == sorted(CONTRACT_ALGORITHMS)
    assert R11_STRATEGIES <= set(schemas["UpdateStrategy"]["enum"])
    serialized = json.dumps(spec)
    for name in TREE_ALGORITHMS:
        assert f'"{name}"' not in serialized, name


def test_frontend_mirror_follows_the_contract() -> None:
    types = FRONTEND_TYPES.read_text(encoding="utf-8")
    for name in ("huber", "rls", "forgetting_sgd"):
        assert f"'{name}'" in types, name
    assert "CONTRACT_REVISION = 'R1.1'" in types
    for name in TREE_ALGORITHMS:
        assert f"'{name}'" not in types, name


def test_contract_algorithm_without_an_implementation_fails_clearly() -> None:
    """A contract-valid algorithm either runs or fails clearly — never internally.

    WO-R11-0002 replaced the Gate A placeholder guard with a working ``huber`` fit
    (re-pin of a Gate A assertion, PO approval §4.2): ``huber`` now resolves to its
    documented defaults and leaves :data:`UNIMPLEMENTED_ALGORITHMS`. The guard itself
    stays in ``resolve_hyperparameters`` so a future contract value this build cannot
    run is still an explicit 422, and the API-level invariant is pinned by
    :func:`test_api_never_returns_an_internal_error_for_a_contract_algorithm`.
    """

    resolved = resolve_hyperparameters(AlgorithmName.HUBER, None)
    assert resolved["epsilon"] == pytest.approx(1.345)
    assert resolved["max_iter"] >= 1
    assert resolved["constraints"] == {"sum_100_correction": "report"}
    assert AlgorithmName.HUBER not in UNIMPLEMENTED_ALGORITHMS


def test_api_never_returns_an_internal_error_for_a_contract_algorithm(
    client: TestClient,
) -> None:
    response = client.post(
        f"/api/v1/projects/{PROJECT}/models/fit",
        json={"algorithm": "huber", "response_ids": [VISCOSITY]},
    )
    assert response.status_code in (200, 201, 422), response.text
    if response.status_code == 422:
        assert response.json()["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------------
# 3. Update request / job carry the strategy parameters
# ---------------------------------------------------------------------------


def test_update_request_accepts_strategy_parameters() -> None:
    request = UpdateRequest(
        strategy=UpdateStrategy.RLS,
        idempotency_key="r11-request-0001",
        forgetting_factor=0.995,
        window_size=12,
        learning_rate=0.01,
    )
    assert request.strategy is UpdateStrategy.RLS
    assert request.forgetting_factor == 0.995
    assert request.window_size == 12
    assert request.learning_rate == 0.01


def test_update_request_defaults_to_the_r1_0_payload() -> None:
    request = UpdateRequest()
    assert request.idempotency_key is None
    assert request.forgetting_factor is None
    assert request.window_size is None
    assert request.learning_rate is None


@pytest.mark.parametrize(
    "payload",
    [
        {"forgetting_factor": 0.0},
        {"forgetting_factor": 1.5},
        {"window_size": 0},
        {"learning_rate": 0.0},
        {"idempotency_key": "k" * 121},
    ],
)
def test_update_request_rejects_out_of_range_parameters(payload: dict) -> None:
    with pytest.raises(ValidationError):
        UpdateRequest(**payload)


def test_r11_fixture_jobs_record_their_parameters(r11_document: dict) -> None:
    jobs = [UpdateJob.model_validate(item) for item in r11_document["update_jobs"]]
    assert {job.strategy for job in jobs} == {UpdateStrategy.RLS, UpdateStrategy.FORGETTING_SGD}
    keys = [job.idempotency_key for job in jobs]
    assert all(keys) and len(set(keys)) == len(keys)
    by_strategy = {job.strategy: job for job in jobs}
    assert by_strategy[UpdateStrategy.RLS].forgetting_factor == pytest.approx(0.995)
    sgd = by_strategy[UpdateStrategy.FORGETTING_SGD]
    assert sgd.window_size == 12
    assert sgd.learning_rate == pytest.approx(0.01)


# ---------------------------------------------------------------------------
# 4. Evaluation metrics, model record and raw terms
# ---------------------------------------------------------------------------


def test_evaluation_metrics_optional_metrics_round_trip(r11_document: dict) -> None:
    model = ModelVersion.model_validate(r11_document["models"][0])
    metrics = model.evaluation_metrics
    assert metrics is not None
    assert metrics.adjusted_r2_macro is not None
    assert metrics.constraint_violation_rate == pytest.approx(0.0)
    assert metrics.interval_coverage is None, "an unmeasured metric stays null"
    assert EvaluationMetrics.model_validate(metrics.model_dump(mode="json")) == metrics


@pytest.mark.parametrize("field", ("constraint_violation_rate", "interval_coverage"))
@pytest.mark.parametrize("value", (-0.1, 1.1))
def test_evaluation_metric_rates_stay_within_zero_and_one(
    r11_document: dict, field: str, value: float
) -> None:
    payload = dict(r11_document["models"][0]["evaluation_metrics"])
    payload[field] = value
    with pytest.raises(ValidationError):
        EvaluationMetrics.model_validate(payload)


def test_model_version_records_strategy_and_diagnostics(r11_document: dict) -> None:
    model = ModelVersion.model_validate(r11_document["models"][0])
    assert model.update_strategy == UpdateStrategy.FULL_RETRAIN.value
    diagnostics = model.training_diagnostics
    assert diagnostics is not None
    columns = [column for entry in model.feature_schema for column in entry.columns]
    assert diagnostics["n_features"] == len(columns)
    assert diagnostics["degree"] == model.preprocessing_config.polynomial_degree


def test_model_coefficients_raw_terms_shape(r11_document: dict) -> None:
    coefficients = ModelCoefficients.model_validate(
        r11_document["models"][0]["coefficients"]
    )
    assert coefficients.raw_terms
    for entry in coefficients.raw_terms:
        assert isinstance(entry["term"], str) and entry["term"]
        assert isinstance(entry["coefficient"], (int, float))
    with pytest.raises(ValidationError):
        ModelCoefficients.model_validate(
            {
                "intercept": {},
                "terms": [],
                "raw_terms": [{"response_id": VISCOSITY, "coefficient": 1.0}],
                "computed_at": coefficients.computed_at.isoformat().replace("+00:00", "Z"),
            }
        )


def test_raw_terms_replay_the_standardised_model(r11_document: dict) -> None:
    """``raw_terms`` must carry the same model on the original factor scale."""

    model = ModelVersion.model_validate(r11_document["models"][0])
    coefficients = model.coefficients
    assert coefficients is not None and coefficients.raw_terms
    stats = {stat.column: stat for stat in model.feature_stats}
    raw = {(entry["response_id"], entry["term"]): entry["coefficient"] for entry in coefficients.raw_terms}
    probe = {
        column: (stat.mean or 0.0) + (stat.std or 1.0) * 0.37
        for column, stat in stats.items()
    }
    for response_id, intercept in coefficients.intercept.items():
        standardised = intercept + sum(
            term.coefficient
            * (probe[term.term] - stats[term.term].mean)
            / (stats[term.term].std or 1.0)
            for term in coefficients.terms
            if term.response_id == response_id
        )
        raw_scale = raw[(response_id, "intercept")] + sum(
            raw[(response_id, term.term)] * probe[term.term]
            for term in coefficients.terms
            if term.response_id == response_id
        )
        assert raw_scale == pytest.approx(standardised, rel=1e-9, abs=1e-9), response_id


# ---------------------------------------------------------------------------
# 5. Prediction intervals and constraint reporting
# ---------------------------------------------------------------------------


def test_prediction_record_carries_intervals_and_constraint(r11_document: dict) -> None:
    record = PredictionRecord.model_validate(r11_document["predictions"][0])
    assert record.interval_level == pytest.approx(0.95)
    assert record.prediction_interval_lower and record.prediction_interval_upper
    assert set(record.prediction_interval_lower) == set(record.predicted_values)
    for response_id, point in record.predicted_values.items():
        assert record.prediction_interval_lower[response_id] <= point
        assert point <= record.prediction_interval_upper[response_id]
        assert record.confidence_interval_lower[response_id] <= point
        assert point <= record.confidence_interval_upper[response_id]
    assert record.constraint_applied == {
        ORGANIC: "sum_100_proportional",
        INORGANIC: "sum_100_proportional",
    }


def test_group_constraint_fixture_sums_to_one_hundred(r11_document: dict) -> None:
    record = PredictionRecord.model_validate(r11_document["predictions"][0])
    total = record.predicted_values[ORGANIC] + record.predicted_values[INORGANIC]
    assert total == pytest.approx(100.0, abs=1e-9)


def test_prediction_interval_invariants_are_enforced() -> None:
    base = {
        "prediction_id": "prd_00000000000000000011",
        "project_id": PROJECT,
        "model_version_id": "mdl_00000000000000000001",
        "combination_id": "cmb_00000000000000000001",
        "input_values": {},
        "predicted_values": {VISCOSITY: 10.0},
        "predicted_at": "2026-12-15T00:00:00Z",
    }
    PredictionRecord.model_validate(base)

    with pytest.raises(ValidationError):
        PredictionRecord.model_validate({**base, "prediction_interval_lower": {VISCOSITY: 9.0}})
    with pytest.raises(ValidationError):
        PredictionRecord.model_validate(
            {
                **base,
                "prediction_interval_lower": {VISCOSITY: 13.0},
                "prediction_interval_upper": {VISCOSITY: 12.0},
            }
        )
    with pytest.raises(ValidationError):
        PredictionRecord.model_validate(
            {
                **base,
                "prediction_interval_lower": {ORGANIC: 9.0},
                "prediction_interval_upper": {ORGANIC: 11.0},
            }
        )
    with pytest.raises(ValidationError):
        PredictionRecord.model_validate({**base, "interval_level": 1.0})
    with pytest.raises(ValidationError):
        PredictionRecord.model_validate({**base, "constraint_applied": {VISCOSITY: " "}})
    with pytest.raises(ValidationError):
        PredictionRecord.model_validate({**base, "constraint_applied": {ORGANIC: "clip"}})


# ---------------------------------------------------------------------------
# 6. Backward compatibility: an R1.0 payload still parses and gains only nulls
# ---------------------------------------------------------------------------


def _without(payload: dict, keys: tuple[str, ...]) -> dict:
    return {key: value for key, value in payload.items() if key not in keys}


def test_r1_0_models_parse_from_their_r1_0_payload(fixtures_document: dict) -> None:
    for raw in fixtures_document["models"]:
        original: dict = _without(raw, MODEL_R11_KEYS)
        if "coefficients" in original:
            original["coefficients"] = _without(original["coefficients"], COEFFICIENT_R11_KEYS)
        if "evaluation_metrics" in original:
            original["evaluation_metrics"] = _without(original["evaluation_metrics"], METRICS_R11_KEYS)

        model = ModelVersion.model_validate(original)
        assert model.training_diagnostics is None
        assert model.update_strategy is None
        assert model.coefficients is not None
        assert model.coefficients.raw_terms is None

        dumped = model.model_dump(mode="json")
        for key in MODEL_R11_KEYS:
            assert dumped.pop(key) is None, key
        dumped["coefficients"].pop("raw_terms")
        if model.evaluation_metrics is not None:
            for key in METRICS_R11_KEYS:
                assert dumped["evaluation_metrics"].pop(key) is None, key
        assert dumped == original, model.version_label


def test_r1_0_predictions_parse_from_their_r1_0_payload(fixtures_document: dict) -> None:
    for raw in fixtures_document["predictions"]:
        original = _without(raw, PREDICTION_R11_KEYS)
        record = PredictionRecord.model_validate(original)
        for key in PREDICTION_R11_KEYS:
            assert getattr(record, key) is None, key
        dumped = record.model_dump(mode="json")
        for key in PREDICTION_R11_KEYS:
            assert dumped.pop(key) is None, key
        assert dumped == original, record.prediction_id


def test_r1_0_jobs_parse_from_their_r1_0_payload(fixtures_document: dict) -> None:
    for raw in fixtures_document["update_jobs"]:
        original = _without(raw, JOB_R11_KEYS)
        job = UpdateJob.model_validate(original)
        for key in JOB_R11_KEYS:
            assert getattr(job, key) is None, key
        dumped = job.model_dump(mode="json")
        for key in JOB_R11_KEYS:
            assert dumped.pop(key) is None, key
        assert dumped == original, job.job_id


# ---------------------------------------------------------------------------
# 7. OpenAPI documents every addition as optional
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("schema", "field"),
    [
        ("EvaluationMetrics", "adjusted_r2_macro"),
        ("EvaluationMetrics", "constraint_violation_rate"),
        ("EvaluationMetrics", "interval_coverage"),
        ("ModelVersion", "training_diagnostics"),
        ("ModelVersion", "update_strategy"),
        ("ModelCoefficients", "raw_terms"),
        ("PredictionRecord", "prediction_interval_lower"),
        ("PredictionRecord", "prediction_interval_upper"),
        ("PredictionRecord", "confidence_interval_lower"),
        ("PredictionRecord", "confidence_interval_upper"),
        ("PredictionRecord", "interval_level"),
        ("PredictionRecord", "constraint_applied"),
        ("UpdateJob", "idempotency_key"),
        ("UpdateJob", "forgetting_factor"),
        ("UpdateJob", "window_size"),
        ("UpdateJob", "learning_rate"),
        ("UpdateRequest", "idempotency_key"),
        ("UpdateRequest", "forgetting_factor"),
        ("UpdateRequest", "window_size"),
        ("UpdateRequest", "learning_rate"),
    ],
)
def test_openapi_documents_the_addition_as_optional(spec: dict, schema: str, field: str) -> None:
    entry = spec["components"]["schemas"][schema]
    assert field in entry["properties"], f"{schema}.{field} is missing from API_SPEC.json"
    assert field not in (entry.get("required") or []), f"{schema}.{field} must stay optional"


def test_frontend_mirrors_the_additive_fields() -> None:
    mirror = FRONTEND_TYPES.read_text(encoding="utf-8")
    wire = FRONTEND_WIRE.read_text(encoding="utf-8")
    for name in (
        "adjusted_r2_macro",
        "constraint_violation_rate",
        "interval_coverage",
        "training_diagnostics",
        "update_strategy",
    ):
        assert name in mirror, name
    for name in (
        "raw_terms",
        "prediction_interval_lower",
        "prediction_interval_upper",
        "confidence_interval_lower",
        "confidence_interval_upper",
        "interval_level",
        "constraint_applied",
        "idempotency_key",
        "forgetting_factor",
        "window_size",
        "learning_rate",
    ):
        assert name in wire or name in mirror, name


# ---------------------------------------------------------------------------
# 8. Polynomial degree range now matches the engine (Gate B §6 d)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("degree", (0, 3, 4))
def test_degree_outside_one_and_two_is_rejected(degree: int) -> None:
    with pytest.raises(ValidationError):
        PreprocessingRequestInput(polynomial_degree=degree)


@pytest.mark.parametrize("degree", (0, 3, 4))
def test_api_rejects_degrees_outside_one_and_two(client: TestClient, degree: int) -> None:
    response = client.post(
        f"/api/v1/projects/{PROJECT}/models/fit",
        json={
            "algorithm": "ols",
            "response_ids": [VISCOSITY],
            "preprocessing": {"polynomial_degree": degree},
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_openapi_states_the_degree_range(spec: dict) -> None:
    for schema in ("PreprocessingRequestInput", "PreprocessingConfig"):
        degree = spec["components"]["schemas"][schema]["properties"]["polynomial_degree"]
        assert degree["minimum"] == 1
        assert degree["maximum"] == 2
