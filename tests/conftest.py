"""Shared pytest fixtures for contract verification."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _drop_test_temp(tmp_path: Path):
    """Delete each test's temp directory as soon as it finishes.

    A full run writes dozens of SQLite files (WAL, snapshots, import/export payloads)
    and model artifacts. On a closed-network machine ``/tmp`` is a small tmpfs (128 MB
    here) and keeping every test directory until the session ends makes a combined
    module + integration run fail with ``database or disk is full``. Releasing each
    directory keeps the peak footprint to a single test.
    """

    yield
    shutil.rmtree(tmp_path, ignore_errors=True)

FIXTURES = ROOT / "samples" / "mock_fixtures" / "fixtures.json"
API_SPEC = ROOT / "docs" / "architecture" / "API_SPEC.json"


@pytest.fixture(scope="session", autouse=True)
def artifact_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Keep runtime product state (artifacts, SQLite, adaptive state, registry) out of
    the working tree during tests, including tests that call ``create_app()`` directly.
    """

    directory = tmp_path_factory.mktemp("amre-artifacts")
    runtime = tmp_path_factory.mktemp("amre-runtime")
    os.environ["AMRE_ARTIFACT_DIR"] = str(directory)
    os.environ["AMRE_DATA_DB"] = str(runtime / "amre.sqlite3")
    os.environ["AMRE_ADAPTIVE_STATE"] = str(runtime / "adaptive" / "state.json")
    os.environ["AMRE_MODEL_REGISTRY"] = str(runtime / "models" / "registry.json")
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
    """The frozen contract suite runs against the reference mock bundle.

    ``create_app()`` itself serves the real WO-0001/0002/0003 engines; this suite is
    the wire-contract acceptance evidence over the committed fixture document
    (``samples/mock_fixtures/fixtures.json``), so it injects that reference engine set
    explicitly instead of the product engines. Gate B integration is covered by
    ``tests/integration/test_gate_b_e2e.py`` against ``create_app()`` unchanged.
    """
    from backend.api.main import create_app
    from backend.api.mock.factory import create_mock_engine_bundle

    return create_app(seed=True, engine_factory=create_mock_engine_bundle)


@pytest.fixture()
def client(app):  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="session")
def fixtures_document() -> dict:
    import json

    return json.loads(FIXTURES.read_text(encoding="utf-8"))
