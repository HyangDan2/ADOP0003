"""Measurement provenance: ACTUAL, PREDICTED and MISSING can never mix."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from backend.core.contracts.dto import MeasurementCreate
from backend.core.contracts.entities import (
    ActualMeasurement,
    Measurement,
    MeasurementValue,
    MissingMeasurement,
    PredictedMeasurement,
)
from backend.core.contracts.enums import DataValueType

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
BASE = dict(
    measurement_id="msr_00000000000000000001",
    project_id="prj_00000000000000000001",
    combination_id="cmb_00000000000000000001",
    response_id="rsp_00000000000000000001",
    timestamp=NOW,
    created_at=NOW,
)


class TestActual:
    def test_requires_value(self) -> None:
        with pytest.raises(ValidationError):
            ActualMeasurement(**BASE)

    def test_rejects_model_reference(self) -> None:
        with pytest.raises(ValidationError):
            ActualMeasurement(
                **BASE,
                value=1.0,
                model_version_id="mdl_00000000000000000001",
            )

    def test_rejects_missing_reason(self) -> None:
        with pytest.raises(ValidationError):
            ActualMeasurement(**BASE, value=1.0, missing_reason="n/a")

    def test_effective_value_uses_repeat_mean(self) -> None:
        entity = ActualMeasurement(**BASE, value=2.0, repeats=[1.0, 2.0, 3.0])
        assert entity.effective_value == pytest.approx(2.0)

    def test_effective_value_without_repeats(self) -> None:
        assert ActualMeasurement(**BASE, value=4.2).effective_value == 4.2


class TestPredicted:
    def test_requires_model_version(self) -> None:
        with pytest.raises(ValidationError):
            PredictedMeasurement(**BASE, value=1.0)

    def test_requires_value(self) -> None:
        with pytest.raises(ValidationError):
            PredictedMeasurement(**BASE, model_version_id="mdl_00000000000000000001")

    def test_rejects_repeats(self) -> None:
        with pytest.raises(ValidationError):
            PredictedMeasurement(
                **BASE,
                value=1.0,
                model_version_id="mdl_00000000000000000001",
                repeats=[1.0],
            )

    def test_does_not_use_repeat_mean(self) -> None:
        entity = PredictedMeasurement(
            **BASE, value=3.0, model_version_id="mdl_00000000000000000001"
        )
        assert entity.effective_value == 3.0


class TestMissing:
    def test_rejects_value(self) -> None:
        with pytest.raises(ValidationError):
            MissingMeasurement(**BASE, value=1.0)

    def test_rejects_model(self) -> None:
        with pytest.raises(ValidationError):
            MissingMeasurement(**BASE, model_version_id="mdl_00000000000000000001")

    def test_accepts_reason(self) -> None:
        entity = MissingMeasurement(**BASE, missing_reason="probe failed")
        assert entity.missing_reason == "probe failed"


class TestDiscriminatedUnion:
    ADAPTER = TypeAdapter(MeasurementValue)

    @staticmethod
    def payload(**overrides) -> dict:  # type: ignore[no-untyped-def]
        data = {
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in BASE.items()
        }
        data.update(overrides)
        return data

    def test_discriminates_by_value_type(self) -> None:
        actual = self.ADAPTER.validate_python(self.payload(value_type="ACTUAL", value=1.5))
        predicted = self.ADAPTER.validate_python(
            self.payload(
                value_type="PREDICTED",
                value=1.5,
                model_version_id="mdl_00000000000000000001",
            )
        )
        missing = self.ADAPTER.validate_python(self.payload(value_type="MISSING"))
        assert isinstance(actual, ActualMeasurement)
        assert isinstance(predicted, PredictedMeasurement)
        assert isinstance(missing, MissingMeasurement)

    def test_round_trip_preserves_type(self) -> None:
        entity = PredictedMeasurement(
            **BASE, value=2.5, model_version_id="mdl_00000000000000000001"
        )
        parsed = self.ADAPTER.validate_python(entity.model_dump(mode="json"))
        assert parsed.value_type is DataValueType.PREDICTED
        assert parsed.model_version_id == "mdl_00000000000000000001"

    def test_base_measurement_also_guards_provenance(self) -> None:
        with pytest.raises(ValidationError):
            Measurement(**BASE, value_type="PREDICTED", value=1.0)


class TestMeasurementCreateDto:
    def test_actual_without_value(self) -> None:
        with pytest.raises(ValidationError):
            MeasurementCreate(response_id="rsp_00000000000000000001")

    def test_actual_with_repeats_only(self) -> None:
        payload = MeasurementCreate(
            response_id="rsp_00000000000000000001", repeats=[1.0, 2.0]
        )
        assert payload.value is None and payload.repeats == [1.0, 2.0]

    def test_predicted_requires_model(self) -> None:
        with pytest.raises(ValidationError):
            MeasurementCreate(
                response_id="rsp_00000000000000000001",
                value_type=DataValueType.PREDICTED,
                value=1.0,
            )

    def test_missing_rejects_value(self) -> None:
        with pytest.raises(ValidationError):
            MeasurementCreate(
                response_id="rsp_00000000000000000001",
                value_type=DataValueType.MISSING,
                value=1.0,
            )
