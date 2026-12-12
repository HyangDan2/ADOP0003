"""Reference implementation of WO-0001 (DataEngineProtocol).

This is a *mock*: deterministic, in-memory, dependency-free and intentionally
small. It exists so the API/OpenAPI contract and the frontend can be exercised
before the production WO-0001 engine lands. Behavioural rules that matter to the
contract (stable combination ids, provenance separation, immutable snapshots,
explicit dataset validation) are implemented faithfully; performance and advanced
design generation are not.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import random
from datetime import datetime, timezone
from itertools import product
from typing import Any, Iterable, Sequence

from backend.core.contracts.dto import (
    CombinationBulkResult,
    CombinationBulkUpdate,
    CombinationGenerateRequest,
    CombinationGenerateResult,
    CombinationQuery,
    CombinationUpdate,
    DatasetCoverage,
    DatasetExportRequest,
    DatasetExportResult,
    DatasetImportRequest,
    DatasetImportResult,
    DatasetValidationReport,
    FactorCreate,
    FactorLevelInput,
    FactorUpdate,
    MeasurementBulkCreate,
    MeasurementBulkResult,
    MeasurementCreate,
    MeasurementQuery,
    MeasurementUpdate,
    Page,
    ProjectCreate,
    ProjectDetail,
    ProjectSummary,
    ProjectUpdate,
    ResponseCreate,
    ResponseUpdate,
    RowError,
    SnapshotCreateRequest,
    SnapshotRestoreRequest,
    SnapshotRestoreResult,
    ValidationIssue,
)
from backend.core.contracts.entities import (
    ActualMeasurement,
    Combination,
    DatasetSnapshot,
    Factor,
    FactorLevel,
    Measurement,
    MissingMeasurement,
    PredictedMeasurement,
    Project,
    Response,
    SnapshotCounts,
)
from backend.core.contracts.enums import (
    ConstraintType,
    DataValueType,
    DatasetFormat,
    ExclusionStatus,
    FactorType,
    GenerationStrategy,
    ValidationSeverity,
)
from backend.core.contracts.errors import (
    ConflictError,
    ImportFormatError,
    InsufficientDataError,
    NotFoundError,
    ValidationError,
    detail,
    not_found,
)
from backend.core.contracts.ids import combination_id as derive_combination_id
from backend.core.contracts.ids import content_hash, new_id
from backend.core.contracts.version import SCHEMA_VERSION

from .store import Store

MAX_IMPORT_BYTES = 20 * 1024 * 1024
SUM_TOLERANCE = 1e-6


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _page(items: Sequence[Any], total: int, limit: int, offset: int) -> Page[Any]:
    return Page(items=list(items), total=total, limit=limit, offset=offset)


class InMemoryDataEngine:
    """WO-0001 reference implementation backed by :class:`Store`."""

    def __init__(self, store: Store) -> None:
        self.store = store

    # ------------------------------------------------------------------
    # internal lookups
    # ------------------------------------------------------------------
    def _project(self, project_id: str) -> Project:
        project = self.store.projects.get(project_id)
        if project is None:
            raise not_found("project", project_id)
        return project

    def _factor(self, factor_id: str) -> Factor:
        factor = self.store.factors.get(factor_id)
        if factor is None:
            raise not_found("factor", factor_id)
        return factor

    def _response(self, response_id: str) -> Response:
        response = self.store.responses.get(response_id)
        if response is None:
            raise not_found("response", response_id)
        return response

    def _combination(self, combination_id: str) -> Combination:
        combination = self.store.combinations.get(combination_id)
        if combination is None:
            raise not_found("combination", combination_id)
        return combination

    # ------------------------------------------------------------------
    # projects
    # ------------------------------------------------------------------
    def create_project(self, payload: ProjectCreate) -> Project:
        now = utcnow()
        project = Project(
            project_id=new_id("prj"),
            name=payload.name,
            description=payload.description,
            created_at=now,
            updated_at=now,
        )
        with self.store.lock:
            self.store.projects[project.project_id] = project
        return project

    def get_project(self, project_id: str) -> Project:
        return self._project(project_id)

    def get_project_detail(self, project_id: str) -> ProjectDetail:
        project = self._project(project_id)
        return ProjectDetail(
            project=project,
            factors=self.list_factors(project_id),
            responses=self.list_responses(project_id),
            counts=self._counts(project_id),
        )

    def list_projects(
        self, *, limit: int = 50, offset: int = 0, include_archived: bool = False
    ) -> Page[ProjectSummary]:
        projects = sorted(self.store.projects.values(), key=lambda p: p.created_at)
        if not include_archived:
            projects = [p for p in projects if not p.is_archived]
        total = len(projects)
        window = projects[offset : offset + limit]
        summaries: list[ProjectSummary] = []
        for project in window:
            counts = self._counts(project.project_id)
            active = self.store.active_models.get(project.project_id)
            summaries.append(
                ProjectSummary(
                    project_id=project.project_id,
                    name=project.name,
                    description=project.description,
                    is_archived=project.is_archived,
                    factor_count=counts.factor_count,
                    response_count=counts.response_count,
                    combination_count=counts.combination_count,
                    included_combination_count=counts.included_combination_count,
                    actual_measurement_count=counts.measurement_actual,
                    active_model_version_id=active,
                    updated_at=project.updated_at,
                )
            )
        return _page(summaries, total, limit, offset)

    def update_project(self, project_id: str, payload: ProjectUpdate) -> Project:
        project = self._project(project_id)
        changes = {
            key: value
            for key, value in payload.model_dump(exclude_unset=True).items()
            if value is not None
        }
        updated = project.model_copy(update={**changes, "updated_at": utcnow()})
        with self.store.lock:
            self.store.projects[project_id] = updated
        return updated

    def delete_project(self, project_id: str) -> None:
        self._project(project_id)
        with self.store.lock:
            factor_ids = {f.factor_id for f in self.store.factors_of(project_id)}
            response_ids = {r.response_id for r in self.store.responses_of(project_id)}
            combo_ids = {c.combination_id for c in self.store.combinations_of(project_id)}
            self.store.factors = {
                k: v for k, v in self.store.factors.items() if k not in factor_ids
            }
            self.store.responses = {
                k: v for k, v in self.store.responses.items() if k not in response_ids
            }
            self.store.combinations = {
                k: v for k, v in self.store.combinations.items() if k not in combo_ids
            }
            self.store.measurements = {
                k: v for k, v in self.store.measurements.items() if v.project_id != project_id
            }
            snapshot_ids = {
                k for k, v in self.store.snapshots.items() if v.project_id == project_id
            }
            for snapshot_id in snapshot_ids:
                self.store.snapshots.pop(snapshot_id, None)
                self.store.snapshot_payloads.pop(snapshot_id, None)
            model_ids = {k for k, v in self.store.models.items() if v.project_id == project_id}
            for model_id in model_ids:
                self.store.models.pop(model_id, None)
                self.store.artifacts.pop(model_id, None)
            self.store.predictions = {
                k: v for k, v in self.store.predictions.items() if v.project_id != project_id
            }
            self.store.jobs = {k: v for k, v in self.store.jobs.items() if v.project_id != project_id}
            self.store.active_models.pop(project_id, None)
            self.store.projects.pop(project_id, None)

    # ------------------------------------------------------------------
    # schema
    # ------------------------------------------------------------------
    def define_factor(self, project_id: str, payload: FactorCreate) -> Factor:
        self._project(project_id)
        with self.store.lock:
            existing = {f.name for f in self.store.factors_of(project_id)}
            if payload.name in existing:
                raise ConflictError(
                    f"factor name {payload.name!r} already exists in this project",
                    details=[detail("name", "duplicate factor name")],
                )
            factor_id = new_id("fct")
            now = utcnow()
            levels = [
                FactorLevel(
                    level_id=level.level_id or new_id("lvl"),
                    factor_id=factor_id,
                    label=level.label,
                    description=level.description,
                    order=level.order if level.level_id else index,
                )
                for index, level in enumerate(payload.levels)
            ]
            factor = Factor(
                factor_id=factor_id,
                project_id=project_id,
                name=payload.name,
                display_name=payload.normalised_display_name(),
                factor_type=payload.factor_type,
                unit=payload.unit,
                description=payload.description,
                levels=levels,
                range=payload.range,
                discrete_values=payload.discrete_values,
                order=payload.order,
                created_at=now,
                updated_at=now,
            )
            self.store.factors[factor_id] = factor
        return factor

    def update_factor(self, factor_id: str, payload: FactorUpdate) -> Factor:
        factor = self._factor(factor_id)
        changes = payload.model_dump(exclude_unset=True)
        if "levels" in changes and changes["levels"] is not None:
            changes["levels"] = [
                FactorLevel(
                    level_id=level.level_id or new_id("lvl"),
                    factor_id=factor.factor_id,
                    label=level.label,
                    description=level.description,
                    order=level.order if level.level_id else index,
                )
                for index, level in enumerate(payload.levels or [])
            ]
            removed = {lvl.level_id for lvl in factor.levels} - {
                lvl.level_id for lvl in changes["levels"]
            }
            if removed:
                used = {
                    c.combination_id
                    for c in self.store.combinations_of(factor.project_id)
                    if any(value in removed for value in c.factor_values.values())
                }
                if used:
                    raise ConflictError(
                        "cannot remove a level that existing combinations use",
                        details=[detail("levels", f"{len(used)} combination(s) still reference it")],
                    )
        for key in ("unit", "description", "display_name", "name"):
            if key in changes and changes[key] is None:
                changes.pop(key)
        updated = factor.model_copy(update={**changes, "updated_at": utcnow()})
        with self.store.lock:
            self.store.factors[factor_id] = updated
        return updated

    def delete_factor(self, factor_id: str) -> None:
        factor = self._factor(factor_id)
        combos = self.store.combinations_of(factor.project_id)
        if combos:
            raise ConflictError(
                "delete the combinations before deleting a factor",
                details=[detail("factor_id", f"{len(combos)} combination(s) exist")],
            )
        if any(factor.factor_id in {e.factor_id for e in m.feature_schema} for m in self.store.models.values()):
            raise ConflictError("a model version references this factor; archive it instead")
        with self.store.lock:
            self.store.factors.pop(factor_id, None)

    def list_factors(self, project_id: str) -> list[Factor]:
        self._project(project_id)
        return self.store.factors_of(project_id)

    def define_response(self, project_id: str, payload: ResponseCreate) -> Response:
        self._project(project_id)
        with self.store.lock:
            existing = {r.name for r in self.store.responses_of(project_id)}
            if payload.name in existing:
                raise ConflictError(
                    f"response name {payload.name!r} already exists in this project",
                    details=[detail("name", "duplicate response name")],
                )
            now = utcnow()
            response = Response(
                response_id=new_id("rsp"),
                project_id=project_id,
                name=payload.name,
                display_name=payload.normalised_display_name(),
                unit=payload.unit,
                constraint_type=payload.constraint_type,
                min_value=payload.min_value,
                max_value=payload.max_value,
                group_id=payload.group_id,
                target_value=payload.target_value,
                description=payload.description,
                order=payload.order,
                created_at=now,
                updated_at=now,
            )
            self.store.responses[response.response_id] = response
        return response

    def update_response(self, response_id: str, payload: ResponseUpdate) -> Response:
        response = self._response(response_id)
        changes = payload.model_dump(exclude_unset=True)
        for key in ("unit", "description", "target_value", "display_name"):
            if key in changes and changes[key] is None and key != "target_value":
                changes.pop(key)
        updated = response.model_copy(update={**changes, "updated_at": utcnow()})
        with self.store.lock:
            self.store.responses[response_id] = updated
        return updated

    def delete_response(self, response_id: str) -> None:
        response = self._response(response_id)
        if any(m.response_id == response_id for m in self.store.measurements.values()):
            raise ConflictError("delete the measurements before deleting a response")
        if any(response_id in {e.response_id for e in m.response_schema} for m in self.store.models.values()):
            raise ConflictError("a model version references this response; archive it instead")
        with self.store.lock:
            self.store.responses.pop(response_id, None)

    def list_responses(self, project_id: str) -> list[Response]:
        self._project(project_id)
        return self.store.responses_of(project_id)

    # ------------------------------------------------------------------
    # design
    # ------------------------------------------------------------------
    def generate_combinations(
        self, project_id: str, payload: CombinationGenerateRequest
    ) -> CombinationGenerateResult:
        self._project(project_id)
        factors = self.list_factors(project_id)
        if not factors:
            raise ValidationError("define at least one factor before generating a design")
        if payload.strategy is GenerationStrategy.CUSTOM:
            raise ValidationError(
                "custom designs are registered through POST /projects/{id}/dataset/import"
            )

        values_per_factor = [self._candidate_values(f) for f in factors]
        grid = list(product(*values_per_factor))
        candidate_count = len(grid)
        truncated = False
        rng = random.Random(payload.random_seed)
        if payload.strategy is GenerationStrategy.FULL_FACTORIAL:
            if len(grid) > payload.max_combinations:
                grid = grid[: payload.max_combinations]
                truncated = True
        elif payload.strategy in (GenerationStrategy.RANDOM, GenerationStrategy.LATIN_HYPERCUBE):
            grid = self._sampled_design(
                factors, values_per_factor, payload.strategy, payload.max_combinations, rng
            )

        created: list[Combination] = []
        skipped = 0
        now = utcnow()
        with self.store.lock:
            for values in grid:
                factor_values = {
                    factor.factor_id: value for factor, value in zip(factors, values)
                }
                cid = derive_combination_id(project_id, factor_values)
                existing = self.store.combinations.get(cid)
                if existing is not None:
                    skipped += 1
                    if payload.skip_existing:
                        continue
                    if payload.keep_exclusions and existing.exclusion_status is ExclusionStatus.EXCLUDED:
                        continue
                    updated = existing.model_copy(
                        update={
                            "exclusion_status": ExclusionStatus.INCLUDED,
                            "exclusion_reason": None,
                            "updated_at": now,
                        }
                    )
                    self.store.combinations[cid] = updated
                    continue
                combination = Combination(
                    combination_id=cid,
                    project_id=project_id,
                    factor_values=factor_values,
                    created_at=now,
                    updated_at=now,
                )
                self.store.combinations[cid] = combination
                created.append(combination)
        return CombinationGenerateResult(
            project_id=project_id,
            strategy=payload.strategy,
            candidates=candidate_count,
            created=created,
            skipped_existing=skipped,
            truncated=truncated,
            generated_at=now,
        )

    def _candidate_values(self, factor: Factor) -> list[Any]:
        if factor.factor_type is FactorType.CATEGORICAL:
            return [level.level_id for level in factor.levels]
        if factor.discrete_values:
            return list(factor.discrete_values)
        rng = factor.range
        assert rng is not None
        if rng.step:
            count = int(math.floor((rng.max - rng.min) / rng.step + 1e-9)) + 1
            if count <= 50:
                return [round(rng.min + i * rng.step, 10) for i in range(count)]
        return [rng.min, rng.max]

    def _sampled_design(
        self,
        factors: list[Factor],
        values_per_factor: Sequence[Sequence[Any]],
        strategy: GenerationStrategy,
        count: int,
        rng: random.Random,
    ) -> list[tuple[Any, ...]]:
        rows: list[tuple[Any, ...]] = []
        if strategy is GenerationStrategy.LATIN_HYPERCUBE:
            columns: list[list[Any]] = []
            for factor, values in zip(factors, values_per_factor):
                if factor.factor_type is FactorType.CATEGORICAL:
                    columns.append([rng.choice(list(values)) for _ in range(count)])
                else:
                    rng_range = factor.range
                    assert rng_range is not None
                    points: list[float] = []
                    for i in range(count):
                        fraction = (i + rng.random()) / count
                        points.append(round(rng_range.min + fraction * (rng_range.max - rng_range.min), 10))
                    rng.shuffle(points)
                    columns.append(points)
            rows = list(zip(*columns))
        else:
            seen: set[tuple[Any, ...]] = set()
            attempts = 0
            while len(rows) < count and attempts < count * 20:
                attempts += 1
                row = tuple(rng.choice(list(values)) for values in values_per_factor)
                if row in seen:
                    continue
                seen.add(row)
                rows.append(row)
        return rows

    def query_combinations(self, project_id: str, query: CombinationQuery) -> Page[Combination]:
        self._project(project_id)
        combos = self.store.combinations_of(project_id)
        if query.exclusion_status is not None:
            combos = [c for c in combos if c.exclusion_status is query.exclusion_status]
        if query.search:
            needle = query.search.lower()
            labels = self._level_labels(project_id)
            filtered = []
            for combo in combos:
                haystack = [combo.combination_id]
                for value in combo.factor_values.values():
                    haystack.append(labels.get(value, str(value)))
                if needle in " ".join(haystack).lower():
                    filtered.append(combo)
            combos = filtered
        combos = sorted(combos, key=lambda c: (c.updated_at, c.combination_id), reverse=True)
        total = len(combos)
        return _page(combos[query.offset : query.offset + query.limit], total, query.limit, query.offset)

    def _level_labels(self, project_id: str) -> dict[str, str]:
        labels: dict[str, str] = {}
        for factor in self.store.factors_of(project_id):
            for level in factor.levels:
                labels[level.level_id] = level.label
        return labels

    def get_combination(self, combination_id: str) -> Combination:
        return self._combination(combination_id)

    def update_combination(self, combination_id: str, payload: CombinationUpdate) -> Combination:
        combination = self._combination(combination_id)
        updated = combination.model_copy(
            update={
                "exclusion_status": payload.exclusion_status,
                "exclusion_reason": payload.exclusion_reason,
                "updated_at": utcnow(),
            }
        )
        with self.store.lock:
            self.store.combinations[combination_id] = updated
        return updated

    def bulk_update_combinations(self, payload: CombinationBulkUpdate) -> CombinationBulkResult:
        updated: list[Combination] = []
        missing: list[str] = []
        now = utcnow()
        with self.store.lock:
            for cid in payload.combination_ids:
                combination = self.store.combinations.get(cid)
                if combination is None:
                    missing.append(cid)
                    continue
                changed = combination.model_copy(
                    update={
                        "exclusion_status": payload.exclusion_status,
                        "exclusion_reason": payload.exclusion_reason,
                        "updated_at": now,
                    }
                )
                self.store.combinations[cid] = changed
                updated.append(changed)
        return CombinationBulkResult(updated=updated, not_found=missing)

    def delete_combination(self, combination_id: str) -> None:
        self._combination(combination_id)
        with self.store.lock:
            self.store.combinations.pop(combination_id, None)
            measurement_ids = [
                k for k, m in self.store.measurements.items() if m.combination_id == combination_id
            ]
            for measurement_id in measurement_ids:
                self.store.measurements.pop(measurement_id, None)

    # ------------------------------------------------------------------
    # measurements
    # ------------------------------------------------------------------
    def register_measurement(self, combination_id: str, payload: MeasurementCreate) -> Measurement:
        combination = self._combination(combination_id)
        response = self._response(payload.response_id)
        if response.project_id != combination.project_id:
            raise ValidationError("response and combination belong to different projects")
        measurement = self._build_measurement(combination, response, payload)
        with self.store.lock:
            if payload.value_type is DataValueType.ACTUAL:
                duplicate = next(
                    (
                        m
                        for m in self.store.measurements.values()
                        if m.combination_id == combination_id
                        and m.response_id == response.response_id
                        and m.value_type is DataValueType.ACTUAL
                    ),
                    None,
                )
                if duplicate is not None:
                    raise ConflictError(
                        "an ACTUAL measurement already exists for this combination and response",
                        details=[detail("combination_id", duplicate.measurement_id)],
                    )
            self.store.measurements[measurement.measurement_id] = measurement
        return measurement

    def _build_measurement(
        self, combination: Combination, response: Response, payload: MeasurementCreate
    ) -> Measurement:
        now = utcnow()
        value = payload.value
        if payload.value_type is DataValueType.ACTUAL and value is None and payload.repeats:
            value = sum(payload.repeats) / len(payload.repeats)
        if payload.value_type is DataValueType.PREDICTED:
            model = self.store.models.get(payload.model_version_id or "")
            if model is None:
                raise not_found("model_version", payload.model_version_id or "")
            if model.project_id != combination.project_id:
                raise ValidationError("model version belongs to another project")
            if response.response_id not in {entry.response_id for entry in model.response_schema}:
                raise ValidationError("the model version does not predict this response")
        common = dict(
            measurement_id=new_id("msr"),
            project_id=combination.project_id,
            combination_id=combination.combination_id,
            response_id=response.response_id,
            repeats=list(payload.repeats),
            timestamp=payload.timestamp or now,
            source_note=payload.source_note,
            created_at=now,
        )
        if payload.value_type is DataValueType.ACTUAL:
            if value is None:
                raise ValidationError("an ACTUAL measurement requires a value")
            return ActualMeasurement(value=value, value_type=DataValueType.ACTUAL, **common)
        if payload.value_type is DataValueType.PREDICTED:
            if value is None:
                raise ValidationError("a PREDICTED measurement requires a value")
            if not payload.model_version_id:
                raise ValidationError("a PREDICTED measurement requires model_version_id")
            return PredictedMeasurement(
                value=value,
                value_type=DataValueType.PREDICTED,
                model_version_id=payload.model_version_id,
                **common,
            )
        return MissingMeasurement(
            value_type=DataValueType.MISSING,
            missing_reason=payload.missing_reason,
            **common,
        )

    def register_measurements(
        self, project_id: str, payload: MeasurementBulkCreate
    ) -> MeasurementBulkResult:
        self._project(project_id)
        created: list[Measurement] = []
        errors: list[RowError] = []
        for index, row in enumerate(payload.rows):
            try:
                combination = self._combination(row.combination_id)
                if combination.project_id != project_id:
                    raise ValidationError("combination belongs to another project")
                response = self._response(row.response_id)
                if response.project_id != project_id:
                    raise ValidationError("response belongs to another project")
                created.append(self.register_measurement(row.combination_id, row))
            except Exception as exc:  # noqa: BLE001 - row-level report
                if not payload.continue_on_error:
                    raise
                errors.append(
                    RowError(row_index=index, code=type(exc).__name__, message=str(exc))
                )
        return MeasurementBulkResult(created=created, errors=errors, committed=len(created))

    def update_measurement(self, measurement_id: str, payload: MeasurementUpdate) -> Measurement:
        measurement = self.store.measurements.get(measurement_id)
        if measurement is None:
            raise not_found("measurement", measurement_id)
        changes = payload.model_dump(exclude_unset=True)
        if measurement.value_type is DataValueType.MISSING and (
            "value" in changes and changes["value"] is not None
        ):
            raise ValidationError("a MISSING measurement cannot carry value")
        value = changes.get("value", measurement.value)
        repeats = changes.get("repeats", measurement.repeats)
        if measurement.value_type is DataValueType.ACTUAL and value is None and repeats:
            value = sum(repeats) / len(repeats)
        updates = {
            "source_note": changes.get("source_note", measurement.source_note),
            "repeats": list(repeats or []),
        }
        if measurement.value_type is not DataValueType.MISSING:
            if value is None:
                raise ValidationError("this measurement requires a value")
            updates["value"] = value
        updated = measurement.model_copy(update=updates)
        with self.store.lock:
            self.store.measurements[measurement_id] = updated
        return updated

    def delete_measurement(self, measurement_id: str) -> None:
        if measurement_id not in self.store.measurements:
            raise not_found("measurement", measurement_id)
        with self.store.lock:
            self.store.measurements.pop(measurement_id, None)

    def query_measurements(self, project_id: str, query: MeasurementQuery) -> Page[Measurement]:
        self._project(project_id)
        rows = self.store.measurements_of(project_id)
        if query.response_id:
            rows = [m for m in rows if m.response_id == query.response_id]
        if query.value_type is not None:
            rows = [m for m in rows if m.value_type is query.value_type]
        rows = sorted(rows, key=lambda m: (m.created_at, m.measurement_id), reverse=True)
        total = len(rows)
        return _page(rows[query.offset : query.offset + query.limit], total, query.limit, query.offset)

    # ------------------------------------------------------------------
    # dataset transfer
    # ------------------------------------------------------------------
    def import_dataset(self, project_id: str, payload: DatasetImportRequest) -> DatasetImportResult:
        project = self._project(project_id)
        raw = self._decode(payload.data_base64)
        factors = self.list_factors(project_id)
        responses = self.list_responses(project_id)
        if not factors or not responses:
            raise ValidationError("define factors and responses before importing a dataset")

        if payload.format is DatasetFormat.CSV:
            rows = self._read_csv(raw)
        elif payload.format is DatasetFormat.XLSX:
            rows = self._read_xlsx(raw)
        else:
            rows = self._read_json(raw)

        issues: list[ValidationIssue] = []
        imported_combos: list[Combination] = []
        parsed_measurements: list[tuple[str, MeasurementCreate]] = []
        skipped = 0
        now = utcnow()
        factor_by_name = {f.name: f for f in factors}
        response_by_name = {r.name: r for r in responses}
        mapping = {src: dst for src, dst in payload.column_mapping.items()}

        for row_index, row in enumerate(rows):
            mapped = {mapping.get(key, key): value for key, value in row.items()}
            values: dict[str, Any] = {}
            row_ok = True
            for name, factor in factor_by_name.items():
                if name not in mapped or mapped[name] in (None, ""):
                    issues.append(
                        ValidationIssue(
                            code="missing_factor_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: factor {name!r} is missing",
                            factor_id=factor.factor_id,
                            row_index=row_index,
                        )
                    )
                    row_ok = False
                    continue
                try:
                    values[factor.factor_id] = self._coerce_factor_value(factor, mapped[name])
                except ValueError as exc:
                    issues.append(
                        ValidationIssue(
                            code="invalid_factor_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: {exc}",
                            factor_id=factor.factor_id,
                            row_index=row_index,
                        )
                    )
                    row_ok = False
            if not row_ok:
                skipped += 1
                continue
            cid = derive_combination_id(project_id, values)
            existing = self.store.combinations.get(cid)
            if existing is None:
                combo = Combination(
                    combination_id=cid,
                    project_id=project_id,
                    factor_values=values,
                    created_at=now,
                    updated_at=now,
                )
            else:
                combo = existing
            imported_combos.append(combo)

            for name, response in response_by_name.items():
                if name not in mapped:
                    continue
                raw_value = mapped.get(name)
                type_key = f"{name}__type"
                value_type = str(mapped.get(type_key) or ("ACTUAL" if raw_value not in (None, "") else "MISSING")).upper()
                if value_type not in {t.value for t in DataValueType}:
                    issues.append(
                        ValidationIssue(
                            code="invalid_value_type",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: unknown value type {value_type!r}",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    continue
                note = str(mapped.get(f"{name}__note") or "")
                model_id = str(mapped.get(f"{name}__model") or "") or None
                if raw_value in (None, "") and value_type != "MISSING":
                    issues.append(
                        ValidationIssue(
                            code="missing_value",
                            severity=ValidationSeverity.WARNING,
                            message=f"row {row_index}: {name} has no value; recorded as MISSING",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    value_type = "MISSING"
                if value_type == "PREDICTED" and not model_id:
                    issues.append(
                        ValidationIssue(
                            code="predicted_row_without_model",
                            severity=ValidationSeverity.INFO,
                            message=f"row {row_index}: PREDICTED {name} has no model reference; skipped",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    continue
                parsed_measurements.append(
                    (
                        cid,
                        MeasurementCreate(
                            response_id=response.response_id,
                            value_type=DataValueType(value_type),
                            value=None if raw_value in (None, "") else float(raw_value),
                            source_note=note[:200],
                            model_version_id=model_id,
                        ),
                    )
                )

        if payload.dry_run:
            return DatasetImportResult(
                project_id=project_id,
                dry_run=True,
                imported_combinations=len({c.combination_id for c in imported_combos}),
                imported_measurements=len(parsed_measurements),
                skipped_rows=skipped,
                validation=self.validate_dataset(project_id),
                snapshot=None,
            )

        with self.store.lock:
            for combo in imported_combos:
                self.store.combinations.setdefault(combo.combination_id, combo)
            for cid, measurement_payload in parsed_measurements:
                combo = self.store.combinations.get(cid)
                response = self.store.responses.get(measurement_payload.response_id)
                if combo is None or response is None:
                    continue
                duplicate = any(
                    m.combination_id == cid
                    and m.response_id == response.response_id
                    and m.value_type is DataValueType.ACTUAL
                    for m in self.store.measurements.values()
                )
                if duplicate and measurement_payload.value_type is DataValueType.ACTUAL:
                    skipped += 1
                    continue
                measurement = self._build_measurement(combo, response, measurement_payload)
                self.store.measurements[measurement.measurement_id] = measurement

        snapshot = None
        if payload.create_snapshot:
            snapshot = self.create_snapshot(
                project_id, SnapshotCreateRequest(label=f"import {now.date().isoformat()}")
            )
        report = self.validate_dataset(project_id)
        return DatasetImportResult(
            project_id=project_id,
            dry_run=False,
            imported_combinations=len({c.combination_id for c in imported_combos}),
            imported_measurements=len(parsed_measurements),
            skipped_rows=skipped,
            validation=report,
            snapshot=snapshot,
        )

    def _decode(self, data_base64: str) -> bytes:
        try:
            raw = base64.b64decode(data_base64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ImportFormatError("data_base64 is not valid base64") from exc
        if len(raw) > MAX_IMPORT_BYTES:
            raise ImportFormatError("import payload exceeds 20 MiB")
        if not raw:
            raise ImportFormatError("import payload is empty")
        return raw

    def _read_csv(self, raw: bytes) -> list[dict[str, Any]]:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ImportFormatError("CSV must be UTF-8 encoded") from exc
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ImportFormatError("CSV has no header row")
        return [dict(row) for row in reader]

    def _read_xlsx(self, raw: bytes) -> list[dict[str, Any]]:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover
            raise ImportFormatError("openpyxl is not installed") from exc
        try:
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            raise ImportFormatError("XLSX could not be parsed") from exc
        sheet = workbook.active
        rows: list[dict[str, Any]] = []
        header: list[str] | None = None
        for row in sheet.iter_rows(values_only=True):
            if header is None:
                header = [str(cell) if cell is not None else "" for cell in row]
                continue
            rows.append({header[i]: row[i] if i < len(row) else None for i in range(len(header))})
        workbook.close()
        return rows

    def _read_json(self, raw: bytes) -> list[dict[str, Any]]:
        try:
            document = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ImportFormatError("JSON dataset is not valid JSON") from exc
        if isinstance(document, list):
            return [dict(row) for row in document]
        if isinstance(document, dict) and isinstance(document.get("rows"), list):
            return [dict(row) for row in document["rows"]]
        if isinstance(document, dict) and isinstance(document.get("combinations"), list):
            rows: list[dict[str, Any]] = []
            for combo in document["combinations"]:
                row: dict[str, Any] = {}
                for key, value in (combo.get("factor_values") or {}).items():
                    row[key] = value
                for measurement in combo.get("measurements") or []:
                    name = measurement.get("response") or measurement.get("response_id")
                    if not name:
                        continue
                    row[name] = measurement.get("value")
                    if measurement.get("value_type"):
                        row[f"{name}__type"] = measurement["value_type"]
                    if measurement.get("source_note"):
                        row[f"{name}__note"] = measurement["source_note"]
                rows.append(row)
            return rows
        raise ImportFormatError("JSON dataset must contain 'rows' or 'combinations'")

    def _coerce_factor_value(self, factor: Factor, value: Any) -> Any:
        if factor.factor_type is FactorType.CATEGORICAL:
            text = str(value).strip()
            for level in factor.levels:
                if text == level.level_id or text == level.label:
                    return level.level_id
            raise ValueError(f"{text!r} is not a level of factor {factor.name!r}")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{value!r} is not numeric for factor {factor.name!r}") from exc
        if factor.range and not factor.range.contains(number):
            raise ValueError(
                f"{number} is outside the range of factor {factor.name!r}"
                f" ({factor.range.min}..{factor.range.max})"
            )
        return number

    def export_dataset(self, project_id: str, payload: DatasetExportRequest) -> DatasetExportResult:
        project = self._project(project_id)
        factors = self.list_factors(project_id)
        responses = self.list_responses(project_id)
        combos = [
            c
            for c in self.store.combinations_of(project_id)
            if payload.include_excluded or c.exclusion_status is ExclusionStatus.INCLUDED
        ]
        combos.sort(key=lambda c: c.combination_id)
        measurements = self.store.measurements_of(project_id)
        by_combo: dict[str, list[Measurement]] = {}
        for measurement in measurements:
            if measurement.value_type is DataValueType.PREDICTED and not payload.include_predicted:
                continue
            by_combo.setdefault(measurement.combination_id, []).append(measurement)

        rows: list[dict[str, Any]] = []
        for combo in combos:
            row: dict[str, Any] = {
                "combination_id": combo.combination_id,
                "exclusion_status": combo.exclusion_status.value,
                "exclusion_reason": combo.exclusion_reason or "",
            }
            for factor in factors:
                value = combo.factor_values.get(factor.factor_id)
                if isinstance(value, str):
                    label = next((l.label for l in factor.levels if l.level_id == value), value)
                    row[factor.name] = label
                else:
                    row[factor.name] = value
            for response in responses:
                match = next(
                    (
                        m
                        for m in by_combo.get(combo.combination_id, [])
                        if m.response_id == response.response_id
                    ),
                    None,
                )
                row[response.name] = match.value if match else ""
                row[f"{response.name}__type"] = match.value_type.value if match else "MISSING"
                row[f"{response.name}__model"] = match.model_version_id if match else ""
                row[f"{response.name}__note"] = match.source_note if match else ""
            rows.append(row)

        now = utcnow()
        if payload.format is DatasetFormat.CSV:
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()) if rows else ["combination_id"])
            writer.writeheader()
            writer.writerows(rows)
            content = buffer.getvalue().encode("utf-8")
            filename = f"{project.name.replace(' ', '_')}_{now.date().isoformat()}.csv"
        elif payload.format is DatasetFormat.XLSX:
            from openpyxl import Workbook

            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "dataset"
            if rows:
                sheet.append(list(rows[0].keys()))
                for row in rows:
                    sheet.append(list(row.values()))
            else:
                sheet.append(["combination_id"])
            buffer = io.BytesIO()
            workbook.save(buffer)
            content = buffer.getvalue()
            filename = f"{project.name.replace(' ', '_')}_{now.date().isoformat()}.xlsx"
        else:
            document = {
                "schema_version": SCHEMA_VERSION,
                "contract_version": "R1.0",
                "project": project.model_dump(mode="json"),
                "factors": [f.model_dump(mode="json") for f in factors],
                "responses": [r.model_dump(mode="json") for r in responses],
                "rows": rows,
            }
            content = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
            filename = f"{project.name.replace(' ', '_')}_{now.date().isoformat()}.json"

        return DatasetExportResult(
            project_id=project_id,
            format=payload.format,
            filename=filename,
            content_base64=base64.b64encode(content).decode("ascii"),
            sha256=hashlib.sha256(content).hexdigest(),
            row_count=len(rows),
            exported_at=now,
        )

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    def validate_dataset(
        self, project_id: str, *, snapshot_id: str | None = None
    ) -> DatasetValidationReport:
        project = self._project(project_id)
        factors = self.list_factors(project_id)
        responses = self.list_responses(project_id)
        combos = self.store.combinations_of(project_id)
        measurements = self.store.measurements_of(project_id)
        issues: list[ValidationIssue] = []
        now = utcnow()

        if not factors:
            issues.append(
                ValidationIssue(
                    code="no_factors",
                    severity=ValidationSeverity.ERROR,
                    message="project has no factors",
                )
            )
        if not responses:
            issues.append(
                ValidationIssue(
                    code="no_responses",
                    severity=ValidationSeverity.ERROR,
                    message="project has no responses",
                )
            )

        factor_by_id = {f.factor_id: f for f in factors}
        response_by_id = {r.response_id: r for r in responses}
        levels_by_factor = {
            f.factor_id: {level.level_id: level for level in f.levels} for f in factors
        }
        by_combo: dict[str, list[Measurement]] = {}
        for measurement in measurements:
            by_combo.setdefault(measurement.combination_id, []).append(measurement)

        group_values: dict[tuple[str, str], dict[str, float]] = {}
        actual_combo_ids: set[str] = set()
        for combo in combos:
            combo_actual = 0
            missing_values = 0
            for factor_id, value in combo.factor_values.items():
                factor = factor_by_id.get(factor_id)
                if factor is None:
                    issues.append(
                        ValidationIssue(
                            code="unknown_factor",
                            severity=ValidationSeverity.ERROR,
                            message="combination references a deleted factor",
                            combination_id=combo.combination_id,
                            factor_id=factor_id,
                        )
                    )
                    continue
                if factor.factor_type is FactorType.CATEGORICAL:
                    if not isinstance(value, str) or value not in levels_by_factor[factor_id]:
                        issues.append(
                            ValidationIssue(
                                code="unknown_level",
                                severity=ValidationSeverity.ERROR,
                                message=f"value {value!r} is not a level of {factor.name}",
                                combination_id=combo.combination_id,
                                factor_id=factor_id,
                            )
                        )
                else:
                    if not isinstance(value, (int, float)) or (
                        factor.range is not None and not factor.range.contains(float(value))
                    ):
                        issues.append(
                            ValidationIssue(
                                code="out_of_range_factor",
                                severity=ValidationSeverity.ERROR,
                                message=f"value {value!r} is outside the range of {factor.name}",
                                combination_id=combo.combination_id,
                                factor_id=factor_id,
                            )
                        )
            for other in factor_by_id.values():
                if other.factor_id not in combo.factor_values:
                    issues.append(
                        ValidationIssue(
                            code="missing_factor_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"combination is missing factor {other.name}",
                            combination_id=combo.combination_id,
                            factor_id=other.factor_id,
                        )
                    )

            rows = by_combo.get(combo.combination_id, [])
            seen_actual: set[str] = set()
            for measurement in rows:
                response = response_by_id.get(measurement.response_id)
                if response is None:
                    issues.append(
                        ValidationIssue(
                            code="unknown_response",
                            severity=ValidationSeverity.ERROR,
                            message="measurement references a deleted response",
                            combination_id=combo.combination_id,
                            response_id=measurement.response_id,
                        )
                    )
                    continue
                if measurement.value_type is DataValueType.MISSING:
                    missing_values += 1
                    continue
                if measurement.value_type is DataValueType.PREDICTED:
                    continue
                combo_actual += 1
                if measurement.response_id in seen_actual:
                    issues.append(
                        ValidationIssue(
                            code="duplicate_actual",
                            severity=ValidationSeverity.ERROR,
                            message=f"duplicate ACTUAL measurement for {response.name}",
                            combination_id=combo.combination_id,
                            response_id=response.response_id,
                        )
                    )
                seen_actual.add(measurement.response_id)
                value = measurement.effective_value
                if value is None:
                    continue
                if response.min_value is not None and value < response.min_value - SUM_TOLERANCE:
                    issues.append(
                        ValidationIssue(
                            code="below_minimum",
                            severity=ValidationSeverity.ERROR,
                            message=f"{response.name}={value} is below {response.min_value}",
                            combination_id=combo.combination_id,
                            response_id=response.response_id,
                        )
                    )
                if response.max_value is not None and value > response.max_value + SUM_TOLERANCE:
                    issues.append(
                        ValidationIssue(
                            code="above_maximum",
                            severity=ValidationSeverity.ERROR,
                            message=f"{response.name}={value} is above {response.max_value}",
                            combination_id=combo.combination_id,
                            response_id=response.response_id,
                        )
                    )
                if response.constraint_type is ConstraintType.SUM_100_GROUP and response.group_id:
                    group_values.setdefault(
                        (combo.combination_id, response.group_id), {}
                    )[response.response_id] = value
            if combo_actual:
                actual_combo_ids.add(combo.combination_id)
            if combo.exclusion_status is ExclusionStatus.EXCLUDED and combo_actual:
                issues.append(
                    ValidationIssue(
                        code="excluded_combination_measured",
                        severity=ValidationSeverity.WARNING,
                        message="an excluded combination carries ACTUAL data; it will not be used for fitting",
                        combination_id=combo.combination_id,
                    )
                )
            if not rows:
                issues.append(
                    ValidationIssue(
                        code="unmeasured_combination",
                        severity=ValidationSeverity.WARNING,
                        message="combination has no measurement of any type",
                        combination_id=combo.combination_id,
                    )
                )
            elif missing_values and not combo_actual:
                issues.append(
                    ValidationIssue(
                        code="all_missing",
                        severity=ValidationSeverity.INFO,
                        message="combination has only MISSING values",
                        combination_id=combo.combination_id,
                    )
                )

        for (cid, group_id), values in group_values.items():
            group_responses = [
                r for r in responses if r.group_id == group_id and r.constraint_type is ConstraintType.SUM_100_GROUP
            ]
            if len(group_responses) < 2:
                continue
            if len(values) == len(group_responses):
                total = sum(values.values())
                if abs(total - 100.0) > SUM_TOLERANCE:
                    issues.append(
                        ValidationIssue(
                            code="sum_100_group_mismatch",
                            severity=ValidationSeverity.ERROR,
                            message=f"group {group_id!r} sums to {total:.4f}, not 100",
                            combination_id=cid,
                            context={"group_id": group_id, "total": total},
                        )
                    )
            else:
                issues.append(
                    ValidationIssue(
                        code="sum_100_group_incomplete",
                        severity=ValidationSeverity.INFO,
                        message=f"group {group_id!r} is not fully measured for this combination",
                        combination_id=cid,
                        context={"group_id": group_id},
                    )
                )

        predicted_count = sum(1 for m in measurements if m.value_type is DataValueType.PREDICTED)
        if predicted_count:
            issues.append(
                ValidationIssue(
                    code="predicted_values_present",
                    severity=ValidationSeverity.INFO,
                    message=f"{predicted_count} PREDICTED value(s) are stored and never used as ACTUAL",
                )
            )

        error_count = sum(1 for i in issues if i.severity is ValidationSeverity.ERROR)
        warning_count = sum(1 for i in issues if i.severity is ValidationSeverity.WARNING)
        info_count = sum(1 for i in issues if i.severity is ValidationSeverity.INFO)
        included = [c for c in combos if c.exclusion_status is ExclusionStatus.INCLUDED]
        included_ids = {c.combination_id for c in included}
        measured_included = len(actual_combo_ids & included_ids)
        coverage = DatasetCoverage(
            factor_count=len(factors),
            response_count=len(responses),
            combination_count=len(combos),
            included_combination_count=len(included),
            excluded_combination_count=len(combos) - len(included),
            measured_combinations=measured_included,
            missing_combinations=len(included_ids) - measured_included,
            actual_measurements=sum(1 for m in measurements if m.value_type is DataValueType.ACTUAL),
            predicted_measurements=predicted_count,
            missing_measurements=sum(1 for m in measurements if m.value_type is DataValueType.MISSING),
            responses_with_data=len({m.response_id for m in measurements if m.value_type is DataValueType.ACTUAL}),
        )
        return DatasetValidationReport(
            project_id=project_id,
            snapshot_id=snapshot_id,
            checked_at=now,
            is_valid=error_count == 0,
            error_count=error_count,
            warning_count=warning_count,
            info_count=info_count,
            issues=issues,
            coverage=coverage,
        )

    # ------------------------------------------------------------------
    # snapshots
    # ------------------------------------------------------------------
    def create_snapshot(self, project_id: str, payload: SnapshotCreateRequest) -> DatasetSnapshot:
        project = self._project(project_id)
        now = utcnow()
        measurements = [
            m
            for m in self.store.measurements_of(project_id)
            if payload.include_predicted or m.value_type is not DataValueType.PREDICTED
        ]
        payload_doc = {
            "project": project.model_dump(mode="json"),
            "factors": [f.model_dump(mode="json") for f in self.list_factors(project_id)],
            "responses": [r.model_dump(mode="json") for r in self.list_responses(project_id)],
            "combinations": [
                c.model_dump(mode="json") for c in self.store.combinations_of(project_id)
            ],
            "measurements": [m.model_dump(mode="json") for m in measurements],
        }
        digest = content_hash(payload_doc)
        counts = self._counts(project_id, measurements=measurements)
        snapshot = DatasetSnapshot(
            snapshot_id=new_id("snp"),
            project_id=project_id,
            label=payload.label,
            created_at=now,
            content_hash=digest,
            counts=counts,
        )
        with self.store.lock:
            self.store.snapshots[snapshot.snapshot_id] = snapshot
            self.store.snapshot_payloads[snapshot.snapshot_id] = payload_doc
        return snapshot

    def get_snapshot(self, snapshot_id: str) -> DatasetSnapshot:
        snapshot = self.store.snapshots.get(snapshot_id)
        if snapshot is None:
            raise not_found("snapshot", snapshot_id)
        return snapshot

    def list_snapshots(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> Page[DatasetSnapshot]:
        self._project(project_id)
        snapshots = sorted(
            (s for s in self.store.snapshots.values() if s.project_id == project_id),
            key=lambda s: s.created_at,
            reverse=True,
        )
        total = len(snapshots)
        return _page(snapshots[offset : offset + limit], total, limit, offset)

    def restore_snapshot(
        self, snapshot_id: str, payload: SnapshotRestoreRequest
    ) -> SnapshotRestoreResult:
        snapshot = self.get_snapshot(snapshot_id)
        document = self.store.snapshot_payloads.get(snapshot_id)
        if document is None:
            raise NotFoundError("snapshot payload is no longer available")
        combinations = [Combination.model_validate(c) for c in document["combinations"]]
        measurements = [Measurement.model_validate(m) for m in document["measurements"]]
        factors = [Factor.model_validate(f) for f in document["factors"]]
        responses = [Response.model_validate(r) for r in document["responses"]]
        now = utcnow()
        if payload.dry_run:
            return SnapshotRestoreResult(
                snapshot_id=snapshot_id,
                project_id=snapshot.project_id,
                dry_run=True,
                restored_combinations=len(combinations),
                restored_measurements=len(measurements),
                restored_at=now,
            )
        backup_id = None
        if payload.create_backup_snapshot:
            backup = self.create_snapshot(
                snapshot.project_id,
                SnapshotCreateRequest(label=f"pre-restore backup {now.isoformat(timespec='seconds')}"),
            )
            backup_id = backup.snapshot_id
        with self.store.lock:
            self.store.factors = {
                k: v for k, v in self.store.factors.items() if v.project_id != snapshot.project_id
            }
            self.store.responses = {
                k: v for k, v in self.store.responses.items() if v.project_id != snapshot.project_id
            }
            self.store.combinations = {
                k: v for k, v in self.store.combinations.items() if v.project_id != snapshot.project_id
            }
            self.store.measurements = {
                k: v for k, v in self.store.measurements.items() if v.project_id != snapshot.project_id
            }
            for factor in factors:
                self.store.factors[factor.factor_id] = factor
            for response in responses:
                self.store.responses[response.response_id] = response
            for combination in combinations:
                self.store.combinations[combination.combination_id] = combination
            for measurement in measurements:
                self.store.measurements[measurement.measurement_id] = measurement
        return SnapshotRestoreResult(
            snapshot_id=snapshot_id,
            project_id=snapshot.project_id,
            dry_run=False,
            restored_combinations=len(combinations),
            restored_measurements=len(measurements),
            backup_snapshot_id=backup_id,
            restored_at=now,
        )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _counts(
        self, project_id: str, *, measurements: Iterable[Measurement] | None = None
    ) -> SnapshotCounts:
        factors = self.store.factors_of(project_id)
        responses = self.store.responses_of(project_id)
        combos = self.store.combinations_of(project_id)
        rows = list(measurements) if measurements is not None else self.store.measurements_of(project_id)
        included = sum(1 for c in combos if c.exclusion_status is ExclusionStatus.INCLUDED)
        return SnapshotCounts(
            factor_count=len(factors),
            response_count=len(responses),
            combination_count=len(combos),
            included_combination_count=included,
            excluded_combination_count=len(combos) - included,
            measurement_total=len(rows),
            measurement_actual=sum(1 for m in rows if m.value_type is DataValueType.ACTUAL),
            measurement_predicted=sum(1 for m in rows if m.value_type is DataValueType.PREDICTED),
            measurement_missing=sum(1 for m in rows if m.value_type is DataValueType.MISSING),
        )
