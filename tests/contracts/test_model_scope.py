"""R1.0 model scope — linear family only.

``ADOP0003-PO-GATE-A-CLARIFY-001`` fixes the R1.0 model basis to WO-0002 R02
(OLS/multiple linear regression, Ridge, Lasso) and removes ``random_forest`` and
``gradient_boosting`` from every public surface: DTO/enum, OpenAPI, frontend mirror
and API validation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.core.contracts.dto import FitModelRequest
from backend.core.contracts.enums import AlgorithmName

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "docs" / "architecture" / "API_SPEC.json"
FRONTEND_TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"

PROJECT = "prj_00000000000000000001"
MODEL_V1 = "mdl_00000000000000000001"
VISCOSITY = "rsp_00000000000000000001"

R1_0_ALGORITHMS = {"ols", "ridge", "lasso", "elastic_net", "polynomial"}
TREE_ENSEMBLES = ("random_forest", "gradient_boosting")


def test_algorithm_enum_matches_r1_0_scope() -> None:
    values = {member.value for member in AlgorithmName}
    assert values == R1_0_ALGORITHMS
    for name in TREE_ENSEMBLES:
        assert name not in values


def test_openapi_algorithm_enum_matches_r1_0_scope() -> None:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    enum = spec["components"]["schemas"]["AlgorithmName"]["enum"]
    assert sorted(enum) == sorted(R1_0_ALGORITHMS)
    serialized = json.dumps(spec)
    for name in TREE_ENSEMBLES:
        assert name not in serialized


def test_frontend_mirror_matches_r1_0_scope() -> None:
    text = FRONTEND_TYPES.read_text(encoding="utf-8")
    for name in R1_0_ALGORITHMS:
        assert f"'{name}'" in text, name
    for name in TREE_ENSEMBLES:
        assert name not in text, name


@pytest.mark.parametrize("algorithm", TREE_ENSEMBLES)
def test_fit_request_rejects_tree_ensembles(algorithm: str) -> None:
    with pytest.raises(ValidationError):
        FitModelRequest(algorithm=algorithm, response_ids=[VISCOSITY])


@pytest.mark.parametrize("algorithm", TREE_ENSEMBLES)
def test_api_rejects_tree_ensembles(client: TestClient, algorithm: str) -> None:
    response = client.post(
        f"/api/v1/projects/{PROJECT}/models/fit",
        json={"algorithm": algorithm, "response_ids": [VISCOSITY]},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"


def test_api_impurity_importance_is_422(client: TestClient) -> None:
    """Impurity importance is tree-only, and R1.0 has no tree model."""

    response = client.get(f"/api/v1/models/{MODEL_V1}/feature-importance?method=impurity")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert "tree-based model" in body["message"]
