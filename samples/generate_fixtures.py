"""Generate the shared synthetic dataset and mock fixtures (deterministic).

Run from the repository root:

    python3 samples/generate_fixtures.py

Outputs (all committed):
    samples/mock_fixtures/fixtures.json   full fixture set for seed + tests
    samples/mock_fixtures/r11_fixtures.json  R1.1 additive contract shapes (CO-0003)
    samples/mock_fixtures/dataset.csv     wide ACTUAL dataset
    samples/mock_fixtures/dataset.json    full JSON export (predicted included)
    samples/mock_fixtures/index.json      endpoint -> fixture key map
    samples/mock_fixtures/README.md       fixture description

The generator uses the mock engines themselves, so the fixtures are guaranteed to
load and to satisfy the frozen contract. It is not run at application start.
"""

from __future__ import annotations

import base64
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.contracts.version import CONTRACT_REVISION, CONTRACT_VERSION  # noqa: E402
from backend.api.mock.adaptive_engine import MockAdaptiveEngine  # noqa: E402
from backend.api.mock.data_engine import InMemoryDataEngine  # noqa: E402
from backend.api.mock.regression_engine import MockRegressionEngine  # noqa: E402
from backend.api.mock.store import Store  # noqa: E402
from backend.core.contracts.dto import (  # noqa: E402
    DatasetExportRequest,
    FitModelRequest,
    PreprocessingRequestInput,
    SnapshotCreateRequest,
)
from backend.core.contracts.entities import (  # noqa: E402
    ActualMeasurement,
    Combination,
    DatasetSnapshot,
    Factor,
    FactorLevel,
    JobError,
    JobStepLog,
    Measurement,
    MissingMeasurement,
    ModelVersion,
    PredictedMeasurement,
    PredictionRecord,
    Project,
    PromotionDecision,
    Response,
    SnapshotCounts,
    UpdateJob,
)
from backend.core.contracts.enums import (  # noqa: E402
    ConstraintType,
    DataValueType,
    DatasetFormat,
    ExclusionStatus,
    FactorType,
    JobStatus,
    JobStep,
    ModelLifecycleStatus,
    PromotionDecisionType,
    StepStatus,
    UpdateStrategy,
    UpdateTriggerType,
)
from backend.core.contracts.ids import combination_id as derive_combination_id  # noqa: E402
from backend.core.contracts.ids import content_hash  # noqa: E402

OUT = ROOT / "samples" / "mock_fixtures"
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

PROJECT_ID = "prj_00000000000000000001"
FACTOR_IDS = {
    "resin_ratio": "fct_00000000000000000001",
    "additive_ratio": "fct_00000000000000000002",
    "cure_temp": "fct_00000000000000000003",
    "substrate": "fct_00000000000000000004",
    "additive_type": "fct_00000000000000000005",
}
RESPONSE_IDS = {
    "viscosity": "rsp_00000000000000000001",
    "adhesion": "rsp_00000000000000000002",
    "haze": "rsp_00000000000000000003",
    "cure_conversion": "rsp_00000000000000000004",
    "organic_phase": "rsp_00000000000000000005",
    "inorganic_phase": "rsp_00000000000000000006",
    "cost_index": "rsp_00000000000000000007",
}
MODEL_V1 = "mdl_00000000000000000001"
MODEL_V2 = "mdl_00000000000000000002"
SNAPSHOT_1 = "snp_00000000000000000001"
SNAPSHOT_2 = "snp_00000000000000000002"


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def dt(offset_minutes: int = 0) -> datetime:
    return BASE + timedelta(minutes=offset_minutes)


