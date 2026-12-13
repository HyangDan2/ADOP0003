"""Fixtures for the Gate B end-to-end integration suite.

Every test runs ``create_app()`` exactly as the product does, against real engines:
SQLite data file, durable model registry, adaptive state document and artifact
directory, all under ``tmp_path``. No mock engine and no fixture document is used.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AMRE_DATA_DB", str(tmp_path / "amre.sqlite3"))
    monkeypatch.setenv("AMRE_ADAPTIVE_STATE", str(tmp_path / "adaptive" / "state.json"))
    monkeypatch.setenv("AMRE_MODEL_REGISTRY", str(tmp_path / "models" / "registry.json"))
    monkeypatch.setenv("AMRE_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.delenv("AMRE_PROMOTION_POLICY", raising=False)
    monkeypatch.delenv("AMRE_SEED", raising=False)
    return tmp_path


def build_client(seed: bool = True) -> tuple[TestClient, object]:
    from backend.api.main import create_app

    app = create_app(seed=seed)
    return TestClient(app, raise_server_exceptions=False), app


@pytest.fixture()
def api(workspace: Path):
    client, app = build_client(seed=True)
    try:
        yield client, app
    finally:
        app.state.engines.close()


@pytest.fixture()
def empty_api(workspace: Path):
    client, app = build_client(seed=False)
    try:
        yield client, app
    finally:
        app.state.engines.close()
