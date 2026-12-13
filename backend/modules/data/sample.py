"""Synthetic sample dataset generator for the Data Engine (WO-0001 deliverable).

Everything here is generated from formulas and a fixed seed: no company data, no
external service, no network. The generator is domain-neutral on purpose — the
engine is not tied to a particular material system — and it exercises every
capability the product needs to show: continuous and categorical factors,
full-factorial design, exclusions, ACTUAL measurements with repeats, PREDICTED
values that must stay isolated, MISSING values and a sum-to-100 response group.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from backend.core.contracts.dto import (
    CombinationGenerateRequest,
    CombinationUpdate,
    FactorCreate,
    FactorLevelInput,
    MeasurementCreate,
    ProjectCreate,
    ResponseCreate,
    SnapshotCreateRequest,
)
from backend.core.contracts.enums import (
    ConstraintType,
    DataValueType,
    ExclusionStatus,
    FactorType,
    GenerationStrategy,
)

from .engine import SqliteDataEngine

SAMPLE_SEED = 20261213
#: A syntactically valid but deliberately unregistered model id; the demo only
#: proves that PREDICTED rows are stored separately and never used as ACTUAL.
SAMPLE_MODEL_ID = "mdl_deadbeefdeadbeefdead"


@dataclass
class SampleProject:
    project_id: str
    factor_ids: dict[str, str]
    response_ids: dict[str, str]
    combination_count: int
    included_combination_count: int
    actual_measurements: int
    predicted_measurements: int
    missing_measurements: int
    snapshot_id: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "factor_ids": self.factor_ids,
            "response_ids": self.response_ids,
            "combination_count": self.combination_count,
            "included_combination_count": self.included_combination_count,
            "actual_measurements": self.actual_measurements,
            "predicted_measurements": self.predicted_measurements,
            "missing_measurements": self.missing_measurements,
            "snapshot_id": self.snapshot_id,
        }


def _measure(
    engine: SqliteDataEngine,
    combination_id: str,
    response_id: str,
    value: float | None,
    *,
    repeats: list[float] | None = None,
    note: str = "",
    value_type: DataValueType = DataValueType.ACTUAL,
    model_version_id: str | None = None,
    missing_reason: str | None = None,
) -> None:
    engine.register_measurement(
        combination_id,
        MeasurementCreate(
            response_id=response_id,
            value_type=value_type,
            value=value,
            repeats=repeats or [],
            source_note=note,
            model_version_id=model_version_id,
            missing_reason=missing_reason,
        ),
    )


def create_sample_project(
    engine: SqliteDataEngine,
    *,
    name: str = "AMRE synthetic demo",
    seed: int = SAMPLE_SEED,
    with_measurements: bool = True,
    with_snapshot: bool = True,
) -> SampleProject:
    """Create one deterministic demo project and return its identifiers."""
    rng = random.Random(seed)
    project = engine.create_project(
        ProjectCreate(
            name=name,
            description=(
                "Synthetic, domain-neutral dataset generated offline by the WO-0001 "
                "sample generator."
            ),
        )
    )
    project_id = project.project_id

    binder = engine.define_factor(
        project_id,
        FactorCreate(
            name="binder_ratio",
            display_name="Binder ratio",
            factor_type=FactorType.CONTINUOUS,
            unit="phr",
            range={"min": 30.0, "max": 50.0, "step": 5.0},
            discrete_values=[30.0, 40.0, 50.0],
            order=0,
        ),
    )
    filler = engine.define_factor(
        project_id,
        FactorCreate(
            name="filler_ratio",
            display_name="Filler ratio",
            factor_type=FactorType.CONTINUOUS,
            unit="phr",
            range={"min": 1.0, "max": 3.0, "step": 0.5},
            discrete_values=[1.0, 2.0, 3.0],
            order=1,
        ),
    )
    temperature = engine.define_factor(
        project_id,
        FactorCreate(
            name="process_temp",
            display_name="Process temperature",
            factor_type=FactorType.CONTINUOUS,
            unit="C",
            range={"min": 100.0, "max": 140.0, "step": 20.0},
            discrete_values=[100.0, 120.0, 140.0],
            order=2,
        ),
    )
    grade = engine.define_factor(
        project_id,
        FactorCreate(
            name="grade",
            display_name="Grade",
            factor_type=FactorType.CATEGORICAL,
            levels=[
                FactorLevelInput(label="STD", description="standard grade"),
                FactorLevelInput(label="HIGH", description="high purity grade"),
            ],
            order=3,
        ),
    )
    additive = engine.define_factor(
        project_id,
        FactorCreate(
            name="additive_type",
            display_name="Additive type",
            factor_type=FactorType.CATEGORICAL,
            levels=[FactorLevelInput(label="NONE"), FactorLevelInput(label="FLOW")],
            order=4,
        ),
    )

    strength = engine.define_response(
        project_id,
        ResponseCreate(name="strength", display_name="Strength", unit="MPa", order=0),
    )
    elongation = engine.define_response(
        project_id,
        ResponseCreate(
            name="elongation",
            display_name="Elongation",
            unit="%",
            constraint_type=ConstraintType.BOUNDED,
            min_value=0.0,
            max_value=300.0,
            order=1,
        ),
    )
    purity = engine.define_response(
        project_id,
        ResponseCreate(
            name="purity",
            display_name="Purity",
            unit="%",
            constraint_type=ConstraintType.PERCENTAGE_0_100,
            order=2,
        ),
    )
    cost = engine.define_response(
        project_id,
        ResponseCreate(name="cost_index", display_name="Cost index", unit="index", order=3),
    )
    organic = engine.define_response(
        project_id,
        ResponseCreate(
            name="organic_phase",
            display_name="Organic phase",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="composition",
            order=4,
        ),
    )
    inorganic = engine.define_response(
        project_id,
        ResponseCreate(
            name="inorganic_phase",
            display_name="Inorganic phase",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="composition",
            order=5,
        ),
    )

    generated = engine.generate_combinations(
        project_id,
        CombinationGenerateRequest(
            strategy=GenerationStrategy.FULL_FACTORIAL,
            max_combinations=500,
            random_seed=seed,
        ),
    )
    combinations = sorted(generated.created, key=lambda item: item.combination_id)

    excluded = 0
    if combinations:
        engine.update_combination(
            combinations[-1].combination_id,
            CombinationUpdate(
                exclusion_status=ExclusionStatus.EXCLUDED,
                exclusion_reason="synthetic exclusion: equipment limit",
            ),
        )
        excluded += 1
        if len(combinations) > 3:
            engine.update_combination(
                combinations[0].combination_id,
                CombinationUpdate(
                    exclusion_status=ExclusionStatus.EXCLUDED,
                    exclusion_reason="synthetic exclusion: supplier constraint",
                ),
            )
            excluded += 1

    grade_labels = {level.level_id: level.label for level in grade.levels}
    additive_labels = {level.level_id: level.label for level in additive.levels}
    actual = predicted = missing = 0

    for index, combination in enumerate(combinations):
        grade_label = grade_labels[combination.factor_values[grade.factor_id]]
        additive_label = additive_labels[combination.factor_values[additive.factor_id]]
        binder_value = float(combination.factor_values[binder.factor_id])
        filler_value = float(combination.factor_values[filler.factor_id])
        temp_value = float(combination.factor_values[temperature.factor_id])

        strength_value = round(
            18.0
            + 0.45 * binder_value
            - 1.2 * filler_value
            + 0.05 * (temp_value - 120.0)
            + (1.5 if grade_label == "HIGH" else 0.0)
            + (0.8 if additive_label == "FLOW" else 0.0)
            + rng.uniform(-0.4, 0.4),
            3,
        )
        if with_measurements:
            repeats = [round(strength_value + rng.uniform(-0.25, 0.25), 3) for _ in range(3)]
            _measure(
                engine,
                combination.combination_id,
                strength.response_id,
                None,
                repeats=repeats,
                note="synthetic batch",
            )
            actual += 1

            if index % 11 == 0:
                _measure(
                    engine,
                    combination.combination_id,
                    elongation.response_id,
                    None,
                    value_type=DataValueType.MISSING,
                    missing_reason="synthetic: not measured",
                )
                missing += 1
            else:
                _measure(
                    engine,
                    combination.combination_id,
                    elongation.response_id,
                    round(120.0 - 1.4 * binder_value + 8.0 * filler_value + rng.uniform(-2.0, 2.0), 2),
                )
                actual += 1

            purity_value = min(
                100.0,
                max(
                    0.0,
                    round(88.0 + 0.15 * binder_value - 0.6 * filler_value + rng.uniform(-0.8, 0.8), 2),
                ),
            )
            _measure(engine, combination.combination_id, purity.response_id, purity_value)
            actual += 1

            cost_value = round(
                1.0 + 0.02 * binder_value + 0.15 * filler_value + 0.003 * temp_value, 3
            )
            _measure(engine, combination.combination_id, cost.response_id, cost_value)
            actual += 1

            organic_value = min(
                100.0,
                max(0.0, round(60.0 + 0.3 * binder_value - 2.0 * filler_value + rng.uniform(-1.0, 1.0), 2)),
            )
            _measure(engine, combination.combination_id, organic.response_id, organic_value)
            _measure(
                engine,
                combination.combination_id,
                inorganic.response_id,
                round(100.0 - organic_value, 2),
            )
            actual += 2

            if index % 7 == 0:
                _measure(
                    engine,
                    combination.combination_id,
                    cost.response_id,
                    round(cost_value * 1.03, 3),
                    value_type=DataValueType.PREDICTED,
                    model_version_id=SAMPLE_MODEL_ID,
                )
                predicted += 1

    snapshot_id = None
    if with_snapshot:
        snapshot = engine.create_snapshot(
            project_id, SnapshotCreateRequest(label="synthetic baseline")
        )
        snapshot_id = snapshot.snapshot_id

    return SampleProject(
        project_id=project_id,
        factor_ids={
            "binder_ratio": binder.factor_id,
            "filler_ratio": filler.factor_id,
            "process_temp": temperature.factor_id,
            "grade": grade.factor_id,
            "additive_type": additive.factor_id,
        },
        response_ids={
            "strength": strength.response_id,
            "elongation": elongation.response_id,
            "purity": purity.response_id,
            "cost_index": cost.response_id,
            "organic_phase": organic.response_id,
            "inorganic_phase": inorganic.response_id,
        },
        combination_count=len(combinations),
        included_combination_count=len(combinations) - excluded,
        actual_measurements=actual,
        predicted_measurements=predicted,
        missing_measurements=missing,
        snapshot_id=snapshot_id,
    )


__all__ = ["SampleProject", "create_sample_project", "SAMPLE_MODEL_ID", "SAMPLE_SEED"]
