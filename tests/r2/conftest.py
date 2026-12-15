"""R2 test configuration.

The R2 product keeps its data in SQLite files under ``R2_DATA_DIR`` (default
``<repo>/var/r2``) because a restart must keep what the user did. Tests must not
write there — they get a throw-away data directory and, in ``test_api.py``, a fresh
demo database per test.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _no_repo_database(tmp_path, monkeypatch) -> None:
    """Point the default data directory at a temp dir for every test.

    A test that wants a specific database passes ``data_dir``/``storage_paths``
    explicitly; this guard only makes sure no test can fall back to the developer's
    real ``var/r2`` database.
    """
    monkeypatch.setenv("R2_DATA_DIR", str(tmp_path / "r2-data"))
    monkeypatch.delenv("R2_DEMO_RESET", raising=False)
    monkeypatch.delenv("R2_DATASET", raising=False)
    yield


@pytest.fixture()
def data_dir(tmp_path) -> str:
    """A data directory owned by one test (demo and ops live under it)."""
    path = tmp_path / "r2-data"
    path.mkdir(parents=True, exist_ok=True)
    os.environ["R2_DATA_DIR"] = str(path)
    return str(path)
