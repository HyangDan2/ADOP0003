"""Shared pytest fixtures for contract verification."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "samples" / "mock_fixtures" / "fixtures.json"
API_SPEC = ROOT / "docs" / "architecture" / "API_SPEC.json"


@pytest.fixture(scope="session", autouse=True)
def artifact_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Keep model artifacts out of the working tree during tests."""
    directory = tmp_path_factory.mktemp("amre-artifacts")
    os.environ["AMRE_ARTIFACT_DIR"] = str(directory)
    return directory


@pytest.fixture()
def store():  # type: ignore[no-untyped-def]
    from backend.api.mock.store import Store

    return Store()


@pytest.fixture()
def data_engine(store):  # type: ignore[no-untyped-def]
    from backend.api.mock.data_engine import InMemoryDataEngine

    return InMemoryDataEngine(store)


@pytest.fixture()
def regression_engine(store, data_engine):  # type: ignore[no-untyped-def]
    from backend.api.mock.regression_engine import MockRegressionEngine

    return MockRegressionEngine(store, data_engine)


@pytest.fixture()
def adaptive_engine(store, data_engine, regression_engine):  # type: ignore[no-untyped-def]
    from backend.api.mock.adaptive_engine import MockAdaptiveEngine

    return MockAdaptiveEngine(store, data_engine, regression_engine)


@pytest.fixture()
def seeded_store(store):  # type: ignore[no-untyped-def]
    from backend.api.mock.seed import seed_store

    assert seed_store(store, FIXTURES), "fixtures.json is missing"
    return store


@pytest.fixture()
def seeded_engines(seeded_store):  # type: ignore[no-untyped-def]
    from backend.api.mock.adaptive_engine import MockAdaptiveEngine
    from backend.api.mock.data_engine import InMemoryDataEngine
    from backend.api.mock.regression_engine import MockRegressionEngine

    data = InMemoryDataEngine(seeded_store)
    regression = MockRegressionEngine(seeded_store, data)
    adaptive = MockAdaptiveEngine(seeded_store, data, regression)
    return data, regression, adaptive


@pytest.fixture()
def app():  # type: ignore[no-untyped-def]
    from backend.api.main import create_app

    return create_app(seed=True)


@pytest.fixture()
def client(app):  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="session")
def fixtures_document() -> dict:
    import json

    return json.loads(FIXTURES.read_text(encoding="utf-8"))
