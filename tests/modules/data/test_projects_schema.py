"""Projects, factors, levels and responses (WO-0001 D01)."""

from __future__ import annotations

import pytest

from backend.core.contracts.dto import (
    FactorCreate,
    FactorLevelInput,
    FactorUpdate,
    ProjectCreate,
    ProjectUpdate,
    ResponseCreate,
    ResponseUpdate,
)
from backend.core.contracts.entities import FactorType
from backend.core.contracts.errors import ConflictError, NotFoundError, ValidationError
from backend.core.contracts.enums import ConstraintType


class TestProjects:
    def test_create_get_list_update_archive(self, engine) -> None:
        created = engine.create_project(ProjectCreate(name="alpha", description="first"))
        assert created.project_id.startswith("prj_")
        assert engine.get_project(created.project_id).name == "alpha"

        second = engine.create_project(ProjectCreate(name="beta"))
        page = engine.list_projects()
        assert page.total == 2
        assert {item.name for item in page.items} == {"alpha", "beta"}

        updated = engine.update_project(created.project_id, ProjectUpdate(description="changed"))
        assert updated.description == "changed"
        archived = engine.update_project(created.project_id, ProjectUpdate(is_archived=True))
        assert archived.is_archived is True
        assert engine.list_projects().total == 1
        assert engine.list_projects(include_archived=True).total == 2

        engine.delete_project(second.project_id)
        # "alpha" was archived above, so it is hidden from the default listing.
        assert engine.list_projects().total == 0
        assert engine.list_projects(include_archived=True).total == 1
        with pytest.raises(NotFoundError):
            engine.get_project(second.project_id)

    def test_detail_counts_and_empty_project(self, engine) -> None:
        project = engine.create_project(ProjectCreate(name="detail"))
        detail = engine.get_project_detail(project.project_id)
        assert detail.factors == [] and detail.responses == []
        assert detail.counts.factor_count == 0
        assert detail.counts.combination_count == 0
        assert detail.counts.measurement_total == 0
        assert detail.active_model_version_id is None

    def test_archived_project_still_readable(self, engine) -> None:
        project = engine.create_project(ProjectCreate(name="archive"))
        engine.update_project(project.project_id, ProjectUpdate(is_archived=True))
        assert engine.get_project(project.project_id).is_archived is True

    def test_unknown_project_is_not_found(self, engine) -> None:
        with pytest.raises(NotFoundError):
            engine.get_project("prj_00000000000000000009")
        with pytest.raises(NotFoundError):
            engine.list_factors("prj_00000000000000000009")