def build_schema() -> tuple[list[Factor], list[Response]]:
    factors = [
        Factor(
            factor_id=FACTOR_IDS["resin_ratio"],
            project_id=PROJECT_ID,
            name="resin_ratio",
            display_name="수지 배합비",
            factor_type=FactorType.CONTINUOUS,
            unit="wt%",
            description="주수지 A가 전체 수지에서 차지하는 비율",
            range={"min": 30.0, "max": 60.0, "step": 5.0},
            discrete_values=[35.0, 40.0, 45.0, 50.0, 55.0, 60.0],
            order=0,
            created_at=dt(),
            updated_at=dt(),
        ),
        Factor(
            factor_id=FACTOR_IDS["additive_ratio"],
            project_id=PROJECT_ID,
            name="additive_ratio",
            display_name="첨가제 함량",
            factor_type=FactorType.CONTINUOUS,
            unit="phr",
            description="수지 100부 대비 첨가제 비율",
            range={"min": 0.5, "max": 3.0, "step": 0.25},
            discrete_values=[0.5, 1.0, 1.75, 2.5, 3.0],
            order=1,
            created_at=dt(),
            updated_at=dt(),
        ),
        Factor(
            factor_id=FACTOR_IDS["cure_temp"],
            project_id=PROJECT_ID,
            name="cure_temp",
            display_name="경화 온도",
            factor_type=FactorType.CONTINUOUS,
            unit="°C",
            description="UV 경화 후 열처리 온도",
            range={"min": 90.0, "max": 150.0, "step": 5.0},
            discrete_values=[90.0, 110.0, 120.0, 130.0, 150.0],
            order=2,
            created_at=dt(),
            updated_at=dt(),
        ),
        Factor(
            factor_id=FACTOR_IDS["substrate"],
            project_id=PROJECT_ID,
            name="substrate",
            display_name="기재",
            factor_type=FactorType.CATEGORICAL,
            description="코팅이 도포되는 기재 종류",
            levels=[
                FactorLevel(
                    level_id="lvl_00000000000000000001",
                    factor_id=FACTOR_IDS["substrate"],
                    label="PET",
                    order=0,
                ),
                FactorLevel(
                    level_id="lvl_00000000000000000002",
                    factor_id=FACTOR_IDS["substrate"],
                    label="PC",
                    order=1,
                ),
                FactorLevel(
                    level_id="lvl_00000000000000000003",
                    factor_id=FACTOR_IDS["substrate"],
                    label="GLASS",
                    order=2,
                ),
            ],
            order=3,
            created_at=dt(),
            updated_at=dt(),
        ),
        Factor(
            factor_id=FACTOR_IDS["additive_type"],
            project_id=PROJECT_ID,
            name="additive_type",
            display_name="첨가제 타입",
            factor_type=FactorType.CATEGORICAL,
            description="첨가제 패키지 종류",
            levels=[
                FactorLevel(
                    level_id="lvl_00000000000000000004",
                    factor_id=FACTOR_IDS["additive_type"],
                    label="STD",
                    order=0,
                ),
                FactorLevel(
                    level_id="lvl_00000000000000000005",
                    factor_id=FACTOR_IDS["additive_type"],
                    label="LOW_HALO",
                    order=1,
                ),
                FactorLevel(
                    level_id="lvl_00000000000000000006",
                    factor_id=FACTOR_IDS["additive_type"],
                    label="HIGH_FLOW",
                    order=2,
                ),
            ],
            order=4,
            created_at=dt(),
            updated_at=dt(),
        ),
    ]
    responses = [
        Response(
            response_id=RESPONSE_IDS["viscosity"],
            project_id=PROJECT_ID,
            name="viscosity",
            display_name="점도",
            unit="cP",
            constraint_type=ConstraintType.CONTINUOUS,
            min_value=0.0,
            description="25 °C 회전 점도",
            order=0,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["adhesion"],
            project_id=PROJECT_ID,
            name="adhesion",
            display_name="밀착력",
            unit="grade",
            constraint_type=ConstraintType.BOUNDED,
            min_value=0.0,
            max_value=5.0,
            description="크로스컷 등급 (5가 최고)",
            order=1,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["haze"],
            project_id=PROJECT_ID,
            name="haze",
            display_name="헤이즈",
            unit="%",
            constraint_type=ConstraintType.PERCENTAGE_0_100,
            description="투과 헤이즈",
            order=2,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["cure_conversion"],
            project_id=PROJECT_ID,
            name="cure_conversion",
            display_name="경화 전환율",
            unit="%",
            constraint_type=ConstraintType.PERCENTAGE_0_100,
            description="FTIR 기준 경화 전환율",
            order=3,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["organic_phase"],
            project_id=PROJECT_ID,
            name="organic_phase",
            display_name="유기상 비율",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="cured_composition",
            description="경화 후 유기상 조성",
            order=4,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["inorganic_phase"],
            project_id=PROJECT_ID,
            name="inorganic_phase",
            display_name="무기상 비율",
            unit="%",
            constraint_type=ConstraintType.SUM_100_GROUP,
            group_id="cured_composition",
            description="경화 후 무기상 조성",
            order=5,
            created_at=dt(),
            updated_at=dt(),
        ),
        Response(
            response_id=RESPONSE_IDS["cost_index"],
            project_id=PROJECT_ID,
            name="cost_index",
            display_name="원가 지수",
            unit="KRW/kg",
            constraint_type=ConstraintType.CONTINUOUS,
            min_value=0.0,
            description="배합 원가 지수",
            order=6,
            created_at=dt(),
            updated_at=dt(),
        ),
    ]
    return factors, responses


