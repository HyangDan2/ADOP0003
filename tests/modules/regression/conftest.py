"""Fixtures and synthetic datasets shared by the WO-0002 implementation tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.contracts.entities import Measurement
from backend.core.contracts.ids import new_id
from backend.modules.regression import (
    CategoricalFactor,
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"
ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "samples" / "mock_fixtures" / "fixtures.json"


def linear_project(*, noise: float = 0.0, repeats: int = 1, seed: int = 7, **kwargs):
    """Noise-free truth: y1 = 10 + 2*x1 - 1.5*x2 + 3*[cat=B], y2 = 5 - 0.5*x1 + 4*[cat=C]."""

    return build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 10.0, steps=3),
            ContinuousFactor("x2", 0.0, 5.0, steps=3),
            CategoricalFactor("cat", ("A", "B", "C")),
        ],
        responses=[
            SyntheticResponse(
                "viscosity",
                lambda values: 10.0
                + 2.0 * values["x1"]
                - 1.5 * values["x2"]
                + 3.0 * (values["cat"] == "B"),
                noise=noise,
                repeats=repeats,
            ),
            SyntheticResponse(
                "haze",
                lambda values: 5.0 - 0.5 * values["x1"] + 4.0 * (values["cat"] == "C"),
                noise=noise,
                repeats=repeats,
            ),
        ],
        seed=seed,
        **kwargs,
    )


@pytest.fixture()
def linear_dataset():
    return linear_project()


@pytest.fixture()
def linear_engine(linear_dataset):
    return linear_dataset, RegressionEngine(StaticDatasetSource(linear_dataset.bundle))


@pytest.fixture()
def seeded_mock():
    """WO-0001 mock data engine seeded from the committed fixtures."""

    from backend.api.mock.data_engine import InMemoryDataEngine
    from backend.api.mock.seed import seed_store
    from backend.api.mock.store import Store

    store = Store()
    assert seed_store(store, FIXTURES)
    return store, InMemoryDataEngine(store)


@pytest.fixture()
def fixtures_document() -> dict:
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


def duplicate_measurements(bundle):
    """Copy every ACTUAL measurement as a second record (repeated measurement rows)."""

    copies = [
        Measurement.model_validate(
            {
                **measurement.model_dump(mode="json"),
                "measurement_id": new_id("msr"),
                "value": measurement.value,
            }
        )
        for measurement in bundle.measurements
    ]
    return type(bundle)(
        project_id=bundle.project_id,
        factors=bundle.factors,
        responses=bundle.responses,
        combinations=bundle.combinations,
        measurements=bundle.measurements + tuple(copies),
        snapshot_id=bundle.snapshot_id,
        snapshot_label=bundle.snapshot_label,
    )
