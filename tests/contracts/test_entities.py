"""Entity contract: schema shape, constraint semantics and identity."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from backend.core.contracts.entities import (
    Combination,
    Factor,
    FactorLevel,
    NumericRange,
    Project,
    Response,
)
from backend.core.contracts.enums import ConstraintType, ExclusionStatus, FactorType
from backend.core.contracts.ids import combination_id, content_hash, is_valid_id, new_id

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make_project() -> Project:
    return Project(
        project_id="prj_00000000000000000001",
        name="contract test",
        created_at=NOW,
        updated_at=NOW,
    )


def continuous_factor(**overrides):  # type: ignore[no-untyped-def]
    data = dict(
        factor_id="fct_00000000000000000001",
        project_id="prj_00000000000000000001",
        name="resin",
        display_name="Resin",
        factor_type=FactorType.CONTINUOUS,
        range=NumericRange(min=10, max=40, step=5),
        created_at=NOW,
        updated_at=NOW,
    )
    data.update(overrides)
    return Factor(**data)


def categorical_factor(**overrides):  # type: ignore[no-untyped-def]
    data = dict(
        factor_id="fct_00000000000000000002",
        project_id="prj_00000000000000000001",
        name="color",
        display_name="Color",
        factor_type=FactorType.CATEGORICAL,
        levels=[
            FactorLevel(
                level_id="lvl_00000000000000000001",
                factor_id="fct_00000000000000000002",
                label="RED",
            ),
            FactorLevel(
                level_id="lvl_00000000000000000002",
                factor_id="fct_00000000000000000002",
                label="BLUE",
            ),
        ],
        created_at=NOW,
        updated_at=NOW,
    )
    data.update(overrides)
    return Factor(**data)


def response(**overrides):  # type: ignore[no-untyped-def]
    data = dict(
        response_id="rsp_00000000000000000001",
        project_id="prj_00000000000000000001",
        name="strength",
        display_name="Strength",
        created_at=NOW,
        updated_at=NOW,
    )
    data.update(overrides)
    return Response(**data)


class TestIds:
    def test_new_id_shape(self) -> None:
        identifier = new_id("cmb")
        assert is_valid_id(identifier)
        assert identifier.startswith("cmb_")

    def test_unknown_prefix_rejected(self) -> None:
        with pytest.raises(ValueError):
            new_id("nope")

    def test_combination_id_is_order_independent(self) -> None:
        a = combination_id("prj_00000000000000000001", {"fct_b": 2.0, "fct_a": 1.0})
        b = combination_id("prj_00000000000000000001", {"fct_a": 1.0, "fct_b": 2.0})
        assert a == b
        assert a.startswith("cmb_") and len(a) == 24

    def test_combination_id_depends_on_project(self) -> None:
        values = {"fct_00000000000000000001": 1.0}
        assert combination_id("prj_00000000000000000001", values) != combination_id(
            "prj_00000000000000000002", values
        )

    def test_content_hash_is_canonical(self) -> None:
        assert content_hash({"b": 1, "a": 2}) == content_hash({"a": 2, "b": 1})
        assert len(content_hash({"a": 1})) == 64


class TestFactor:
    def test_continuous_and_categorical_shapes(self) -> None:
        assert continuous_factor().range is not None
        assert len(categorical_factor().levels) == 2

    def test_continuous_requires_range(self) -> None:
        with pytest.raises(ValidationError):
            continuous_factor(range=None)

    def test_categorical_requires_levels(self) -> None:
        with pytest.raises(ValidationError):
            categorical_factor(levels=[])

    def test_categorical_cannot_have_range(self) -> None:
        with pytest.raises(ValidationError):
            categorical_factor(range=NumericRange(min=0, max=1))

    def test_discrete_values_must_fit_range(self) -> None:
        with pytest.raises(ValidationError):
            continuous_factor(discrete_values=[10, 100])

    def test_range_min_must_precede_max(self) -> None:
        with pytest.raises(ValidationError):
            NumericRange(min=10, max=10)

    def test_level_factor_id_must_match(self) -> None:
        with pytest.raises(ValidationError):
            Factor(
                factor_id="fct_00000000000000000003",
                project_id="prj_00000000000000000001",
                name="color2",
                display_name="Color",
                factor_type=FactorType.CATEGORICAL,
                levels=[
                    FactorLevel(
                        level_id="lvl_00000000000000000003",
                        factor_id="fct_00000000000000000009",
                        label="RED",
                    )
                ],
                created_at=NOW,
                updated_at=NOW,
            )

    def test_reserved_names(self) -> None:
        with pytest.raises(ValidationError):
            continuous_factor(name="combination_id")


class TestResponseConstraints:
    def test_percentage_defaults_to_0_100(self) -> None:
        entity = response(constraint_type=ConstraintType.PERCENTAGE_0_100)
        assert (entity.min_value, entity.max_value) == (0.0, 100.0)

    def test_percentage_cannot_widen_bounds(self) -> None:
        with pytest.raises(ValidationError):
            response(
                constraint_type=ConstraintType.PERCENTAGE_0_100,
                min_value=0,
                max_value=120,
            )

    def test_bounded_requires_both_bounds(self) -> None:
        with pytest.raises(ValidationError):
            response(constraint_type=ConstraintType.BOUNDED, min_value=0)

    def test_sum_group_requires_group_id(self) -> None:
        with pytest.raises(ValidationError):
            response(constraint_type=ConstraintType.SUM_100_GROUP)

    def test_sum_group_accepts_group(self) -> None:
        entity = response(constraint_type=ConstraintType.SUM_100_GROUP, group_id="phase")
        assert entity.max_value == 100.0

    def test_target_must_be_inside_bounds(self) -> None:
        with pytest.raises(ValidationError):
            response(
                constraint_type=ConstraintType.BOUNDED,
                min_value=0,
                max_value=5,
                target_value=6,
            )


class TestCombination:
    def values(self) -> dict:
        return {
            "fct_00000000000000000001": 20.0,
            "fct_00000000000000000002": "lvl_00000000000000000001",
        }

    def make(self, **overrides):  # type: ignore[no-untyped-def]
        data = dict(
            combination_id=combination_id("prj_00000000000000000001", self.values()),
            project_id="prj_00000000000000000001",
            factor_values=self.values(),
            created_at=NOW,
            updated_at=NOW,
        )
        data.update(overrides)
        return Combination(**data)

    def test_stable_id(self) -> None:
        assert self.make().combination_id.startswith("cmb_")

    def test_exclusion_requires_reason(self) -> None:
        with pytest.raises(ValidationError):
            self.make(exclusion_status=ExclusionStatus.EXCLUDED)

    def test_included_cannot_carry_reason(self) -> None:
        with pytest.raises(ValidationError):
            self.make(exclusion_reason="why")

    def test_excluded_with_reason(self) -> None:
        entity = self.make(
            exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="equipment down"
        )
        assert entity.exclusion_reason == "equipment down"

    def test_boolean_factor_value_rejected(self) -> None:
        with pytest.raises(ValidationError):
            self.make(factor_values={"fct_00000000000000000001": True})

    def test_project_timeline(self) -> None:
        with pytest.raises(ValidationError):
            Project(
                project_id="prj_00000000000000000001",
                name="x",
                created_at=NOW,
                updated_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
            )
