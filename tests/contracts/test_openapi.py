"""OpenAPI 3.1 contract: completeness, determinism and closed-network guarantees."""

from __future__ import annotations

import json
from pathlib import Path

from backend.api.main import create_app
from backend.core.contracts.version import (
    API_PREFIX,
    CONTRACT_VERSION,
    OPENAPI_VERSION,
    SCHEMA_VERSION,
)

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "docs" / "architecture" / "API_SPEC.json"

REQUIRED_OPERATIONS = {
    "meta_get",
    "health_get",
    "projects_create",
    "projects_list",
    "projects_get",
    "projects_get_detail",
    "projects_update",
    "projects_delete",
    "factors_create",
    "factors_list",
    "factors_update",
    "factors_delete",
    "responses_create",
    "responses_list",
    "responses_update",
    "responses_delete",
    "combinations_generate",
    "combinations_query",
    "combinations_get",
    "combinations_update",
    "combinations_bulk_update",
    "combinations_delete",
    "measurements_create",
    "measurements_bulk_create",
    "measurements_query",
    "measurements_update",
    "measurements_delete",
    "dataset_import",
    "dataset_export",
    "dataset_validate",
    "snapshots_create",
    "snapshots_list",
    "snapshots_get",
    "snapshots_restore",
    "models_fit",
    "models_list",
    "models_get",
    "models_predict",
    "models_batch_predict",
    "models_evaluate",
    "models_get_coefficients",
    "models_get_feature_importance",
    "models_serialize",
    "models_deserialize",
    "predictions_get",
    "predictions_validate",
    "adaptive_request_update",
    "adaptive_update_history",
    "adaptive_job_status",
    "adaptive_train_candidate",
    "adaptive_compare_models",
    "adaptive_weight_delta",
    "adaptive_combination_impact",
    "adaptive_validate_candidate",
    "adaptive_promote_model",
    "adaptive_reject_model",
    "adaptive_rollback_model",
}


def generated_spec() -> dict:
    return create_app(seed=False).openapi()


def render(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def operations(spec: dict) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            operation_id = operation.get("operationId")
            assert operation_id, f"{method.upper()} {path} has no operationId"
            found[operation_id] = (method.upper(), path)
    return found


def test_spec_file_exists() -> None:
    assert SPEC_PATH.is_file(), "docs/architecture/API_SPEC.json is missing"


def test_spec_is_openapi_3_1() -> None:
    spec = generated_spec()
    assert spec["openapi"] == OPENAPI_VERSION == "3.1.0"
    assert spec["info"]["version"] == SCHEMA_VERSION


def test_spec_file_matches_generated_contract() -> None:
    spec = generated_spec()
    on_disk = SPEC_PATH.read_text(encoding="utf-8")
    assert render(spec) == on_disk, (
        "API_SPEC.json is stale — run python3 scripts/export_openapi.py"
    )


def test_every_required_operation_exists() -> None:
    found = operations(generated_spec())
    missing = REQUIRED_OPERATIONS - set(found)
    assert not missing, f"missing operations: {sorted(missing)}"
    assert len(found) == len(REQUIRED_OPERATIONS)


def test_operation_ids_are_unique() -> None:
    found = operations(generated_spec())
    assert len(found) == len(REQUIRED_OPERATIONS)


def test_all_paths_live_under_api_prefix() -> None:
    for path in generated_spec()["paths"]:
        assert path.startswith(API_PREFIX), path


def test_error_envelope_is_documented_on_mutations() -> None:
    spec = generated_spec()
    for operation_id, (method, path) in operations(spec).items():
        responses = spec["paths"][path][method.lower()]["responses"]
        assert "422" in responses, f"{operation_id} has no 422 response"
        schema = responses["422"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ErrorResponse"}, operation_id


def test_no_external_references_or_servers() -> None:
    spec = generated_spec()
    for server in spec.get("servers", []):
        assert not server["url"].startswith("http"), "servers must stay same-origin"
    serialized = json.dumps(spec)
    assert "http://" not in serialized
    assert "https://" not in serialized

    def walk(node) -> None:  # type: ignore[no-untyped-def]
        if isinstance(node, dict):
            ref = node.get("$ref")
            if ref is not None:
                assert ref.startswith("#/"), f"external $ref: {ref}"
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(spec)


def test_contract_version_is_pinned() -> None:
    spec = generated_spec()
    assert CONTRACT_VERSION == "R1.0"
    description = spec["info"]["description"]
    assert "offline-first" in description
    assert CONTRACT_VERSION in description or "R1.0" in description


def test_no_llm_or_network_dependencies_in_backend_sources() -> None:
    backend = ROOT / "backend"
    forbidden = ("import requests", "import httpx", "from openai", "import openai", "google.generativeai")
    for path in backend.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{path} contains {token!r}"
