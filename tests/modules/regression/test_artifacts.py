"""R08 model artifacts: JSON only, checksummed, validated before registration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.contracts.dto import ModelArtifact, ModelDeserializeRequest, FitModelRequest, PredictRequest
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.core.contracts.errors import ValidationError
from backend.modules.regression.artifacts import SERIALIZER_VERSION, canonical_digest

PROJECT = "prj_00000000000000000001"


def _fit(engine, dataset, **kwargs):
    return engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm=kwargs.pop("algorithm", "ols"),
            response_ids=list(dataset.response_ids.values()),
            **kwargs,
        ),
    )


def _artifact_with(artifact, mutate) -> ModelArtifact:
    document = json.loads(json.dumps(artifact.payload))
    mutate(document)
    return ModelArtifact(
        model_version_id=artifact.model_version_id,
        serializer_version=artifact.serializer_version,
        created_at=artifact.created_at,
        checksum=canonical_digest(document),
        payload=document,
    )


def test_artifact_round_trip_preserves_the_model(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset, algorithm="ridge", hyperparameters={"alpha": 3.0})
    artifact = engine.serialize_model(model.model_version_id)
    assert artifact.format == "json"
    assert artifact.serializer_version == SERIALIZER_VERSION
    assert len(artifact.checksum) == 64
    assert artifact.payload["trust"]["external_serialization"] is False
    stored = Path(model.artifact_path)
    assert stored.is_file()

    restored = engine.deserialize_model(
        ModelDeserializeRequest(
            artifact=artifact, project_id=PROJECT, version_label="v9"
        )
    )
    assert restored.model_version_id != model.model_version_id
    assert restored.status is ModelLifecycleStatus.CANDIDATE
    assert restored.parent_model_version_id == model.model_version_id
    assert restored.version_label == "v9"
    assert restored.feature_stats == model.feature_stats
    assert restored.preprocessing_config == model.preprocessing_config
    assert restored.degree_comparison == model.degree_comparison
    assert [term.coefficient for term in restored.coefficients.terms] == [
        term.coefficient for term in model.coefficients.terms
    ]
    combination = dataset.bundle.combinations[0]
    original = engine.predict(model.model_version_id, PredictRequest(combination_id=combination.combination_id))
    copy = engine.predict(restored.model_version_id, PredictRequest(combination_id=combination.combination_id))
    assert copy.predicted_values == original.predicted_values
    page = engine.list_models(PROJECT)
    assert page.total == 2


def test_tampered_payload_fails_the_checksum(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)
    document = json.loads(json.dumps(artifact.payload))
    document["model"]["coefficients"]["intercept"] = {
        key: value + 1.0 for key, value in document["model"]["coefficients"]["intercept"].items()
    }
    forged = artifact.model_copy(update={"payload": document})
    with pytest.raises(ValidationError, match="checksum"):
        engine.deserialize_model(ModelDeserializeRequest(artifact=forged, project_id=PROJECT))


def test_unknown_serializer_version_is_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)
    forged = artifact.model_copy(update={"serializer_version": "pickle/0"})
    with pytest.raises(ValidationError, match="serializer version"):
        engine.deserialize_model(ModelDeserializeRequest(artifact=forged, project_id=PROJECT))


def test_artifact_for_another_project_is_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)
    with pytest.raises(ValidationError, match="another project"):
        engine.deserialize_model(
            ModelDeserializeRequest(
                artifact=artifact, project_id="prj_00000000000000000002"
            )
        )


def test_unknown_fields_in_the_model_record_are_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)

    def mutate(document):
        document["model"]["evil"] = "payload"

    forged = _artifact_with(artifact, mutate)
    with pytest.raises(ValidationError, match="not a valid ModelVersion"):
        engine.deserialize_model(ModelDeserializeRequest(artifact=forged, project_id=PROJECT))


def test_inconsistent_design_columns_are_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)

    def mutate(document):
        document["dropped_columns"] = []
        document["design_columns"] = list(document["design_columns"]) + ["x1^2"]

    forged = _artifact_with(artifact, mutate)
    with pytest.raises(ValidationError, match="do not match"):
        engine.deserialize_model(ModelDeserializeRequest(artifact=forged, project_id=PROJECT))


def test_duplicate_version_label_is_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)
    with pytest.raises(ValidationError, match="already exists"):
        engine.deserialize_model(
            ModelDeserializeRequest(artifact=artifact, project_id=PROJECT, version_label="v1")
        )


def test_artifact_with_an_undecodable_design_is_refused(linear_engine) -> None:
    dataset, engine = linear_engine
    model = _fit(engine, dataset)
    artifact = engine.serialize_model(model.model_version_id)

    def mutate(document):
        document["model"]["feature_schema"] = [
            entry for entry in document["model"]["feature_schema"] if entry["name"] != "cat"
        ]

    forged = _artifact_with(artifact, mutate)
    with pytest.raises(ValidationError, match="feature schema"):
        engine.deserialize_model(ModelDeserializeRequest(artifact=forged, project_id=PROJECT))