class TestFactors:
    def test_define_continuous_and_categorical(self, engine, project) -> None:
        factors = engine.list_factors(project.project_id)
        assert [factor.name for factor in factors] == ["temp", "ratio", "grade"]
        temperature = next(factor for factor in factors if factor.name == "temp")
        assert temperature.factor_type is FactorType.CONTINUOUS
        assert temperature.range is not None and temperature.range.step == 20.0
        assert temperature.discrete_values == [100.0, 120.0, 140.0]
        assert temperature.display_name == "Process temperature"
        assert temperature.unit == "C"

        grade = next(factor for factor in factors if factor.name == "grade")
        assert grade.range is None
        assert [level.label for level in grade.levels] == ["A", "B"]
        assert all(level.factor_id == grade.factor_id for level in grade.levels)
        assert all(level.level_id.startswith("lvl_") for level in grade.levels)

    def test_duplicate_factor_name_conflicts(self, engine, project) -> None:
        with pytest.raises(ConflictError):
            engine.define_factor(
                project.project_id,
                FactorCreate(
                    name="temp",
                    factor_type=FactorType.CONTINUOUS,
                    range={"min": 0, "max": 1},
                ),
            )

    def test_two_projects_may_reuse_a_factor_name(self, engine, project) -> None:
        other = engine.create_project(ProjectCreate(name="other"))
        factor = engine.define_factor(
            other.project_id,
            FactorCreate(name="temp", factor_type=FactorType.CONTINUOUS, range={"min": 0, "max": 1}),
        )
        assert factor.name == "temp"

    def test_discrete_values_must_lie_inside_range(self, engine, project) -> None:
        with pytest.raises(ValidationError):
            engine.define_factor(
                project.project_id,
                FactorCreate(
                    name="outside",
                    factor_type=FactorType.CONTINUOUS,
                    range={"min": 10, "max": 20},
                    discrete_values=[5.0, 15.0],
                ),
            )

    def test_categorical_requires_unique_labels(self, engine, project) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            FactorCreate(
                name="bad",
                factor_type=FactorType.CATEGORICAL,
                levels=[FactorLevelInput(label="A"), FactorLevelInput(label="A")],
            )

    def test_update_factor_renames_and_adds_levels(self, engine, project) -> None:
        updated = engine.update_factor(
            project.grade.factor_id,
            FactorUpdate(
                display_name="Grades",
                unit="class",
                levels=[
                    FactorLevelInput(level_id=project.grade.levels[0].level_id, label="A"),
                    FactorLevelInput(level_id=project.grade.levels[1].level_id, label="B"),
                    FactorLevelInput(label="C"),
                ],
            ),
        )
        assert updated.display_name == "Grades"
        assert updated.unit == "class"
        assert [level.label for level in updated.levels] == ["A", "B", "C"]
        # Existing level ids survive a relabel round trip.
        assert updated.levels[0].level_id == project.grade.levels[0].level_id

    def test_cannot_remove_a_level_used_by_a_combination(self, engine, project, design) -> None:
        with pytest.raises(ConflictError):
            engine.update_factor(
                project.grade.factor_id,
                FactorUpdate(levels=[FactorLevelInput(label="A")]),
            )

    def test_unused_level_can_be_removed(self, engine, project) -> None:
        factor = engine.define_factor(
            project.project_id,
            FactorCreate(
                name="additive",
                factor_type=FactorType.CATEGORICAL,
                levels=[FactorLevelInput(label="X"), FactorLevelInput(label="Y")],
            ),
        )
        updated = engine.update_factor(
            factor.factor_id, FactorUpdate(levels=[FactorLevelInput(label="X")])
        )
        assert [level.label for level in updated.levels] == ["X"]

    def test_factor_range_update_warns_in_history_when_values_escape(self, engine, project) -> None:
        factor = engine.define_factor(
            project.project_id,
            FactorCreate(
                name="free_ratio",
                factor_type=FactorType.CONTINUOUS,
                range={"min": 0.0, "max": 10.0},
            ),
        )
        # Add a combination that uses 7.5 of the new factor, then shrink the range.
        engine.add_combination(
            project.project_id,
            {
                project.temp.factor_id: 120.0,
                project.ratio.factor_id: 2.0,
                project.grade.factor_id: project.grade.levels[1].level_id,
                factor.factor_id: 7.5,
            },
        )
        updated = engine.update_factor(
            factor.factor_id, FactorUpdate(range={"min": 0.0, "max": 5.0})
        )
        assert updated.range is not None and updated.range.max == 5.0
        history = engine.get_history(
            project.project_id, entity_type="factor", entity_id=factor.factor_id, limit=1
        )
        assert history.items[0].after is not None
        assert history.items[0].after["warnings"], "an out-of-range warning must be recorded"

    def test_cannot_delete_a_factor_with_combinations(self, engine, project, design) -> None:
        with pytest.raises(ConflictError):
            engine.delete_factor(project.temp.factor_id)

    def test_delete_factor_after_combinations_are_removed(self, engine, project, design) -> None:
        for combination in design:
            engine.delete_combination(combination.combination_id)
        engine.delete_factor(project.temp.factor_id)
        assert {factor.name for factor in engine.list_factors(project.project_id)} == {
            "ratio",
            "grade",
        }

    def test_hook_can_block_factor_deletion(self, db_path, project) -> None:
        from backend.modules.data import EngineHooks, SqliteDataEngine

        hooked = SqliteDataEngine(db_path, hooks=EngineHooks(factor_referenced=lambda factor_id: True))
        try:
            with pytest.raises(ConflictError):
                hooked.delete_factor(project.temp.factor_id)
        finally:
            hooked.close()


class TestResponses:
    def test_percentage_defaults_to_0_100(self, engine, project) -> None:
        response = engine.define_response(
            project.project_id,
            ResponseCreate(name="yield_pct", constraint_type=ConstraintType.PERCENTAGE_0_100),
        )
        assert (response.min_value, response.max_value) == (0.0, 100.0)

    def test_sum_100_requires_group(self, engine, project) -> None:
        with pytest.raises(ValidationError):
            engine.define_response(
                project.project_id,
                ResponseCreate(name="part_c", constraint_type=ConstraintType.SUM_100_GROUP),
            )

    def test_bounded_requires_bounds(self, engine, project) -> None:
        with pytest.raises(ValidationError):
            engine.define_response(
                project.project_id,
                ResponseCreate(name="bounded_bad", constraint_type=ConstraintType.BOUNDED),
            )

    def test_duplicate_response_name_conflicts(self, engine, project) -> None:
        with pytest.raises(ConflictError):
            engine.define_response(project.project_id, ResponseCreate(name="strength"))

    def test_update_response(self, engine, project) -> None:
        updated = engine.update_response(
            project.responses["strength"].response_id,
            ResponseUpdate(unit="kPa", description="converted", target_value=100.0),
        )
        assert updated.unit == "kPa"
        assert updated.target_value == 100.0
        assert engine.list_responses(project.project_id)[0].unit == "kPa"

    def test_cannot_delete_a_response_with_measurements(self, engine, project, design) -> None:
        from backend.core.contracts.dto import MeasurementCreate

        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(
                response_id=project.responses["strength"].response_id, value=12.0
            ),
        )
        with pytest.raises(ConflictError):
            engine.delete_response(project.responses["strength"].response_id)

    def test_delete_unused_response(self, engine, project) -> None:
        response = engine.define_response(project.project_id, ResponseCreate(name="spare"))
        engine.delete_response(response.response_id)
        assert "spare" not in {item.name for item in engine.list_responses(project.project_id)}