def build_combinations(factors: list[Factor]) -> list[Combination]:
    resin = factors[0]
    additive = factors[1]
    temp = factors[2]
    substrate = factors[3]
    additive_type = factors[4]
    rows = []
    seen: set[str] = set()
    for index in range(24):
        values = {
            resin.factor_id: resin.discrete_values[index % len(resin.discrete_values)],
            additive.factor_id: additive.discrete_values[(index // 2) % len(additive.discrete_values)],
            temp.factor_id: temp.discrete_values[(index * 2) % len(temp.discrete_values)],
            substrate.factor_id: substrate.levels[index % 3].level_id,
            additive_type.factor_id: additive_type.levels[(index * 3) % 3].level_id,
        }
        cid = derive_combination_id(PROJECT_ID, values)
        if cid in seen:
            continue
        seen.add(cid)
        rows.append(
            Combination(
                combination_id=cid,
                project_id=PROJECT_ID,
                factor_values=values,
                exclusion_status=(
                    ExclusionStatus.EXCLUDED if index == 23 else ExclusionStatus.INCLUDED
                ),
                exclusion_reason=(
                    "설비 점검으로 시험 제외" if index == 23 else None
                ),
                created_at=dt(index),
                updated_at=dt(index),
            )
        )
    return rows


def true_values(combo: Combination, factors: list[Factor]) -> dict[str, float]:
    by_id = {f.factor_id: f for f in factors}
    resin = float(combo.factor_values[FACTOR_IDS["resin_ratio"]])
    additive = float(combo.factor_values[FACTOR_IDS["additive_ratio"]])
    temp = float(combo.factor_values[FACTOR_IDS["cure_temp"]])
    substrate_id = str(combo.factor_values[FACTOR_IDS["substrate"]])
    additive_type_id = str(combo.factor_values[FACTOR_IDS["additive_type"]])
    substrate_label = next(
        l.label for l in by_id[FACTOR_IDS["substrate"]].levels if l.level_id == substrate_id
    )
    type_label = next(
        l.label for l in by_id[FACTOR_IDS["additive_type"]].levels if l.level_id == additive_type_id
    )
    substrate_offset = {"PET": 0.0, "PC": -1.8, "GLASS": 1.4}[substrate_label]
    type_offset = {"STD": 0.0, "LOW_HALO": -0.9, "HIGH_FLOW": 2.1}[type_label]

    viscosity = (
        980
        + 11.5 * (resin - 45)
        + 74.0 * (additive - 1.75)
        - 1.15 * (temp - 120)
        + 18.0 * substrate_offset
        + 26.0 * type_offset
    )
    adhesion = (
        3.15
        + 0.021 * (resin - 45)
        - 0.14 * (additive - 1.75)
        + 0.0035 * (temp - 120)
        + 0.09 * substrate_offset
        - 0.05 * type_offset
    )
    haze = (
        2.6
        + 0.085 * (resin - 45)
        + 0.62 * (additive - 1.75)
        + 0.4 * substrate_offset
        + 0.35 * type_offset
    )
    cure = 88.5 + 0.075 * (temp - 120) - 0.42 * (additive - 1.75) + 0.18 * type_offset
    organic = 61.5 + 0.21 * (resin - 45) - 1.7 * (additive - 1.75) + 0.6 * substrate_offset
    inorganic = 100.0 - organic
    cost = (
        4200
        + 17.5 * (resin - 45)
        + 880 * (additive - 1.75)
        + 140 * type_offset
        + 35 * substrate_offset
    )
    return {
        "viscosity": round(viscosity, 2),
        "adhesion": round(min(5.0, max(0.0, adhesion)), 2),
        "haze": round(haze, 2),
        "cure_conversion": round(min(100.0, max(0.0, cure)), 2),
        "organic_phase": round(organic, 2),
        "inorganic_phase": round(inorganic, 2),
        "cost_index": round(cost, 1),
    }


def build_measurements(
    combos: list[Combination], factors: list[Factor], responses: list[Response]
) -> list[Measurement]:
    rng = random.Random(20261201)
    measurements: list[Measurement] = []
    counter = 0
    for index, combo in enumerate(combos):
        if index >= 24:  # only 24 combos exist
            break
        values = true_values(combo, factors)
        missing_combo = index in (21, 22)
        excluded_combo = combo.exclusion_status is ExclusionStatus.EXCLUDED
        measured = dict(values)
        jitter = rng.uniform(-0.2, 0.2)
        measured["organic_phase"] = round(values["organic_phase"] + jitter, 2)
        measured["inorganic_phase"] = round(100.0 - measured["organic_phase"], 2)
        for response in responses:
            counter += 1
            mid = f"msr_{counter:020d}"
            if missing_combo or (excluded_combo and response.name != "viscosity"):
                measurements.append(
                    MissingMeasurement(
                        measurement_id=mid,
                        project_id=PROJECT_ID,
                        combination_id=combo.combination_id,
                        response_id=response.response_id,
                        value_type=DataValueType.MISSING,
                        missing_reason="시험 장비 미가동",
                        timestamp=dt(60 + index),
                        source_note="2026-12 배치",
                        created_at=dt(60 + index),
                    )
                )
                continue
            value = measured[response.name]
            repeats: list[float] = []
            if index % 6 == 0 and response.name not in {"organic_phase", "inorganic_phase"}:
                repeats = [round(value + delta, 2) for delta in (-0.05, 0.0, 0.05)]
                value = round(sum(repeats) / len(repeats), 2)
            measurements.append(
                ActualMeasurement(
                    measurement_id=mid,
                    project_id=PROJECT_ID,
                    combination_id=combo.combination_id,
                    response_id=response.response_id,
                    value_type=DataValueType.ACTUAL,
                    value=value,
                    repeats=repeats,
                    timestamp=dt(60 + index),
                    source_note="2026-12 배치",
                    created_at=dt(60 + index),
                )
            )
    return measurements


def build_snapshot(
    project: Project,
    combos: list[Combination],
    measurements: list[Measurement],
    factors: list[Factor],
    responses: list[Response],
) -> tuple[DatasetSnapshot, dict]:
    document = {
        "project": project.model_dump(mode="json"),
        "factors": [f.model_dump(mode="json") for f in factors],
        "responses": [r.model_dump(mode="json") for r in responses],
        "combinations": [c.model_dump(mode="json") for c in combos],
        "measurements": [m.model_dump(mode="json") for m in measurements],
    }
    digest = content_hash(document)
    counts = SnapshotCounts(
        factor_count=len(factors),
        response_count=len(responses),
        combination_count=len(combos),
        included_combination_count=sum(
            1 for c in combos if c.exclusion_status is ExclusionStatus.INCLUDED
        ),
        excluded_combination_count=sum(
            1 for c in combos if c.exclusion_status is ExclusionStatus.EXCLUDED
        ),
        measurement_total=len(measurements),
        measurement_actual=sum(
            1 for m in measurements if m.value_type is DataValueType.ACTUAL
        ),
        measurement_predicted=sum(
            1 for m in measurements if m.value_type is DataValueType.PREDICTED
        ),
        measurement_missing=sum(
            1 for m in measurements if m.value_type is DataValueType.MISSING
        ),
    )
    snapshot = DatasetSnapshot(
        snapshot_id=SNAPSHOT_1,
        project_id=PROJECT_ID,
        label="R1.0 synthetic baseline",
        created_at=dt(240),
        content_hash=digest,
        counts=counts,
        storage_ref=f"fixtures://{SNAPSHOT_1}",
    )
    return snapshot, document


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    project = Project(
        project_id=PROJECT_ID,
        name="AMRE 합성 배합 데이터",
        description=(
            "ADOP0003 공통 Synthetic Material Ratio Fixture. 수지/첨가제/경화 조건 5개 인자와 "
            "7개 응답(점도·밀착력·헤이즈·경화 전환율·유기/무기상·원가)으로 구성된 24개 배합."
        ),
        created_at=dt(),
        updated_at=dt(240),
    )
    factors, responses = build_schema()
    combos = build_combinations(factors)
    measurements = build_measurements(combos, factors, responses)
    snapshot, document = build_snapshot(project, combos, measurements, factors, responses)

    store = Store()
    store.projects[PROJECT_ID] = project
    for factor in factors:
        store.factors[factor.factor_id] = factor
    for response in responses:
        store.responses[response.response_id] = response
    for combo in combos:
        store.combinations[combo.combination_id] = combo
    for measurement in measurements:
        store.measurements[measurement.measurement_id] = measurement
    store.snapshots[snapshot.snapshot_id] = snapshot
    store.snapshot_payloads[snapshot.snapshot_id] = document

    data = InMemoryDataEngine(store)
    regression = MockRegressionEngine(store, data)
    adaptive = MockAdaptiveEngine(store, data, regression)

    response_ids = [RESPONSE_IDS[name] for name in RESPONSE_IDS]
    model_v1 = regression.fit_model(
        PROJECT_ID,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            snapshot_id=SNAPSHOT_1,
            test_size=0.25,
            cv_folds=3,
            preprocessing=PreprocessingRequestInput(polynomial_degree=1),
        ),
    )
    # 기존 다항 예제 유지: 별도 `polynomial` 알고리즘이 아니라 지원 알고리즘(ols) +
    # 명시적 2차항 설정으로 옮겼다. 원본 데이터·검증 의도(2차항 후보 모델)는 동일하다.
    model_v2 = regression.fit_model(
        PROJECT_ID,
        FitModelRequest(
            algorithm="ols",
            response_ids=response_ids,
            snapshot_id=SNAPSHOT_1,
            parent_model_version_id=model_v1.model_version_id,
            test_size=0.25,
            cv_folds=3,
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )

    # Fix identifiers and clear machine-specific artifact paths.
    # Timestamps are pinned to the fixture timeline so regeneration is byte-identical
    # on any machine (the engine stamps ``now`` into these records).
    def fix_model(
        model: ModelVersion,
        model_id: str,
        label: str,
        status: ModelLifecycleStatus,
        parent: str | None,
        *,
        trained_at: datetime,
    ) -> ModelVersion:
        stamped = model.model_copy(
            update={
                "model_version_id": model_id,
                "version_label": label,
                "status": status,
                "parent_model_version_id": parent,
                "artifact_path": None,
                "snapshot_id": SNAPSHOT_1,
                "promotion_decision": None,
                "trained_at": trained_at,
                "created_at": trained_at,
                "updated_at": trained_at,
                "coefficients": (
                    model.coefficients.model_copy(update={"computed_at": trained_at})
                    if model.coefficients is not None
                    else None
                ),
                "evaluation_metrics": (
                    model.evaluation_metrics.model_copy(update={"evaluated_at": trained_at})
                    if model.evaluation_metrics is not None
                    else None
                ),
            }
        )
        return stamped

    v1 = fix_model(
        model_v1, MODEL_V1, "v1", ModelLifecycleStatus.ACTIVE, None, trained_at=dt(280)
    )
    v1 = v1.model_copy(
        update={
            "promotion_decision": PromotionDecision(
                decision=PromotionDecisionType.PROMOTED,
                reason="초기 baseline 모델 승격",
                decided_at=dt(300),
                decided_by="PO",
            )
        }
    )
    v2 = fix_model(
        model_v2,
        MODEL_V2,
        "v2",
        ModelLifecycleStatus.CANDIDATE,
        MODEL_V1,
        trained_at=dt(400),
    )
    store.models[MODEL_V1] = v1
    store.models[MODEL_V2] = v2
    store.active_models[PROJECT_ID] = MODEL_V1

    # Predictions from the active model (one in-domain stored combination, one out-of-domain ad-hoc).
    from backend.core.contracts.dto import PredictRequest

    in_domain = regression.predict(
        MODEL_V1, PredictRequest(combination_id=combos[0].combination_id)
    )
    prediction = in_domain.model_copy(
        update={
            "prediction_id": "prd_00000000000000000001",
            "snapshot_id": SNAPSHOT_1,
            "predicted_at": dt(420),
        }
    )
    ad_hoc_values = {
        FACTOR_IDS["resin_ratio"]: 72.0,  # deliberately outside 30..60
        FACTOR_IDS["additive_ratio"]: 1.75,
        FACTOR_IDS["cure_temp"]: 120.0,
        FACTOR_IDS["substrate"]: "lvl_00000000000000000001",
        FACTOR_IDS["additive_type"]: "lvl_00000000000000000004",
    }
    ood = regression.predict(
        MODEL_V1,
        PredictRequest(
            factor_values=ad_hoc_values,
            response_ids=[RESPONSE_IDS["viscosity"], RESPONSE_IDS["adhesion"]],
        ),
    )
    ood = ood.model_copy(
        update={
            "prediction_id": "prd_00000000000000000002",
            "snapshot_id": SNAPSHOT_1,
            "predicted_at": dt(430),
        }
    )
    store.predictions[prediction.prediction_id] = prediction
    store.predictions[ood.prediction_id] = ood

    # PREDICTED measurements demonstrate that provenance is kept separate.
    predicted_measurements: list[Measurement] = []
    counter = 500
    for combo_index in (0, 1):
        combo = combos[combo_index]
        predicted, _, _ = regression._predict_values(  # noqa: SLF001 - fixture builder
            v1, combo.factor_values, [RESPONSE_IDS["viscosity"], RESPONSE_IDS["haze"]]
        )
        for response_name in ("viscosity", "haze"):
            counter += 1
            predicted_measurements.append(
                PredictedMeasurement(
                    measurement_id=f"msr_{counter:020d}",
                    project_id=PROJECT_ID,
                    combination_id=combo.combination_id,
                    response_id=RESPONSE_IDS[response_name],
                    value_type=DataValueType.PREDICTED,
                    value=round(predicted[RESPONSE_IDS[response_name]], 2),
                    model_version_id=MODEL_V1,
                    timestamp=dt(400 + combo_index),
                    source_note="predicted copy",
                    created_at=dt(400 + combo_index),
                )
            )

    job1 = UpdateJob(
        job_id="job_00000000000000000001",
        project_id=PROJECT_ID,
        trigger_type=UpdateTriggerType.MANUAL,
        strategy=UpdateStrategy.FULL_RETRAIN,
        status=JobStatus.SUCCEEDED,
        requested_by="PO",
        requested_at=dt(240),
        started_at=dt(250),
        finished_at=dt(300),
        snapshot_id=SNAPSHOT_1,
        candidate_model_id=MODEL_V1,
        auto_promote=True,
        progress=100.0,
        steps=[
            JobStepLog(
                step=JobStep.TRAIN_CANDIDATE,
                status=StepStatus.SUCCEEDED,
                started_at=dt(250),
                finished_at=dt(280),
                message="v1 trained",
            ),
            JobStepLog(
                step=JobStep.PROMOTE,
                status=StepStatus.SUCCEEDED,
                started_at=dt(290),
                finished_at=dt(300),
                message="v1 promoted to ACTIVE",
            ),
        ],
    )
    job2 = UpdateJob(
        job_id="job_00000000000000000002",
        project_id=PROJECT_ID,
        trigger_type=UpdateTriggerType.DATA_THRESHOLD,
        strategy=UpdateStrategy.CHALLENGER,
        status=JobStatus.SUCCEEDED,
        requested_by="adaptive-engine",
        requested_at=dt(360),
        started_at=dt(365),
        finished_at=dt(420),
        snapshot_id=SNAPSHOT_1,
        base_model_version_id=MODEL_V1,
        candidate_model_id=MODEL_V2,
        auto_promote=False,
        progress=100.0,
        notes="2차 다항 후보 생성, 승격 보류",
        steps=[
            JobStepLog(
                step=JobStep.TRAIN_CANDIDATE,
                status=StepStatus.SUCCEEDED,
                started_at=dt(365),
                finished_at=dt(400),
                message="v2 trained",
            ),
            JobStepLog(
                step=JobStep.COMPARE_MODELS,
                status=StepStatus.SUCCEEDED,
                started_at=dt(400),
                finished_at=dt(420),
                message="compare against v1",
            ),
        ],
    )
    job3 = UpdateJob(
        job_id="job_00000000000000000003",
        project_id=PROJECT_ID,
        trigger_type=UpdateTriggerType.SCHEDULED,
        strategy=UpdateStrategy.FULL_RETRAIN,
        status=JobStatus.QUEUED,
        requested_by="scheduler",
        requested_at=dt(480),
        base_model_version_id=MODEL_V1,
        auto_promote=False,
        progress=0.0,
        notes="주간 재학습 대기",
        steps=[],
    )

    # ------------------------------------------------------------------
    # R1.1 additive contract shapes (ADOP0003-CO-0003 Gate A)
    #
    # One record of each additive shape, so all four R1.1 streams parse the same
    # document instead of inventing their own. Every number comes from the rule named
    # in ``derivation`` and is marked ``synthetic``: these are contract shapes, not
    # engine evidence, and they never replace the R1.0 fixture set.
    # ------------------------------------------------------------------
    assert v1.coefficients is not None and v1.evaluation_metrics is not None
    columns = [column for entry in v1.feature_schema for column in entry.columns]
    stats = {stat.column: stat for stat in v1.feature_stats}
    n_train = min(metric.n_train for metric in v1.evaluation_metrics.response_metrics.values())
    n_features = len(columns)

    raw_terms: list[dict[str, object]] = []
    raw_intercepts: dict[str, float] = {}
    for response_id, intercept in v1.coefficients.intercept.items():
        shift = 0.0
        for term in v1.coefficients.terms:
            if term.response_id != response_id:
                continue
            stat = stats.get(term.term)
            std = stat.std if stat is not None and stat.std else 1.0
            mean = stat.mean if stat is not None else 0.0
            raw = term.coefficient / std
            raw_terms.append(
                {"term": term.term, "response_id": response_id, "coefficient": raw}
            )
            shift += raw * mean
        raw_intercepts[response_id] = intercept - shift
    raw_terms.extend(
        {"term": "intercept", "response_id": response_id, "coefficient": value}
        for response_id, value in raw_intercepts.items()
    )

    adjusted = [
        1.0 - (1.0 - metric.r2) * (n_train - 1) / (n_train - n_features - 1)
        for metric in v1.evaluation_metrics.response_metrics.values()
        if metric.r2 is not None and n_train - n_features - 1 > 0
    ]
    r11_metrics = v1.evaluation_metrics.model_copy(
        update={
            "adjusted_r2_macro": (sum(adjusted) / len(adjusted)) if adjusted else None,
            "constraint_violation_rate": 0.0,
            "interval_coverage": None,
        }
    )
    r11_model = v1.model_copy(
        update={
            "update_strategy": UpdateStrategy.FULL_RETRAIN.value,
            "training_diagnostics": {
                "n_train": n_train,
                "n_features": n_features,
                "term_count": len(v1.coefficients.terms),
                "degree": v1.preprocessing_config.polynomial_degree,
                "include_interactions": v1.preprocessing_config.include_interactions,
                "vif_max": None,
                "condition_number": None,
                "measured": False,
                "computed_by": "samples/generate_fixtures.py",
            },
            "evaluation_metrics": r11_metrics,
            "coefficients": v1.coefficients.model_copy(update={"raw_terms": raw_terms}),
        }
    )

    group = [RESPONSE_IDS["organic_phase"], RESPONSE_IDS["inorganic_phase"]]
    constrained = dict(prediction.predicted_values)
    group_total = constrained[group[0]] + constrained[group[1]]
    constrained[group[0]] = round(constrained[group[0]] / group_total * 100.0, 6)
    constrained[group[1]] = round(100.0 - constrained[group[0]], 6)
    rmse = v1.evaluation_metrics.rmse_macro or 0.0
    z = 1.959963984540054  # 0.95 two-sided normal quantile
    pi_margin = z * rmse
    ci_margin = z * rmse / math.sqrt(n_train)
    r11_prediction = PredictionRecord(
        prediction_id="prd_00000000000000000011",
        project_id=PROJECT_ID,
        model_version_id=MODEL_V1,
        snapshot_id=SNAPSHOT_1,
        combination_id=prediction.combination_id,
        input_values=prediction.input_values,
        predicted_values=constrained,
        out_of_domain_warning=None,
        constraint_violation=[],
        prediction_interval_lower={rid: value - pi_margin for rid, value in constrained.items()},
        prediction_interval_upper={rid: value + pi_margin for rid, value in constrained.items()},
        confidence_interval_lower={rid: value - ci_margin for rid, value in constrained.items()},
        confidence_interval_upper={rid: value + ci_margin for rid, value in constrained.items()},
        interval_level=0.95,
        constraint_applied={rid: "sum_100_proportional" for rid in group},
        predicted_at=dt(600),
    )

    r11_jobs = [
        UpdateJob(
            job_id="job_00000000000000000011",
            project_id=PROJECT_ID,
            trigger_type=UpdateTriggerType.DRIFT_DETECTED,
            strategy=UpdateStrategy.RLS,
            status=JobStatus.QUEUED,
            requested_by="adaptive-engine",
            requested_at=dt(600),
            base_model_version_id=MODEL_V1,
            snapshot_id=SNAPSHOT_1,
            auto_promote=False,
            idempotency_key="r11-fixture-rls-0001",
            forgetting_factor=0.995,
            progress=0.0,
            notes="R1.1 형상 픽스처 — RLS 후보 요청(실행 증거 아님)",
        ),
        UpdateJob(
            job_id="job_00000000000000000012",
            project_id=PROJECT_ID,
            trigger_type=UpdateTriggerType.DATA_THRESHOLD,
            strategy=UpdateStrategy.FORGETTING_SGD,
            status=JobStatus.QUEUED,
            requested_by="scheduler",
            requested_at=dt(610),
            base_model_version_id=MODEL_V1,
            auto_promote=False,
            idempotency_key="r11-fixture-sgd-0001",
            forgetting_factor=0.99,
            window_size=12,
            learning_rate=0.01,
            progress=0.0,
            notes="R1.1 형상 픽스처 — forgetting SGD + sliding window(실행 증거 아님)",
        ),
    ]

    # Export the canonical CSV / JSON.
    csv_result = data.export_dataset(
        PROJECT_ID, DatasetExportRequest(format=DatasetFormat.CSV, include_predicted=False)
    )
    (OUT / "dataset.csv").write_bytes(base64.b64decode(csv_result.content_base64))
    json_result = data.export_dataset(
        PROJECT_ID, DatasetExportRequest(format=DatasetFormat.JSON, include_predicted=True)
    )
    (OUT / "dataset.json").write_bytes(base64.b64decode(json_result.content_base64))

    fixtures = {
        "contract_version": "R1.0",
        "generated_at": iso(dt(600)),
        "project": project.model_dump(mode="json"),
        "active_model_version_id": MODEL_V1,
        "factors": [f.model_dump(mode="json") for f in factors],
        "responses": [r.model_dump(mode="json") for r in responses],
        "combinations": [c.model_dump(mode="json") for c in combos],
        "measurements": [
            m.model_dump(mode="json") for m in [*measurements, *predicted_measurements]
        ],
        "snapshots": [snapshot.model_dump(mode="json")],
        "models": [v1.model_dump(mode="json"), v2.model_dump(mode="json")],
        "predictions": [
            prediction.model_dump(mode="json"),
            ood.model_dump(mode="json"),
        ],
        "update_jobs": [
            job1.model_dump(mode="json"),
            job2.model_dump(mode="json"),
            job3.model_dump(mode="json"),
        ],
    }
    (OUT / "fixtures.json").write_text(
        json.dumps(fixtures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    r11_fixtures = {
        "contract_version": CONTRACT_VERSION,
        "contract_revision": CONTRACT_REVISION,
        "synthetic": True,
        "purpose": (
            "R1.1 가산 계약 형상 픽스처 — 네 스트림이 같은 문서로 파싱을 검증한다. "
            "수치는 derivation 규칙으로 계산한 형상 예시이며 엔진 성능·정확도 증거가 아니다."
        ),
        "derivation": {
            "raw_terms": (
                "β_raw = β_std / σ_column, 표준화 해제 절편 = intercept_std - Σ(β_raw·μ_column). "
                "term='intercept' 항목이 절편을 담는다."
            ),
            "prediction_interval": "point ± 1.9599639845·rmse_macro (정규근사, 레버리지 미반영)",
            "confidence_interval": "point ± 1.9599639845·rmse_macro/√n_train (평균응답 근사)",
            "group_constraint": (
                "organic_phase·inorganic_phase를 비례 배분으로 합 100에 맞추고 두 번째 값을 "
                "100-첫째로 계산"
            ),
            "adjusted_r2_macro": "1-(1-r2)·(n_train-1)/(n_train-p-1)의 응답 평균 (p=feature column 수)",
            "constraint_violation_rate": "형상 예측 1건의 제약 위반 0/1",
            "interval_coverage": "측정하지 않음(null)",
        },
        "generated_at": iso(dt(620)),
        "derived_from": {
            "model_version_id": MODEL_V1,
            "snapshot_id": SNAPSHOT_1,
            "prediction_id": prediction.prediction_id,
        },
        "models": [r11_model.model_dump(mode="json")],
        "predictions": [r11_prediction.model_dump(mode="json")],
        "update_jobs": [job.model_dump(mode="json") for job in r11_jobs],
    }
    (OUT / "r11_fixtures.json").write_text(
        json.dumps(r11_fixtures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    index = {
        "description": "ADOP0003 shared mock fixtures — endpoint to fixture key map",
        "base_url": "/api/v1",
        "fixtures": {
            "GET /meta": {"contract_version": "R1.0"},
            "GET /projects": {"items": "project"},
            "GET /projects/{project_id}": "project",
            "GET /projects/{project_id}/detail": {
                "project": "project",
                "factors": "factors",
                "responses": "responses",
            },
            "GET /projects/{project_id}/factors": "factors",
            "GET /projects/{project_id}/responses": "responses",
            "GET /projects/{project_id}/combinations": "combinations",
            "GET /projects/{project_id}/measurements": "measurements",
            "GET /projects/{project_id}/dataset/validate": "validation",
            "GET /projects/{project_id}/snapshots": "snapshots",
            "GET /projects/{project_id}/models": "models",
            "GET /models/{model_version_id}": "models[0]",
            "GET /models/{model_version_id}/coefficients": "models[0].coefficients",
            "GET /models/{model_version_id}/feature-importance": "feature_importance",
            "GET /predictions/{prediction_id}": "predictions[0]",
            "GET /projects/{project_id}/update-jobs": "update_jobs",
            "GET /update-jobs/{job_id}": "update_jobs[0]",
        },
        "readme": "README.md",
    }
    (OUT / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    readme = """# samples/mock_fixtures — ADOP0003 공통 Synthetic Material Ratio Fixture

네 에이전트(WO-0001~0004)가 같은 데이터로 개발·검증하기 위한 고정 픽스처입니다.
`python3 samples/generate_fixtures.py`로 언제든 동일하게 재생성됩니다.

## 구성

| 파일 | 내용 |
| --- | --- |
| `fixtures.json` | 프로젝트·인자 5·응답 7·배합 24·측정 168+4·스냅샷 1·모델 2·예측 2·업데이트 작업 3 |
| `r11_fixtures.json` | R1.1 가산 계약 형상 1벌 — `rls`/`forgetting_sgd` 작업과 전략 파라미터, 예측·신뢰구간과 `interval_level`, `constraint_applied`·합 100 그룹, `training_diagnostics`·`update_strategy`·`raw_terms`, 조정 R²·제약 위반율(구간 커버리지는 미측정 `null`). `synthetic: true`이며 엔진 증거가 아니다. `huber`는 모델 레코드를 꾸미지 않고 계약 enum/DTO 테스트로만 검증한다 |
| `dataset.csv` | ACTUAL/MISSING 와이드 데이터셋 (UTF-8, `__type`/`__note` 컬럼 포함) |
| `dataset.json` | 예측 포함 JSON Export 결과 |
| `index.json` | 엔드포인트 → 픽스처 키 매핑 |
| `README.md` | 이 문서 |

## 데이터 의미

- 인자: `resin_ratio`(30~60 wt%), `additive_ratio`(0.5~3.0 phr), `cure_temp`(90~150 °C), `substrate`(PET/PC/GLASS), `additive_type`(STD/LOW_HALO/HIGH_FLOW)
- 응답: `viscosity`, `adhesion`(0~5), `haze`(0~100), `cure_conversion`(0~100), `organic_phase`+`inorganic_phase`(`cured_composition` 합 100), `cost_index`
- 배합 24개 중 1개는 `excluded`(설비 점검), 2개는 전 항목 `MISSING`
- 4개 배합은 `repeats` 3회 측정, `value`는 반복 평균
- 2개 배합·2개 응답에 `PREDICTED` 측정이 함께 존재 — **ACTUAL과 절대 혼입되지 않음**
- 모델 `v1`(ACTIVE, OLS, 1차항) / `v2`(CANDIDATE, OLS + 2차항), 스냅샷 `snp_...0001`
- 예측 `prd_...0001`(정상) / `prd_...0002`(설계 영역 밖 경고 포함)

## 주의

- 이 픽스처는 **계약 검증용**이며 실제 공정 데이터가 아닙니다.
- PREDICTED 측정은 모델 평가·적합에 사용되지 않습니다.
- `r11_fixtures.json`은 R1.1 가산 계약(구간·진단·전략 파라미터)의 **형상**만 고정합니다. 수치는
  생성기 `derivation` 규칙으로 계산한 예시이며, 실제 엔진의 정확도·구간 보장 증거로 쓰지 않습니다.
- 파일을 수정하지 말고 생성기를 고쳐 재생성하세요. 생성기는 타임스탬프까지 고정하므로
  같은 입력이면 바이트 동일하게 재생성됩니다.
"""
    (OUT / "README.md").write_text(readme, encoding="utf-8")

    print(f"wrote {OUT / 'fixtures.json'}")
    print(f"models: {MODEL_V1} (ACTIVE), {MODEL_V2} (CANDIDATE)")
    print(f"measurements: {len(measurements)} base + {len(predicted_measurements)} predicted")
    print(f"dataset rows: {csv_result.row_count}")


if __name__ == "__main__":
    main()
