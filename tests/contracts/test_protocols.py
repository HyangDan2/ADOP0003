"""Protocol conformance: the mock engines must match the frozen seams exactly."""

from __future__ import annotations

import inspect

from backend.core.contracts.protocols import (
    AdaptiveEngineProtocol,
    DataEngineProtocol,
    RegressionEngineProtocol,
)


def _public_methods(protocol: type) -> list[str]:
    return sorted(
        name
        for name, value in inspect.getmembers(protocol)
        if not name.startswith("_") and inspect.isfunction(value)
    )


def _compare(protocol: type, implementation: object) -> None:
    assert isinstance(implementation, protocol)
    for name in _public_methods(protocol):
        impl = getattr(implementation, name, None)
        assert impl is not None, f"{type(implementation).__name__} is missing {name}"
        proto_sig = inspect.signature(getattr(protocol, name))
        impl_sig = inspect.signature(impl)
        proto_params = [
            parameter for parameter in proto_sig.parameters.values() if parameter.name != "self"
        ]
        assert [p.name for p in proto_params] == list(impl_sig.parameters), (
            f"{name} parameter names differ: {[p.name for p in proto_params]} != "
            f"{list(impl_sig.parameters)}"
        )
        for proto_param, impl_param in zip(proto_params, impl_sig.parameters.values()):
            assert proto_param.kind == impl_param.kind, (
                f"{name}.{proto_param.name} kind differs"
            )
        assert not inspect.iscoroutinefunction(impl), f"{name} must be synchronous"


def test_data_engine_conformance(seeded_engines) -> None:  # type: ignore[no-untyped-def]
    data, _, _ = seeded_engines
    _compare(DataEngineProtocol, data)


def test_regression_engine_conformance(seeded_engines) -> None:  # type: ignore[no-untyped-def]
    _, regression, _ = seeded_engines
    _compare(RegressionEngineProtocol, regression)


def test_adaptive_engine_conformance(seeded_engines) -> None:  # type: ignore[no-untyped-def]
    _, _, adaptive = seeded_engines
    _compare(AdaptiveEngineProtocol, adaptive)


def test_protocol_surface_is_frozen() -> None:
    assert _public_methods(DataEngineProtocol) == sorted(
        [
            "bulk_update_combinations",
            "create_project",
            "create_snapshot",
            "define_factor",
            "define_response",
            "delete_combination",
            "delete_factor",
            "delete_measurement",
            "delete_project",
            "delete_response",
            "export_dataset",
            "generate_combinations",
            "get_combination",
            "get_project",
            "get_project_detail",
            "get_snapshot",
            "import_dataset",
            "list_factors",
            "list_projects",
            "list_responses",
            "list_snapshots",
            "query_combinations",
            "query_measurements",
            "register_measurement",
            "register_measurements",
            "restore_snapshot",
            "update_combination",
            "update_factor",
            "update_measurement",
            "update_project",
            "update_response",
            "validate_dataset",
        ]
    )
    assert _public_methods(RegressionEngineProtocol) == sorted(
        [
            "batch_predict",
            "deserialize_model",
            "evaluate_model",
            "fit_model",
            "get_coefficients",
            "get_feature_importance",
            "get_model",
            "get_prediction",
            "list_models",
            "predict",
            "serialize_model",
            "validate_prediction",
        ]
    )
    assert _public_methods(AdaptiveEngineProtocol) == sorted(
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


def test_routers_do_not_import_concrete_engines() -> None:
    from pathlib import Path

    router_dir = Path(__file__).resolve().parents[2] / "backend" / "api" / "routers"
    for path in router_dir.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "backend.api.mock" not in source, f"{path.name} imports the mock directly"
        for concrete in ("InMemoryDataEngine", "MockRegressionEngine", "MockAdaptiveEngine"):
            assert concrete not in source, f"{path.name} references {concrete}"
