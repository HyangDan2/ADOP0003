"""WO-0003 boundaries: protocol conformance and module independence."""

from __future__ import annotations

import inspect
from pathlib import Path

from backend.core.contracts.protocols import AdaptiveEngineProtocol
from backend.modules.adaptive import AdaptiveLearningEngine

MODULE_DIR = Path(__file__).resolve().parents[3] / "backend" / "modules" / "adaptive"


def _public_methods(protocol: type) -> list[str]:
    return sorted(
        name
        for name, value in inspect.getmembers(protocol)
        if not name.startswith("_") and inspect.isfunction(value)
    )


def test_engine_satisfies_the_frozen_protocol(engine: AdaptiveLearningEngine) -> None:
    assert isinstance(engine, AdaptiveEngineProtocol)
    for name in _public_methods(AdaptiveEngineProtocol):
        implementation = getattr(engine, name)
        protocol_signature = inspect.signature(getattr(AdaptiveEngineProtocol, name))
        implementation_signature = inspect.signature(implementation)
        protocol_parameters = [
            parameter
            for parameter in protocol_signature.parameters.values()
            if parameter.name != "self"
        ]
        assert [item.name for item in protocol_parameters] == list(
            implementation_signature.parameters
        ), f"{name} parameter names differ"
        for expected, actual in zip(
            protocol_parameters, implementation_signature.parameters.values()
        ):
            assert expected.kind == actual.kind, f"{name}.{expected.name} kind differs"
        assert not inspect.iscoroutinefunction(implementation), f"{name} must be synchronous"


def test_protocol_method_count() -> None:
    methods = _public_methods(AdaptiveEngineProtocol)
    assert methods == sorted(
        [
            "analyze_combination_impact",
            "analyze_weight_delta",
            "compare_models",
            "get_active_model",
            "get_job_status",
            "get_update_history",
            "promote_model",
            "reject_model",
            "request_update",
            "rollback_model",
            "train_candidate",
            "validate_candidate",
        ]
    )


def test_module_imports_only_the_contracts_package() -> None:
    """WO-0003 must not import another module, the API layer or the mock engines."""

    forbidden = (
        "backend.api",
        "backend.modules.data",
        "backend.modules.regression",
        "frontend",
    )
    offenders: dict[str, list[str]] = {}
    for path in sorted(MODULE_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        hits = [token for token in forbidden if f"import {token}" in text or f"from {token}" in text]
        if hits:
            offenders[path.name] = hits
    assert not offenders, f"forbidden imports: {offenders}"


def test_module_uses_no_network_or_external_state() -> None:
    forbidden = (
        "import requests",
        "import httpx",
        "urllib.request",
        "import socket",
        "import subprocess",
    )
    offenders: dict[str, list[str]] = {}
    for path in sorted(MODULE_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        hits = [token for token in forbidden if token in text]
        if hits:
            offenders[path.name] = hits
    assert not offenders, f"external calls are not allowed in a closed-network build: {offenders}"


def test_engine_module_import_is_side_effect_free() -> None:
    import importlib

    module = importlib.import_module("backend.modules.adaptive.engine")
    assert module.AdaptiveLearningEngine is AdaptiveLearningEngine
