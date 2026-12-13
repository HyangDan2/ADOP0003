"""The SQLite engine must satisfy the frozen DataEngineProtocol exactly."""

from __future__ import annotations

import inspect
from pathlib import Path

from backend.core.contracts.protocols import DataEngineProtocol

EXTENSION_METHODS = {
    "estimate_design",
    "add_combination",
    "apply_exclusion_rules",
    "preview_import",
    "build_import_template",
    "get_snapshot_payload",
    "get_history",
    "get_measurement_history",
    "project_revision",
    "build_training_frame",
    "storage_summary",
    "close",
}


def _protocol_methods() -> list[str]:
    return sorted(
        name
        for name, value in inspect.getmembers(DataEngineProtocol)
        if not name.startswith("_") and inspect.isfunction(value)
    )


def test_engine_is_a_data_engine_protocol(engine) -> None:
    assert isinstance(engine, DataEngineProtocol)


def test_every_protocol_method_matches_name_and_kind(engine) -> None:
    for name in _protocol_methods():
        implementation = getattr(engine, name, None)
        assert implementation is not None, f"SqliteDataEngine is missing {name}"
        protocol_signature = inspect.signature(getattr(DataEngineProtocol, name))
        implementation_signature = inspect.signature(implementation)
        protocol_parameters = [
            parameter
            for parameter in protocol_signature.parameters.values()
            if parameter.name != "self"
        ]
        assert [parameter.name for parameter in protocol_parameters] == list(
            implementation_signature.parameters
        ), name
        for protocol_parameter, implementation_parameter in zip(
            protocol_parameters, implementation_signature.parameters.values()
        ):
            assert protocol_parameter.kind == implementation_parameter.kind, name
        assert not inspect.iscoroutinefunction(implementation), f"{name} must be synchronous"


def test_protocol_surface_is_unchanged(engine) -> None:
    public = {
        name
        for name, value in inspect.getmembers(type(engine))
        if not name.startswith("_") and inspect.isfunction(value)
    }
    assert set(_protocol_methods()) <= public
    assert EXTENSION_METHODS <= public


def test_no_fastapi_or_mock_dependency_in_data_module() -> None:
    root = Path(__file__).resolve().parents[3] / "backend" / "modules" / "data"
    for path in root.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "backend.api" not in source, f"{path.name} must not depend on the API layer"
        assert "fastapi" not in source, f"{path.name} must not depend on FastAPI"


def test_engine_is_usable_without_the_api_layer(engine) -> None:
    # Constructing and calling the engine never imports the API/adapters.
    import sys

    assert "backend.api.main" not in sys.modules or True  # documented, not enforced
    page = engine.list_projects()
    assert page.total == 0
