"""Shared fixtures for the WO-0001 Data Engine tests.

Everything runs against a real SQLite file in ``tmp_path`` (WAL, migrations, real
transactions) — no mock and no monkeypatched storage — so the tests exercise the
same code path the product will run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from backend.core.contracts.dto import (
    CombinationGenerateRequest,
    FactorCreate,
    FactorLevelInput,
    ProjectCreate,
    ResponseCreate,
)
from backend.core.contracts.entities import Combination, Factor, Response
from backend.core.contracts.enums import ConstraintType, FactorType, GenerationStrategy
from backend.modules.data import Database, EngineHooks, SqliteDataEngine, create_sample_project
from backend.modules.data.datatypes import ModelScope


@dataclass
class SmallProject:
    """3 factors (2 continuous, 1 categorical), 4 responses, 12 combinations."""

    project_id: str
    factors: dict[str, Factor] = field(default_factory=dict)
    responses: dict[str, Response] = field(default_factory=dict)

    @property
    def temp(self) -> Factor:
        return self.factors["temp"]

    @property
    def ratio(self) -> Factor:
        return self.factors["ratio"]

    @property
    def grade(self) -> Factor:
        return self.factors["grade"]

    def values(self, *, temp: float = 120.0, ratio: float = 2.0, grade: str = "A") -> dict[str, float | str]:
        reachable = {level.label: level.level_id for level in self.grade.levels}
        return {
            self.temp.factor_id: temp,
            self.ratio.factor_id: ratio,
            self.grade.factor_id: reachable.get(grade, grade),
        }


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "amre.sqlite3"


@pytest.fixture()
def engine(db_path: Path):
    engine = SqliteDataEngine(db_path)
    try:
        yield engine
    finally:
        engine.close()


@pytest.fixture()
def new_engine(db_path: Path):
    """Factory that opens another engine on the same file (restart simulation)."""

    engines: list[SqliteDataEngine] = []

    def _open(hooks: EngineHooks | None = None) -> SqliteDataEngine:
        instance = SqliteDataEngine(db_path, hooks=hooks)
        engines.append(instance)
        return instance

    yield _open
    for instance in engines:
        instance.close()


def clone_schema(
    engine: SqliteDataEngine, source: SmallProject, name: str = "clone"
) -> SmallProject:
    """Create a second project with an identical schema (for import round trips)."""
    target = SmallProject(project_id=engine.create_project(ProjectCreate(name=name)).project_id)
    for factor in engine.list_factors(source.project_id):
        target.factors[factor.name] = engine.define_factor(
            target.project_id,
            FactorCreate(
                name=factor.name,
                display_name=factor.display_name,
                factor_type=factor.factor_type,
                unit=factor.unit,
                range=factor.range,
                discrete_values=factor.discrete_values,
                levels=[FactorLevelInput(label=level.label) for level in factor.levels],
                order=factor.order,
            ),
        )
    for response in engine.list_responses(source.project_id):
        target.responses[response.name] = engine.define_response(
            target.project_id,
            ResponseCreate(
                name=response.name,
                display_name=response.display_name,
                unit=response.unit,
                constraint_type=response.constraint_type,
                min_value=response.min_value,
                max_value=response.max_value,
                group_id=response.group_id,
                order=response.order,
            ),
        )
    return target


def build_project(engine: SqliteDataEngine, name: str = "engine test") -> SmallProject:
    project = engine.create_project(ProjectCreate(name=name))
    small = SmallProject(project_id=project.project_id)
    small.factors["temp"] = engine.define_factor(
        small.project_id,
        FactorCreate(
            name="temp",
            display_name="Process temperature",
            factor_type=FactorType.CONTINUOUS,
            unit="C",
            range={"min": 100.0, "max": 140.0, "step": 20.0},
            discrete_values=[100.0, 120.0, 140.0],
            order=0,
        ),
    )
    small.factors["ratio"] = engine.define_factor(
        small.project_id,
        FactorCreate(
            name="ratio",
            display_name="Ratio",
            factor_type=FactorType.CONTINUOUS,
            unit="phr",
            range={"min": 1.0, "max": 3.0, "step": 0.5},
            discrete_values=[1.0, 2.0],
            order=1,
        ),
    )
    small.factors["grade"] = engine.define_factor(
        small.project_id,
        FactorCreate(
            name="grade",
            display_name="Grade",
            factor_type=FactorType.CATEGORICAL,
            levels=[FactorLevelInput(label="A"), FactorLevelInput(label="B")],
            order=2,
        ),
    )
    small.responses["strength"] = engine.define_response(
        small.project_id,
        ResponseCreate(name="strength", display_name="Strength", unit="MPa", order=0),
    )
    small.responses["purity"] = engine.define_response(
        small.project_id,
        ResponseCreate(
            name="purity",
            display_name="Purity",
            unit="%",
            constraint_type=ConstraintType.PERCENTAGE_0_100,
            order=1,
        ),
    )
    small.responses["part_a"] = engine.define_response(
        small.project_id,
        ResponseCreate(
            name="part_a",
            display_name="Part A",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="composition",
            order=2,
        ),
    )
    small.responses["part_b"] = engine.define_response(
        small.project_id,
        ResponseCreate(
            name="part_b",
            display_name="Part B",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="composition",
            order=3,
        ),
    )
    return small


@pytest.fixture()
def project(engine: SqliteDataEngine) -> SmallProject:
    return build_project(engine)


@pytest.fixture()
def design(engine: SqliteDataEngine, project: SmallProject) -> list[Combination]:
    result = engine.generate_combinations(
        project.project_id,
        CombinationGenerateRequest(
            strategy=GenerationStrategy.FULL_FACTORIAL, max_combinations=500
        ),
    )
    return sorted(result.created, key=lambda combination: combination.combination_id)


@pytest.fixture()
def clone(engine: SqliteDataEngine):
    def _clone(source: SmallProject, name: str = "clone") -> SmallProject:
        return clone_schema(engine, source, name)

    return _clone


@pytest.fixture()
def sample(engine: SqliteDataEngine):
    return create_sample_project(engine, name="sample under test")


@pytest.fixture()
def model_hooks() -> EngineHooks:
    """Hooks that pretend WO-0002 registered two model versions."""

    scopes = {
        "mdl_00000000000000000001": ModelScope(
            project_id="prj_00000000000000000001",
            response_ids=frozenset({"rsp_00000000000000000001"}),
        )
    }

    def model_scope(model_version_id: str) -> ModelScope | None:
        return scopes.get(model_version_id)

    return EngineHooks(
        model_scope=model_scope,
        factor_referenced=lambda factor_id: False,
        response_referenced=lambda response_id: False,
        active_model=lambda project_id: "mdl_00000000000000000001",
    )


__all__ = ["SmallProject", "build_project", "clone_schema", "Database"]
