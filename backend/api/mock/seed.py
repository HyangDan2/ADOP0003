"""Load the committed synthetic fixtures into a fresh store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.core.contracts.entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    Measurement,
    ModelVersion,
    PredictionRecord,
    Project,
    Response,
    UpdateJob,
)
from backend.core.contracts.enums import DataValueType

from .store import Store

DEFAULT_FIXTURES = (
    Path(__file__).resolve().parents[3] / "samples" / "mock_fixtures" / "fixtures.json"
)


def seed_store(store: Store, fixtures_path: Path | str = DEFAULT_FIXTURES) -> bool:
    """Populate ``store`` from fixtures. Returns False when no fixture file exists."""
    path = Path(fixtures_path)
    if not path.is_file():
        return False
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

    project = Project.model_validate(document["project"])
    factors = [Factor.model_validate(item) for item in document["factors"]]
    responses = [Response.model_validate(item) for item in document["responses"]]
    combinations = [Combination.model_validate(item) for item in document["combinations"]]
    measurements = [Measurement.model_validate(item) for item in document["measurements"]]
    snapshots = [DatasetSnapshot.model_validate(item) for item in document["snapshots"]]
    models = [ModelVersion.model_validate(item) for item in document["models"]]
    predictions = [PredictionRecord.model_validate(item) for item in document["predictions"]]
    jobs = [UpdateJob.model_validate(item) for item in document["update_jobs"]]

    with store.lock:
        store.projects[project.project_id] = project
        for factor in factors:
            store.factors[factor.factor_id] = factor
        for response in responses:
            store.responses[response.response_id] = response
        for combination in combinations:
            store.combinations[combination.combination_id] = combination
        for measurement in measurements:
            store.measurements[measurement.measurement_id] = measurement
        for snapshot in snapshots:
            store.snapshots[snapshot.snapshot_id] = snapshot
            store.snapshot_payloads[snapshot.snapshot_id] = {
                "project": project.model_dump(mode="json"),
                "factors": [factor.model_dump(mode="json") for factor in factors],
                "responses": [response.model_dump(mode="json") for response in responses],
                "combinations": [
                    combination.model_dump(mode="json") for combination in combinations
                ],
                "measurements": [
                    measurement.model_dump(mode="json")
                    for measurement in measurements
                    if measurement.value_type is not DataValueType.PREDICTED
                ],
            }
        for model in models:
            store.models[model.model_version_id] = model
        for prediction in predictions:
            store.predictions[prediction.prediction_id] = prediction
        for job in jobs:
            store.jobs[job.job_id] = job
        active = document.get("active_model_version_id")
        if active:
            store.active_models[project.project_id] = active
        store.seeded = True
    return True
