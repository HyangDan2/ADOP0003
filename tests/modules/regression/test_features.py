"""R01 feature engineering: encodings, polynomial degree, interactions, validation."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError as PydanticValidationError

from backend.core.contracts.dto import PreprocessingRequestInput
from backend.core.contracts.entities import PreprocessingConfig
from backend.core.contracts.enums import AlgorithmName, PreprocessingEncoder
from backend.core.contracts.errors import OutOfDomainError, ValidationError
from backend.modules.regression import RegressionEngine, StaticDatasetSource
from backend.modules.regression.features import (
    FittedPreprocessor,
    FeatureLayout,
    factor_specs,
)

PROJECT = "prj_00000000000000000001"


def _layout(dataset, **config) -> FeatureLayout:
    specs = factor_specs(dataset.bundle.factors)
    settings = {
        "encoder": PreprocessingEncoder.ONE_HOT,
        "missing_policy": "drop",
        "standardize": True,
        "polynomial_degree": 1,
        "include_interactions": False,
        "random_seed": 42,
    }
    settings.update(config)
    return FeatureLayout.build(specs, PreprocessingConfig(**settings))


def _factor_id(dataset, name: str) -> str:
    return dataset.factor_ids[name]


def _row(dataset, **values):
    mapping = {
        _factor_id(dataset, name): value for name, value in values.items()
    }
    return mapping


def test_one_hot_uses_dummy_coding_with_first_level_as_reference(linear_dataset) -> None:
    layout = _layout(linear_dataset)
    cat_columns = [column.name for column in layout.columns if column.factor_id == _factor_id(linear_dataset, "cat")]
    assert cat_columns == ["cat=B", "cat=C"]
    reference = linear_dataset.level_ids["cat"]["A"]
    row = layout.raw_row(
        {
            _factor_id(linear_dataset, "x1"): 5.0,
            _factor_id(linear_dataset, "x2"): 2.0,
            _factor_id(linear_dataset, "cat"): reference,
        }
    )
    assert row.complete
    assert row.values["cat=B"] == 0.0 and row.values["cat=C"] == 0.0


def test_ordinal_encoder_uses_one_numbered_column(linear_dataset) -> None:
    layout = _layout(linear_dataset, encoder=PreprocessingEncoder.ORDINAL)
    cat_columns = [column.name for column in layout.columns if column.factor_id == _factor_id(linear_dataset, "cat")]
    assert cat_columns == ["cat"]
    for index, label in enumerate(("A", "B", "C")):
        row = layout.raw_row(
            {
                _factor_id(linear_dataset, "x1"): 1.0,
                _factor_id(linear_dataset, "x2"): 1.0,
                _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"][label],
            }
        )
        assert row.values["cat"] == float(index)


def test_degree_2_adds_quadratic_terms_only_for_continuous_factors(linear_dataset) -> None:
    layout = _layout(linear_dataset, polynomial_degree=2)
    columns = layout.column_names
    assert "x1^2" in columns and "x2^2" in columns
    assert not any(column.startswith("cat^") for column in columns)
    assert "cat=B" in columns and "cat=C" in columns
    row = layout.raw_row(
        {
            _factor_id(linear_dataset, "x1"): 3.0,
            _factor_id(linear_dataset, "x2"): 4.0,
            _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"],
        }
    )
    assert row.values["x1^2"] == pytest.approx(9.0)
    assert row.values["x2^2"] == pytest.approx(16.0)


def test_interactions_are_pairwise_products_of_continuous_factors(linear_dataset) -> None:
    layout = _layout(linear_dataset, include_interactions=True)
    interactions = [column.name for column in layout.interaction_columns()]
    assert interactions == ["x1*x2"]
    entries = {entry.name: entry.columns for entry in layout.entries}
    assert all("*" not in column for columns in entries.values() for column in columns)
    row = layout.raw_row(
        {
            _factor_id(linear_dataset, "x1"): 2.0,
            _factor_id(linear_dataset, "x2"): 5.0,
            _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"],
        }
    )
    assert row.values["x1*x2"] == pytest.approx(10.0)


def test_unknown_level_is_out_of_domain(linear_dataset) -> None:
    layout = _layout(linear_dataset)
    with pytest.raises(OutOfDomainError) as error:
        layout.strict_row(
            {
                _factor_id(linear_dataset, "x1"): 1.0,
                _factor_id(linear_dataset, "x2"): 1.0,
                _factor_id(linear_dataset, "cat"): "lvl_00000000000000000099",
            },
            where="prediction",
        )
    assert "not a known level" in error.value.message


def test_missing_and_unknown_inputs_are_rejected(linear_dataset) -> None:
    layout = _layout(linear_dataset)
    with pytest.raises(ValidationError, match="missing a value"):
        layout.strict_row({_factor_id(linear_dataset, "x1"): 1.0}, where="prediction")
    with pytest.raises(ValidationError, match="unknown factor ids"):
        layout.strict_row(
            {
                _factor_id(linear_dataset, "x1"): 1.0,
                _factor_id(linear_dataset, "x2"): 1.0,
                _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"],
                "fct_00000000000000000099": 1.0,
            },
            where="prediction",
        )
    with pytest.raises(ValidationError, match="finite number"):
        layout.strict_row(
            {
                _factor_id(linear_dataset, "x1"): math.nan,
                _factor_id(linear_dataset, "x2"): 1.0,
                _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"],
            },
            where="prediction",
        )


def test_missing_policy_drop_excludes_incomplete_rows(linear_dataset) -> None:
    layout = _layout(linear_dataset, missing_policy="drop")
    rows = [
        {_factor_id(linear_dataset, "x1"): 1.0, _factor_id(linear_dataset, "x2"): 1.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"]},
        {_factor_id(linear_dataset, "x1"): 2.0, _factor_id(linear_dataset, "x2"): 2.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["B"]},
        {_factor_id(linear_dataset, "x1"): 3.0, _factor_id(linear_dataset, "x2"): 3.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["C"]},
        {_factor_id(linear_dataset, "x2"): 4.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"]},
    ]
    warnings: list[str] = []
    fitted, usable = FittedPreprocessor.fit(layout, rows, warnings=warnings)
    assert len(usable) == 3
    assert any("결측" in message for message in warnings)
    assert len(fitted.columns) >= 2


def test_missing_policy_imputes_continuous_values_from_training_data(linear_dataset) -> None:
    layout = _layout(linear_dataset, missing_policy="impute_mean")
    rows = [
        {_factor_id(linear_dataset, "x1"): 1.0, _factor_id(linear_dataset, "x2"): 1.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"]},
        {_factor_id(linear_dataset, "x1"): 3.0, _factor_id(linear_dataset, "x2"): 2.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["B"]},
        {_factor_id(linear_dataset, "x1"): 5.0, _factor_id(linear_dataset, "x2"): 3.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["C"]},
        {_factor_id(linear_dataset, "x2"): 4.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"]},
    ]
    fitted, usable = FittedPreprocessor.fit(layout, rows)
    assert usable == [0, 1, 2, 3]
    assert fitted.impute_values["x1"] == pytest.approx(3.0)
    complete = {**rows[3], _factor_id(linear_dataset, "x1"): 3.0}
    design = fitted.transform_rows([complete])
    index = fitted.columns.index("x1")
    assert design[0, index] == pytest.approx(0.0)  # the imputed mean standardizes to zero


def test_missing_categorical_value_is_never_imputed(linear_dataset) -> None:
    layout = _layout(linear_dataset, missing_policy="impute_mean")
    rows = [
        {_factor_id(linear_dataset, "x1"): 1.0, _factor_id(linear_dataset, "x2"): 1.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["A"]},
        {_factor_id(linear_dataset, "x1"): 2.0, _factor_id(linear_dataset, "x2"): 2.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["B"]},
        {_factor_id(linear_dataset, "x1"): 3.0, _factor_id(linear_dataset, "x2"): 3.0,
         _factor_id(linear_dataset, "cat"): linear_dataset.level_ids["cat"]["C"]},
        {_factor_id(linear_dataset, "x1"): 4.0, _factor_id(linear_dataset, "x2"): 4.0},
    ]
    warnings: list[str] = []
    fitted, usable = FittedPreprocessor.fit(layout, rows, warnings=warnings)
    assert usable == [0, 1, 2]
    assert any("범주형 인자 결측" in message for message in warnings)


def test_invalid_training_value_is_an_error(linear_dataset) -> None:
    layout = _layout(linear_dataset)
    rows = [
        {_factor_id(linear_dataset, "x1"): 1.0, _factor_id(linear_dataset, "x2"): 1.0,
         _factor_id(linear_dataset, "cat"): "lvl_00000000000000000099"},
    ]
    with pytest.raises(ValidationError, match="not a known level"):
        FittedPreprocessor.fit(layout, rows)


def test_constant_column_is_dropped_with_a_warning(linear_dataset) -> None:
    layout = _layout(linear_dataset)
    reference = linear_dataset.level_ids["cat"]["A"]
    rows = [
        {_factor_id(linear_dataset, "x1"): float(index), _factor_id(linear_dataset, "x2"): 1.0,
         _factor_id(linear_dataset, "cat"): reference}
        for index in range(4)
    ]
    warnings: list[str] = []
    fitted, _usable = FittedPreprocessor.fit(layout, rows, warnings=warnings)
    assert "cat=B" in fitted.dropped_columns and "cat=C" in fitted.dropped_columns
    assert any("분산이 0" in message for message in warnings)


def test_engine_rejects_degrees_that_are_not_r1_0_features(linear_dataset) -> None:
    dataset = linear_dataset
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle))
    from backend.core.contracts.dto import FitModelRequest

    # R1.1 states the accepted range in the schema (1..2), so a degree 3 request is
    # already refused by the DTO. The engine keeps its own guard for callers that
    # build a payload without validating it; both paths raise ValidationError.
    with pytest.raises(PydanticValidationError, match="polynomial_degree"):
        PreprocessingRequestInput(polynomial_degree=3)
    with pytest.raises(PydanticValidationError, match="polynomial_degree"):
        PreprocessingRequestInput(polynomial_degree=4)

    unvalidated = FitModelRequest.model_construct(
        algorithm=AlgorithmName.OLS,
        response_ids=[dataset.response_ids["viscosity"]],
        snapshot_id=None,
        parent_model_version_id=None,
        test_size=0.2,
        cv_folds=5,
        preprocessing=PreprocessingRequestInput.model_construct(
            encoder=PreprocessingEncoder.ONE_HOT,
            missing_policy="drop",
            standardize=True,
            polynomial_degree=3,
            include_interactions=False,
            random_seed=42,
        ),
        hyperparameters={},
    )
    with pytest.raises(ValidationError, match="polynomial_degree"):
        engine.fit_model(PROJECT, unvalidated)
