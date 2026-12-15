"""Fixtures for the R2 Gate B pricing tests (policy, evidence, recalculation)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from r2.backend.api.app import create_app

from tests.r2.r2_helpers import Synthetic


@pytest.fixture()
def synthetic() -> Synthetic:
    return Synthetic()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture()
def engine(client: TestClient):
    return client.app.state.engine
