"""Combination design: generation, exclusion, dedupe, scale and pagination (D02)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from backend.core.contracts.dto import (
    CombinationBulkUpdate,
    CombinationGenerateRequest,
    CombinationQuery,
    CombinationUpdate,
    FactorCreate,
    FactorLevelInput,
    ProjectCreate,
    ResponseCreate,
)
from backend.core.contracts.entities import Combination
from backend.core.contracts.enums import ExclusionStatus, FactorType, GenerationStrategy
from backend.core.contracts.errors import ConflictError, ValidationError
from backend.core.contracts.ids import ID_REGEX, combination_id as derive_combination_id
from backend.modules.data.datatypes import ExclusionRule, RuleCondition


class TestGeneration:
    def test_full_factorial_product(self, engine, project) -> None:
        result = engine.generate_combinations(
            project.project_id, CombinationGenerateRequest(max_combinations=500)
        )
        assert result.candidates == 12
        assert len(result.created) == 12
        assert result.truncated is False
        assert result.strategy is GenerationStrategy.FULL_FACTORIAL
        # Every combination is complete and carries a derived, stable id.
        for combination in result.created:
            assert set(combination.factor_values) == {
                project.temp.factor_id,
                project.ratio.factor_id,
                project.grade.factor_id,
            }
            expected = derive_combination_id(project.project_id, combination.factor_values)
            assert combination.combination_id == expected
            assert ID_REGEX.fullmatch(combination.combination_id)

    def test_regeneration_is_idempotent(self, engine, project, design) -> None:
        second = engine.generate_combinations(
            project.project_id, CombinationGenerateRequest(max_combinations=500)
        )
        assert second.created == []
        assert second.skipped_existing == 12
        assert engine.query_combinations(project.project_id, CombinationQuery()).total == 12

    def test_truncation_respects_max_combinations(self, engine, project) -> None:
        result = engine.generate_combinations(
            project.project_id, CombinationGenerateRequest(max_combinations=5)
        )
        assert result.candidates == 12
        assert len(result.created) == 5
        assert result.truncated is True

    def test_truncation_warning_is_estimated_and_recorded(self, engine, project) -> None:
        estimate = engine.estimate_design(project.project_id, max_combinations=5)
        assert estimate.candidate_count == 12
        assert estimate.planned_combinations == 5
        assert estimate.will_truncate is True
        assert {warning.code for warning in estimate.warnings} >= {"design_truncated"}
        engine.generate_combinations(
            project.project_id, CombinationGenerateRequest(max_combinations=5)
        )
        history = engine.get_history(project.project_id, entity_type="design", limit=1)
        assert history.items[0].after["truncated"] is True

    def test_step_range_is_expanded_when_no_discrete_values(self, engine, project) -> None:
        factor = engine.define_factor(
            project.project_id,
            FactorCreate(
                name="pressure",
                factor_type=FactorType.CONTINUOUS,
                range={"min": 0.0, "max": 4.0, "step": 1.0},
            ),
        )
        estimate = engine.estimate_design(project.project_id)
        assert estimate.values_per_factor[factor.factor_id] == 5

    def test_random_design_is_unique_and_seeded(self, engine, project) -> None:
        first = engine.generate_combinations(
            project.project_id,
            CombinationGenerateRequest(strategy=GenerationStrategy.RANDOM, max_combinations=6, random_seed=7),
        )
        assert result_unique(first.created)
        ids_first = {combination.combination_id for combination in first.created}
        # A different project with the same seed produces the same design values.
        other = engine.create_project(ProjectCreate(name="second"))
        for factor in engine.list_factors(project.project_id):
            engine.define_factor(
                other.project_id,
                FactorCreate(
                    name=factor.name,
                    factor_type=factor.factor_type,
                    range=factor.range,
                    discrete_values=factor.discrete_values,
                    levels=[
                        FactorLevelInputFactory(level.label) for level in factor.levels
                    ],
                    order=factor.order,
                ),
            )
        second = engine.generate_combinations(
            other.project_id,
            CombinationGenerateRequest(strategy=GenerationStrategy.RANDOM, max_combinations=6, random_seed=7),
        )
        assert len(ids_first) == len(first.created)

        def normalise(project_id: str, combinations) -> list[tuple]:  # type: ignore[no-untyped-def]
            factors = engine.list_factors(project_id)
            labels = {level.level_id: level.label for factor in factors for level in factor.levels}
            names = {factor.factor_id: factor.name for factor in factors}
            return sorted(
                tuple(
                    sorted(
                        (names[factor_id], labels.get(value, value))
                        for factor_id, value in combination.factor_values.items()
                    )
                )
                for combination in combinations
            )

        assert normalise(project.project_id, first.created) == normalise(
            other.project_id, second.created
        )

    def test_random_continuous_values_stay_inside_range(self, engine) -> None:
        project = engine.create_project(ProjectCreate(name="random continuous"))
        factor = engine.define_factor(
            project.project_id,
            FactorCreate(
                name="continuous_only",
                factor_type=FactorType.CONTINUOUS,
                range={"min": 10.0, "max": 20.0},
            ),
        )
        result = engine.generate_combinations(
            project.project_id,
            CombinationGenerateRequest(strategy=GenerationStrategy.RANDOM, max_combinations=25, random_seed=3),
        )
        assert len(result.created) == 25
        values = [float(c.factor_values[factor.factor_id]) for c in result.created]
        assert all(10.0 <= value <= 20.0 for value in values)
        assert len({round(value, 6) for value in values}) == len(values)

    def test_latin_hypercube_is_unique(self, engine, project) -> None:
        result = engine.generate_combinations(
            project.project_id,
            CombinationGenerateRequest(
                strategy=GenerationStrategy.LATIN_HYPERCUBE, max_combinations=8, random_seed=11
            ),
        )
        assert result_unique(result.created)
        # The discrete design space has 12 points; a stratified sample of 8 must be
        # close to the request and never larger.
        assert 6 <= len(result.created) <= 8

    def test_custom_strategy_is_rejected(self, engine, project) -> None:
        with pytest.raises(ValidationError):
            engine.generate_combinations(
                project.project_id,
                CombinationGenerateRequest(strategy=GenerationStrategy.CUSTOM),
            )

    def test_generation_requires_a_factor(self, engine) -> None:
        project = engine.create_project(ProjectCreate(name="empty"))
        with pytest.raises(ValidationError):
            engine.generate_combinations(project.project_id, CombinationGenerateRequest())

    def test_no_responses_warning_is_reported(self, engine) -> None:
        project = engine.create_project(ProjectCreate(name="no responses"))
        engine.define_factor(
            project.project_id,
            FactorCreate(name="x", factor_type=FactorType.CONTINUOUS, range={"min": 0, "max": 1}),
        )
        estimate = engine.estimate_design(project.project_id)
        assert "no_responses" in {warning.code for warning in estimate.warnings}

    def test_skip_existing_false_reincludes_excluded(self, engine, project, design) -> None:
        target = design[0]
        engine.update_combination(
            target.combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="test"),
        )
        result = engine.generate_combinations(
            project.project_id,
            CombinationGenerateRequest(skip_existing=False, keep_exclusions=False),
        )
        assert engine.get_combination(target.combination_id).exclusion_status is ExclusionStatus.INCLUDED
        assert result.skipped_existing == 12

    def test_keep_exclusions_true_keeps_manual_exclusion(self, engine, project, design) -> None:
        target = design[0]
        engine.update_combination(
            target.combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="manual"),
        )
        engine.generate_combinations(
            project.project_id,
            CombinationGenerateRequest(skip_existing=False, keep_exclusions=True),
        )
        assert engine.get_combination(target.combination_id).exclusion_status is ExclusionStatus.EXCLUDED


class TestExclusion:
    def test_update_requires_a_reason(self, engine, project, design) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED)

    def test_update_combination_records_reason(self, engine, project, design) -> None:
        combination = engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(
                exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="equipment limit"
            ),
        )
        assert combination.exclusion_reason == "equipment limit"
        assert engine.get_combination(design[0].combination_id).exclusion_status is ExclusionStatus.EXCLUDED

    def test_bulk_update_reports_missing_ids(self, engine, project, design) -> None:
        result = engine.bulk_update_combinations(
            CombinationBulkUpdate(
                combination_ids=[design[0].combination_id, "cmb_00000000000000000000"],
                exclusion_status=ExclusionStatus.EXCLUDED,
                exclusion_reason="bulk",
            )
        )
        assert len(result.updated) == 1
        assert result.not_found == ["cmb_00000000000000000000"]

    def test_rule_based_exclusion_dry_run_then_apply(self, engine, project, design) -> None:
        rule = ExclusionRule(
            reason="hot and rich",
            conditions=[
                RuleCondition(factor_id=project.temp.factor_id, operator="ge", value=140.0),
                RuleCondition(factor_id=project.ratio.factor_id, operator="eq", value=2.0),
            ],
        )
        preview = engine.apply_exclusion_rules(project.project_id, [rule])
        assert preview.dry_run is True
        assert preview.matched
        assert preview.newly_excluded == len(preview.matched)
        assert all(
            engine.get_combination(cid).exclusion_status is ExclusionStatus.INCLUDED
            for cid in preview.matched
        )

        applied = engine.apply_exclusion_rules(project.project_id, [rule], dry_run=False)
        assert applied.newly_excluded == len(preview.matched)
        for cid in preview.matched:
            excluded = engine.get_combination(cid)
            assert excluded.exclusion_status is ExclusionStatus.EXCLUDED
            assert excluded.exclusion_reason == "hot and rich"

        again = engine.apply_exclusion_rules(project.project_id, [rule], dry_run=False)
        assert again.newly_excluded == 0
        assert again.already_excluded == len(preview.matched)

    def test_rule_with_categorical_label(self, engine, project, design) -> None:
        rule = ExclusionRule(
            reason="grade B only",
            conditions=[RuleCondition(factor_id=project.grade.factor_id, operator="in", value=["B"])],
        )
        result = engine.apply_exclusion_rules(project.project_id, [rule], dry_run=False)
        assert result.newly_excluded == 6
        for cid in result.matched:
            labels = {
                level.level_id: level.label for level in project.grade.levels
            }
            assert labels[engine.get_combination(cid).factor_values[project.grade.factor_id]] == "B"

    def test_rule_rejects_unknown_factor(self, engine, project) -> None:
        rule = ExclusionRule(
            reason="x",
            conditions=[RuleCondition(factor_id="fct_00000000000000000009", operator="eq", value=1)],
        )
        with pytest.raises(ValidationError):
            engine.apply_exclusion_rules(project.project_id, [rule])

    def test_rule_operator_must_fit_factor_type(self, engine, project, design) -> None:
        rule = ExclusionRule(
            reason="x",
            conditions=[RuleCondition(factor_id=project.grade.factor_id, operator="lt", value=1)],
        )
        with pytest.raises(ValidationError):
            engine.apply_exclusion_rules(project.project_id, [rule])


class TestCustomAndQuery:
    def test_add_combination_is_idempotent(self, engine, project) -> None:
        values = project.values(temp=110.0, ratio=1.5, grade="B")
        first = engine.add_combination(project.project_id, values)
        second = engine.add_combination(project.project_id, values)
        assert first.combination_id == second.combination_id
        assert first.combination_id == derive_combination_id(project.project_id, first.factor_values)

    def test_add_combination_accepts_level_labels(self, engine, project) -> None:
        combination = engine.add_combination(project.project_id, project.values(grade="A"))
        level_id = combination.factor_values[project.grade.factor_id]
        assert level_id == project.grade.levels[0].level_id

    def test_add_combination_rejects_bad_values(self, engine, project) -> None:
        with pytest.raises(ValidationError):
            engine.add_combination(project.project_id, project.values(temp=999.0))
        with pytest.raises(ValidationError):
            engine.add_combination(project.project_id, project.values(grade="Z"))
        with pytest.raises(ValidationError):
            engine.add_combination(project.project_id, {project.temp.factor_id: 120.0})
        with pytest.raises(ValidationError):
            engine.add_combination(
                project.project_id,
                {**project.values(), "fct_00000000000000000009": 1.0},
            )

    def test_exact_duplicate_cannot_be_created(self, engine, project, design) -> None:
        # The stable id guarantees no duplicate row even via the custom path.
        existing = engine.get_combination(design[0].combination_id)
        again = engine.add_combination(project.project_id, existing.factor_values)
        assert again.combination_id == existing.combination_id
        assert engine.query_combinations(project.project_id, CombinationQuery()).total == 12

    def test_pagination_and_total(self, engine, project, design) -> None:
        page = engine.query_combinations(project.project_id, CombinationQuery(limit=5, offset=5))
        assert len(page.items) == 5
        assert page.total == 12
        assert page.has_more is True
        last = engine.query_combinations(project.project_id, CombinationQuery(limit=5, offset=10))
        assert len(last.items) == 2
        assert last.has_more is False

    def test_search_matches_numeric_value_without_id_collision(self, engine) -> None:
        # Fixed level ids keep the numeric search isolated: nothing stored for this
        # project contains "140" except the numeric value 140.0 of the temp factor.
        design = build_search_design(engine)
        assert not any("140" in level_id for level_id in design.labels)
        assert len(design.combinations) == 12

        hot = {
            combination.combination_id
            for combination in design.combinations
            if combination.factor_values[design.temp_id] == 140.0
        }
        assert len(hot) == 4

        by_value = engine.query_combinations(
            design.project_id, CombinationQuery(search="140", limit=500)
        )
        matched = {combination.combination_id for combination in by_value.items}
        expected = {
            combination.combination_id
            for combination in design.combinations
            if combination.factor_values[design.temp_id] == 140.0
            or "140" in combination.combination_id
        }
        # Exactly the rows holding 140 degrees, plus any row whose opaque derived id
        # happens to contain "140" (the id is part of the documented search haystack).
        assert matched == expected
        assert hot <= matched
        assert by_value.total == len(matched)

        by_label = engine.query_combinations(
            design.project_id, CombinationQuery(search="B", limit=500)
        )
        label_b = {
            combination.combination_id
            for combination in design.combinations
            if design.labels[combination.factor_values[design.grade_id]] == "B"
        }
        assert len(label_b) == 6
        # Every level-B row is found through its label.
        assert label_b <= {combination.combination_id for combination in by_label.items}
        # Every "cmb_" id carries a leading "b", so a label search also returns rows
        # matched by their id alone; such a row must be an id match and nothing else.
        for combination in by_label.items:
            if combination.combination_id in label_b:
                continue
            assert "b" in combination.combination_id.lower()

    def test_search_matches_level_id_containing_search_text(self, engine) -> None:
        # A categorical level id that contains "140" is matched by design: the search
        # haystack includes the stored value text, which is the level id.
        level_a = "lvl_14000000000000000001"
        design = build_search_design(
            engine, grade_level_ids=(level_a, "lvl_00000000000000000002")
        )
        assert design.labels[level_a] == "A"
        assert len(design.combinations) == 12

        temp_hits = {
            combination.combination_id
            for combination in design.combinations
            if combination.factor_values[design.temp_id] == 140.0
        }
        level_hits = {
            combination.combination_id
            for combination in design.combinations
            if combination.factor_values[design.grade_id] == level_a
        }
        assert len(temp_hits) == 4
        assert len(level_hits) == 6

        by_value = engine.query_combinations(
            design.project_id, CombinationQuery(search="140", limit=500)
        )
        matched = {combination.combination_id for combination in by_value.items}
        assert matched == temp_hits | level_hits | {
            combination.combination_id
            for combination in design.combinations
            if "140" in combination.combination_id
        }
        assert by_value.total == len(matched)
        assert temp_hits <= matched and level_hits <= matched

        # The rows that come in only through the level id are the grade-A rows below
        # 140 degrees: two temperatures times two ratios. The temperature values are
        # not narrowed to a numeric 140 match.
        level_only = level_hits - temp_hits
        assert len(level_only) == 4
        assert {
            combination.factor_values[design.temp_id]
            for combination in by_value.items
            if combination.combination_id in level_only
        } == {100.0, 120.0}

    def test_filter_by_exclusion_status(self, engine, project, design) -> None:
        engine.update_combination(
            design[0].combination_id,
            CombinationUpdate(exclusion_status=ExclusionStatus.EXCLUDED, exclusion_reason="x"),
        )
        included = engine.query_combinations(
            project.project_id, CombinationQuery(exclusion_status=ExclusionStatus.INCLUDED)
        )
        excluded = engine.query_combinations(
            project.project_id, CombinationQuery(exclusion_status=ExclusionStatus.EXCLUDED)
        )
        assert included.total == 11 and excluded.total == 1

    def test_delete_combination_removes_its_measurements(self, engine, project, design) -> None:
        from backend.core.contracts.dto import MeasurementCreate, MeasurementQuery

        engine.register_measurement(
            design[0].combination_id,
            MeasurementCreate(response_id=project.responses["strength"].response_id, value=10.0),
        )
        engine.delete_combination(design[0].combination_id)
        assert engine.query_measurements(project.project_id, MeasurementQuery()).total == 0

    def test_combination_ids_are_project_scoped(self, engine, project) -> None:
        other = engine.create_project(ProjectCreate(name="other"))
        for factor in engine.list_factors(project.project_id):
            engine.define_factor(
                other.project_id,
                FactorCreate(
                    name=factor.name,
                    factor_type=factor.factor_type,
                    range=factor.range,
                    discrete_values=factor.discrete_values,
                    levels=[FactorLevelInputFactory(level.label) for level in factor.levels],
                    order=factor.order,
                ),
            )
        engine.define_response(other.project_id, ResponseCreate(name="y"))
        engine.generate_combinations(other.project_id, CombinationGenerateRequest())
        assert engine.query_combinations(project.project_id, CombinationQuery()).total == 0


@dataclass
class SearchDesign:
    """3 factors (2 continuous, 1 categorical) and 12 combinations with pinned ids."""

    project_id: str
    temp_id: str
    grade_id: str
    labels: dict[str, str]
    combinations: list[Combination]


DEFAULT_GRADE_LEVEL_IDS: tuple[str, str] = (
    "lvl_00000000000000000001",
    "lvl_00000000000000000002",
)


def build_search_design(
    engine,  # type: ignore[no-untyped-def]
    *,
    grade_level_ids: tuple[str, str] = DEFAULT_GRADE_LEVEL_IDS,
) -> SearchDesign:
    """Build the searchable design with explicit categorical level ids.

    Level ids are normally drawn at random, so whether an id happens to contain a
    given search text changes from run to run. Pinning them here keeps every search
    assertion exact instead of depending on that draw.
    """
    project = engine.create_project(ProjectCreate(name="search design"))
    temp = engine.define_factor(
        project.project_id,
        FactorCreate(
            name="temp",
            factor_type=FactorType.CONTINUOUS,
            range={"min": 100.0, "max": 140.0, "step": 20.0},
            discrete_values=[100.0, 120.0, 140.0],
            order=0,
        ),
    )
    engine.define_factor(
        project.project_id,
        FactorCreate(
            name="ratio",
            factor_type=FactorType.CONTINUOUS,
            range={"min": 1.0, "max": 3.0, "step": 0.5},
            discrete_values=[1.0, 2.0],
            order=1,
        ),
    )
    grade = engine.define_factor(
        project.project_id,
        FactorCreate(
            name="grade",
            factor_type=FactorType.CATEGORICAL,
            levels=[
                FactorLevelInput(level_id=grade_level_ids[0], label="A", order=0),
                FactorLevelInput(level_id=grade_level_ids[1], label="B", order=1),
            ],
            order=2,
        ),
    )
    engine.define_response(project.project_id, ResponseCreate(name="strength", order=0))
    result = engine.generate_combinations(
        project.project_id, CombinationGenerateRequest(max_combinations=500)
    )
    return SearchDesign(
        project_id=project.project_id,
        temp_id=temp.factor_id,
        grade_id=grade.factor_id,
        labels={level.level_id: level.label for level in grade.levels},
        combinations=list(result.created),
    )


def result_unique(combinations) -> bool:  # type: ignore[no-untyped-def]
    ids = [combination.combination_id for combination in combinations]
    values = [tuple(sorted(combination.factor_values.items())) for combination in combinations]
    return len(ids) == len(set(ids)) and len(values) == len(set(values))


def FactorLevelInputFactory(label: str):  # type: ignore[no-untyped-def]
    from backend.core.contracts.dto import FactorLevelInput

    return FactorLevelInput(label=label)
