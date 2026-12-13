"""Integration: WO-0001 adapter, frozen protocol conformance, committed fixtures."""

from __future__ import annotations

import copy
import inspect
from pathlib import Path

import pytest

from backend.core.contracts.dto import (
    EvaluateModelRequest,
    FitModelRequest,
    ModelDeserializeRequest,
    PredictRequest,
)
from backend.core.contracts.entities import ModelVersion
from backend.core.contracts.errors import SnapshotMismatchError
from backend.core.contracts.protocols import RegressionEngineProtocol
from backend.modules.regression import (
    InMemoryModelRepository,
    RegressionEngine,
    StaticDatasetSource,
)
from backend.modules.regression.dataset import DataEngineDatasetSource

PROJECT = "prj_00000000000000000001"
SNAPSHOT = "snp_00000000000000000001"
RESPONSES = [f"rsp_{index:020d}" for index in range(1, 8)]


def test_engine_satisfies_the_frozen_protocol_exactly(linear_engine) -> None:
    _dataset, engine = linear_engine
    assert isinstance(engine, RegressionEngineProtocol)
    for name, value in inspect.getmembers(RegressionEngineProtocol):
        if name.startswith("_") or not inspect.isfunction(value):
            continue
        implementation = getattr(engine, name)
        proto_params = [
            parameter
            for parameter in inspect.signature(value).parameters.values()
            if parameter.name != "self"
        ]
        impl_params = list(inspect.signature(implementation).parameters)
        assert [parameter.name for parameter in proto_params] == impl_params, name
        for proto_param, impl_param in zip(
            proto_params, inspect.signature(implementation).parameters.values()
        ):
            assert proto_param.kind == impl_param.kind, f"{name}.{proto_param.name} kind"
        assert not inspect.iscoroutinefunction(implementation)


def test_engine_wraps_a_data_engine_automatically(seeded_mock) -> None:
    store, data = seeded_mock
    engine = RegressionEngine(data)
    assert isinstance(engine.source, DataEngineDatasetSource)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=RESPONSES, snapshot_id=SNAPSHOT),
    )
    assert model.snapshot_id == SNAPSHOT
    assert len(model.feature_schema) == 5
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    assert diagnostics["rows"]["complete_formulations"] == 21
    assert diagnostics["rows"]["excluded_formulations"] == 1
    assert diagnostics["split"]["overlap"] == 0
    assert model.evaluation_metrics is not None
    assert model.evaluation_metrics.rmse_macro is not None


def test_fixture_snapshot_training_and_prediction(seeded_mock) -> None:
    store, data = seeded_mock
    engine = RegressionEngine(data)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=RESPONSES, snapshot_id=SNAPSHOT),
    )
    combination = next(
        item for item in store.combinations.values() if item.exclusion_status.value == "included"
    )
    record = engine.predict(
        model.model_version_id, PredictRequest(combination_id=combination.combination_id)
    )
    assert set(record.predicted_values) == set(RESPONSES)
    assert record.model_version_id == model.model_version_id
    result = engine.predict_all(model.model_version_id)
    assert len(result.records) == 23
    report = engine.evaluate_model(model.model_version_id, EvaluateModelRequest())
    assert report.metrics.r2_macro is not None
    assert 0.9 < report.metrics.r2_macro <= 1.0


def test_live_fit_creates_a_snapshot_through_wo_0001(seeded_mock) -> None:
    store, data = seeded_mock
    before = len(store.snapshots)
    engine = RegressionEngine(data)
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[RESPONSES[0]])
    )
    assert model.snapshot_id is not None
    assert len(store.snapshots) == before + 1
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    assert diagnostics["snapshot_id"] == model.snapshot_id


def test_snapshot_payload_hash_mismatch_is_rejected(seeded_mock) -> None:
    store, data = seeded_mock
    tampered = copy.deepcopy(store.snapshot_payloads[SNAPSHOT])
    tampered["measurements"] = tampered["measurements"][:-1]
    store.snapshot_payloads[SNAPSHOT] = tampered
    engine = RegressionEngine(data)
    with pytest.raises(SnapshotMismatchError) as error:
        engine.fit_model(
            PROJECT,
            FitModelRequest(algorithm="ols", response_ids=RESPONSES, snapshot_id=SNAPSHOT),
        )
    assert error.value.code.value == "SNAPSHOT_MISMATCH"


def test_artifact_files_land_in_the_configured_directory(linear_engine) -> None:
    dataset, engine = linear_engine
    model = engine.fit_model(
        PROJECT, FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["viscosity"]])
    )
    path = Path(model.artifact_path)
    assert path.is_file()
    assert path.suffix == ".json"
    assert model.model_version_id in path.name


def test_static_source_loads_snapshot_bundles(linear_dataset) -> None:
    bundle = linear_dataset.bundle
    snapshot_bundle = type(bundle)(
        project_id=bundle.project_id,
        factors=bundle.factors,
        responses=bundle.responses,
        combinations=bundle.combinations,
        measurements=bundle.measurements,
        snapshot_id=SNAPSHOT,
        snapshot_label="frozen copy",
    )
    source = StaticDatasetSource([bundle, snapshot_bundle])
    engine = RegressionEngine(source)
    model = engine.fit_model(
        linear_dataset.bundle.project_id,
        FitModelRequest(
            algorithm="ols",
            response_ids=[linear_dataset.response_ids["viscosity"]],
            snapshot_id=SNAPSHOT,
        ),
    )
    assert model.snapshot_id == SNAPSHOT


def test_engine_replays_a_model_recorded_by_the_reference_mock(
    seeded_mock, fixtures_document
) -> None:
    """A model record produced by another implementation is replayed exactly."""

    _store, data = seeded_mock
    models = [ModelVersion.model_validate(item) for item in fixtures_document["models"]]
    engine = RegressionEngine(data, repository=InMemoryModelRepository(models))
    model_id = "mdl_00000000000000000001"
    combination_prediction = fixtures_document["predictions"][0]
    record = engine.predict(
        model_id,
        PredictRequest(combination_id=combination_prediction["combination_id"]),
    )
    for response_id, value in combination_prediction["predicted_values"].items():
        assert record.predicted_values[response_id] == pytest.approx(
            value, rel=1e-12, abs=1e-12
        )

    adhoc = fixtures_document["predictions"][1]
    record = engine.predict(model_id, PredictRequest(factor_values=adhoc["input_values"]))
    for response_id, value in adhoc["predicted_values"].items():
        assert record.predicted_values[response_id] == pytest.approx(
            value, rel=1e-12, abs=1e-12
        )
    assert record.out_of_domain_warning is not None
    assert record.out_of_domain_warning.is_out_of_domain


def test_foreign_design_artifact_round_trip(seeded_mock, fixtures_document) -> None:
    _store, data = seeded_mock
    models = [ModelVersion.model_validate(item) for item in fixtures_document["models"]]
    engine = RegressionEngine(data, repository=InMemoryModelRepository(models))
    artifact = engine.serialize_model("mdl_00000000000000000001")
    restored = engine.deserialize_model(
        ModelDeserializeRequest(artifact=artifact, project_id=PROJECT)
    )
    assert len(restored.feature_stats) == 9
    prediction = fixtures_document["predictions"][0]
    record = engine.predict(
        restored.model_version_id,
        PredictRequest(combination_id=prediction["combination_id"]),
    )
    for response_id, value in prediction["predicted_values"].items():
        assert record.predicted_values[response_id] == pytest.approx(
            value, rel=1e-12, abs=1e-12
        )
