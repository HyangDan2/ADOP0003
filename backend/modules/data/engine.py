"""WO-0001 Data & Combination Engine — SQLite-backed implementation.

``SqliteDataEngine`` implements the frozen :class:`DataEngineProtocol` exactly (same
method names, parameter names and keyword-only markers) so the API layer can swap
the in-memory mock for this engine without touching a single route.

What is *real* here, compared to the reference mock:

* every project, factor, level, response, combination, measurement, snapshot and
  change-history row lives in SQLite (WAL, foreign keys, ``BEGIN IMMEDIATE``
  transactions, unique index on ACTUAL measurements, immutable snapshot triggers);
* design generation handles large candidate spaces (lazy product + truncation,
  random/Latin-hypercube sampling of continuous ranges) and reports scale warnings;
* import/export round-trips CSV, XLSX and JSON with column mapping, preview,
  row-level error identification, duplicate detection and templates;
* snapshots are reproducible (canonical payload + content hash) and restorable,
  with a pre-restore backup and an append-only history;
* PREDICTED values can never be stored as ACTUAL, and the training frame handed to
  WO-0002 contains ACTUAL values only.
"""

from __future__ import annotations

import base64
import math
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from pydantic import ValidationError as PydanticValidationError

from backend.core.contracts.dto import (
    CombinationBulkResult,
    CombinationBulkUpdate,
    CombinationGenerateRequest,
    CombinationGenerateResult,
    CombinationQuery,
    CombinationUpdate,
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
    DataValueType,
    DatasetFormat,
    ExclusionStatus,
    FactorType,
    GenerationStrategy,
    ValidationSeverity,
)
from backend.core.contracts.errors import (
    AMREError,
    ConflictError,
    NotFoundError,
    SnapshotMismatchError,
    ValidationError,
    detail,
    not_found,
)
from backend.core.contracts.ids import (
    ID_REGEX,
    content_hash,
    combination_id as derive_combination_id,
    new_id,
)
from backend.core.contracts.version import CONTRACT_VERSION, SCHEMA_VERSION

from . import design as design_module
from . import repositories as repo
from . import transfer, validation
from .datatypes import (
    DesignEstimate,
    EngineHooks,
    ExclusionRule,
    ExclusionRuleResult,
    HistoryEntry,
    ImportPreview,
    ImportPreviewRow,
    PreviewMeasurement,
    TrainingFrame,
    TrainingRow,
)
from .db import Database, utcnow

_STRATEGY_ALIASES = {strategy.value: strategy for strategy in GenerationStrategy}


def _validate_entity(model: type, payload: dict[str, Any]) -> Any:
    """Build a contract entity, translating pydantic errors into the API contract."""
    try:
        return model.model_validate(payload)
    except PydanticValidationError as exc:
        details = [
            detail(
                ".".join(str(part) for part in error["loc"]) or None,
                str(error["msg"]),
            )
            for error in exc.errors()
        ]
        raise ValidationError(
            f"{model.__name__} does not satisfy the frozen contract", details=details
        ) from exc


def _page_bounds(limit: int, offset: int, *, maximum: int = 1000) -> tuple[int, int]:
    """Keep page parameters inside the contract's bounds for direct engine calls."""
    return max(1, min(int(limit), maximum)), max(0, int(offset))


def _clean_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return None if text == "" else text
    return value


@dataclass
class _ImportPlan:
    issues: list[ValidationIssue] = field(default_factory=list)
    combinations: dict[str, Combination] = field(default_factory=dict)
    new_combination_ids: set[str] = field(default_factory=set)
    drafts: list[tuple[str, MeasurementCreate]] = field(default_factory=list)
    preview_rows: list[ImportPreviewRow] = field(default_factory=list)
    unknown_columns: list[str] = field(default_factory=list)
    mapped_columns: dict[str, str] = field(default_factory=dict)
    combo_ids_seen: set[str] = field(default_factory=set)
    skipped_rows: int = 0
    duplicate_actuals: int = 0
    skipped_measurements: int = 0


class SqliteDataEngine:
    """SQLite implementation of ``DataEngineProtocol`` (WO-0001)."""

    def __init__(
        self,
        database: Database | str | Path,
        *,
        hooks: EngineHooks | None = None,
        actor: str = "data-engine",
    ) -> None:
        self.db = database if isinstance(database, Database) else Database(database)
        self.hooks = hooks or EngineHooks()
        self.actor = actor

    # ------------------------------------------------------------------
    # construction helpers
    # ------------------------------------------------------------------
    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        hooks: EngineHooks | None = None,
        actor: str = "data-engine",
    ) -> "SqliteDataEngine":
        return cls(path, hooks=hooks, actor=actor)

    @classmethod
    def from_env(cls, default_path: str = "data/amre.sqlite3") -> "SqliteDataEngine":
        import os

        return cls(os.environ.get("AMRE_DATA_DB", default_path))

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "SqliteDataEngine":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # lookups / history plumbing
    # ------------------------------------------------------------------
    def _project(self, conn: sqlite3.Connection, project_id: str) -> Project:
        project = repo.fetch_project(conn, project_id)
        if project is None:
            raise not_found("project", project_id)
        return project

    def _factor(self, conn: sqlite3.Connection, factor_id: str) -> Factor:
        factor = repo.fetch_factor(conn, factor_id)
        if factor is None:
            raise not_found("factor", factor_id)
        return factor

    def _response(self, conn: sqlite3.Connection, response_id: str) -> Response:
        response = repo.fetch_response(conn, response_id)
        if response is None:
            raise not_found("response", response_id)
        return response

    def _combination(self, conn: sqlite3.Connection, combination_id: str) -> Combination:
        combination = repo.fetch_combination(conn, combination_id)
        if combination is None:
            raise not_found("combination", combination_id)
        return combination

    def _measurement(self, conn: sqlite3.Connection, measurement_id: str) -> Measurement:
        measurement = repo.fetch_measurement(conn, measurement_id)
        if measurement is None:
            raise not_found("measurement", measurement_id)
        return measurement

    def _record(
        self,
        conn: sqlite3.Connection,
        *,
        project_id: str,
        entity_type: str,
        entity_id: str,
        action: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        revision: int,
    ) -> None:
        repo.append_history(
            conn,
            project_id=project_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            before=before,
            after=after,
            actor=self.actor,
            revision=revision,
        )

    @staticmethod
    def _snapshot_of(entity: Any) -> dict[str, Any]:
        return entity.model_dump(mode="json")

    @staticmethod
    def _snapshot_project(project: Project) -> dict[str, Any]:
        """Project block of a snapshot payload.

        ``updated_at`` moves on every write (including the snapshot's own revision
        bump), so it is excluded: the content hash must describe the dataset, not
        the bookkeeping clock.
        """
        payload = project.model_dump(mode="json")
        payload.pop("updated_at", None)
        return payload

    # ------------------------------------------------------------------
    # projects
    # ------------------------------------------------------------------
    def create_project(self, payload: ProjectCreate) -> Project:
        now = utcnow()
        project = _validate_entity(
            Project,
            {
                "project_id": new_id("prj"),
                "name": payload.name,
                "description": payload.description,
                "is_archived": False,
                "schema_version": SCHEMA_VERSION,
                "contract_version": CONTRACT_VERSION,
                "created_at": now,
                "updated_at": now,
            },
        )
        with self.db.write() as conn:
            repo.insert_project(conn, project)
            revision = repo.bump_revision(conn, project.project_id)
            self._record(
                conn,
                project_id=project.project_id,
                entity_type="project",
                entity_id=project.project_id,
                action="create",
                after=self._snapshot_of(project),
                revision=revision,
            )
        return project

    def get_project(self, project_id: str) -> Project:
        with self.db.read_transaction() as conn:
            return self._project(conn, project_id)

    def get_project_detail(self, project_id: str) -> ProjectDetail:
        with self.db.read_transaction() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
            counts = repo.project_counts(conn, project_id)
        active = self.hooks.active_model(project_id) if self.hooks.active_model else None
        return ProjectDetail(
            project=project,
            factors=factors,
            responses=responses,
            active_model_version_id=active,
            counts=counts,
        )

    def list_projects(
        self, *, limit: int = 50, offset: int = 0, include_archived: bool = False
    ) -> Page[ProjectSummary]:
        limit, offset = _page_bounds(limit, offset)
        with self.db.read_transaction() as conn:
            projects, total = repo.page_projects(
                conn, limit=limit, offset=offset, include_archived=include_archived
            )
            summaries: list[ProjectSummary] = []
            for project in projects:
                counts = repo.project_counts(conn, project.project_id)
                active = (
                    self.hooks.active_model(project.project_id) if self.hooks.active_model else None
                )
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
        return Page(items=summaries, total=total, limit=limit, offset=offset)

    def update_project(self, project_id: str, payload: ProjectUpdate) -> Project:
        now = utcnow()
        with self.db.write() as conn:
            project = self._project(conn, project_id)
            changes = {
                key: value
                for key, value in payload.model_dump(exclude_unset=True).items()
                if value is not None
            }
            updated = _validate_entity(
                Project,
                {
                    **project.model_dump(),
                    **changes,
                    "updated_at": now,
                },
            )
            repo.update_project_row(conn, updated)
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="project",
                entity_id=project_id,
                action="update",
                before=self._snapshot_of(project),
                after=self._snapshot_of(updated),
                revision=revision,
            )
        return updated

    def delete_project(self, project_id: str) -> None:
        with self.db.write() as conn:
            project = self._project(conn, project_id)
            snapshot_ids = [
                row["snapshot_id"]
                for row in conn.execute(
                    "SELECT snapshot_id FROM dataset_snapshots WHERE project_id = ?", (project_id,)
                ).fetchall()
            ]
            repo.delete_project_row(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="project",
                entity_id=project_id,
                action="delete",
                before=self._snapshot_of(project),
                after={"snapshot_ids": snapshot_ids},
                revision=repo.project_revision(conn, project_id) + 1,
            )

    # ------------------------------------------------------------------
    # schema: factors
    # ------------------------------------------------------------------
    def define_factor(self, project_id: str, payload: FactorCreate) -> Factor:
        now = utcnow()
        with self.db.write() as conn:
            self._project(conn, project_id)
            existing = {factor.name for factor in repo.fetch_factors(conn, project_id)}
            if payload.name in existing:
                raise ConflictError(
                    f"factor name {payload.name!r} already exists in this project",
                    details=[detail("name", "duplicate factor name")],
                )
            factor_id = new_id("fct")
            levels = self._levels_from_inputs(factor_id, payload.levels)
            factor = _validate_entity(
                Factor,
                {
                    "factor_id": factor_id,
                    "project_id": project_id,
                    "name": payload.name,
                    "display_name": payload.normalised_display_name(),
                    "factor_type": payload.factor_type,
                    "unit": payload.unit,
                    "description": payload.description,
                    "levels": [level.model_dump() for level in levels],
                    "range": payload.range.model_dump() if payload.range else None,
                    "discrete_values": [float(value) for value in payload.discrete_values],
                    "order": payload.order,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            repo.insert_factor(conn, factor)
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="factor",
                entity_id=factor.factor_id,
                action="create",
                after=self._snapshot_of(factor),
                revision=revision,
            )
        return factor

    @staticmethod
    def _levels_from_inputs(
        factor_id: str, inputs: Sequence[FactorLevelInput]
    ) -> list[FactorLevel]:
        levels: list[FactorLevel] = []
        for index, item in enumerate(inputs):
            levels.append(
                FactorLevel(
                    level_id=item.level_id or new_id("lvl"),
                    factor_id=factor_id,
                    label=item.label,
                    description=item.description,
                    order=item.order if item.level_id else index,
                )
            )
        return levels

    def update_factor(self, factor_id: str, payload: FactorUpdate) -> Factor:
        now = utcnow()
        with self.db.write() as conn:
            factor = self._factor(conn, factor_id)
            changes = payload.model_dump(exclude_unset=True)
            replace_levels = changes.get("levels") is not None
            levels = list(factor.levels)
            if replace_levels:
                levels = self._levels_from_inputs(factor.factor_id, payload.levels or [])
                removed = {level.level_id for level in factor.levels} - {
                    level.level_id for level in levels
                }
                if removed:
                    used = repo.level_usage(conn, factor.project_id, removed)
                    if used:
                        raise ConflictError(
                            "cannot remove a level that existing combinations use",
                            details=[detail("levels", f"{used} combination value(s) still reference it")],
                        )
            if "name" in changes and changes["name"] is not None:
                duplicates = {
                    other.name
                    for other in repo.fetch_factors(conn, factor.project_id)
                    if other.factor_id != factor.factor_id
                }
                if changes["name"] in duplicates:
                    raise ConflictError(
                        f"factor name {changes['name']!r} already exists in this project",
                        details=[detail("name", "duplicate factor name")],
                    )
            merged = factor.model_dump()
            for key in ("name", "display_name", "unit", "description", "order", "discrete_values", "range"):
                if key in changes and changes[key] is not None:
                    merged[key] = changes[key]
            merged["levels"] = [level.model_dump() for level in levels]
            merged["updated_at"] = now
            updated = _validate_entity(Factor, merged)
            repo.update_factor_row(conn, updated, replace_levels=replace_levels)
            revision = repo.bump_revision(conn, factor.project_id)
            warnings = self._out_of_range_warnings(conn, updated)
            self._record(
                conn,
                project_id=factor.project_id,
                entity_type="factor",
                entity_id=factor_id,
                action="update",
                before=self._snapshot_of(factor),
                after={**self._snapshot_of(updated), "warnings": warnings} if warnings else self._snapshot_of(updated),
                revision=revision,
            )
        return updated

    @staticmethod
    def _out_of_range_warnings(conn: sqlite3.Connection, factor: Factor) -> list[str]:
        if factor.factor_type is not FactorType.CONTINUOUS or factor.range is None:
            return []
        rows = conn.execute(
            "SELECT v.value_number FROM combination_values v "
            "JOIN combinations c ON c.combination_id = v.combination_id "
            "WHERE c.project_id = ? AND v.factor_id = ?",
            (factor.project_id, factor.factor_id),
        ).fetchall()
        outside = [
            float(row["value_number"])
            for row in rows
            if row["value_number"] is not None and not factor.range.contains(float(row["value_number"]))
        ]
        if not outside:
            return []
        return [
            f"{len(outside)} stored combination value(s) of {factor.name!r} now fall outside "
            f"{factor.range.min}..{factor.range.max}; dataset validation reports them."
        ]

    def delete_factor(self, factor_id: str) -> None:
        with self.db.write() as conn:
            factor = self._factor(conn, factor_id)
            combos = repo.combination_states(conn, factor.project_id)
            if combos:
                raise ConflictError(
                    "delete the combinations before deleting a factor",
                    details=[detail("factor_id", f"{len(combos)} combination(s) exist")],
                )
            if self.hooks.factor_referenced and self.hooks.factor_referenced(factor_id):
                raise ConflictError("a model version references this factor; archive it instead")
            repo.delete_factor_row(conn, factor_id)
            revision = repo.bump_revision(conn, factor.project_id)
            self._record(
                conn,
                project_id=factor.project_id,
                entity_type="factor",
                entity_id=factor_id,
                action="delete",
                before=self._snapshot_of(factor),
                revision=revision,
            )

    def list_factors(self, project_id: str) -> list[Factor]:
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            return repo.fetch_factors(conn, project_id)

    # ------------------------------------------------------------------
    # schema: responses
    # ------------------------------------------------------------------
    def define_response(self, project_id: str, payload: ResponseCreate) -> Response:
        now = utcnow()
        with self.db.write() as conn:
            self._project(conn, project_id)
            existing = {response.name for response in repo.fetch_responses(conn, project_id)}
            if payload.name in existing:
                raise ConflictError(
                    f"response name {payload.name!r} already exists in this project",
                    details=[detail("name", "duplicate response name")],
                )
            response = _validate_entity(
                Response,
                {
                    "response_id": new_id("rsp"),
                    "project_id": project_id,
                    "name": payload.name,
                    "display_name": payload.normalised_display_name(),
                    "unit": payload.unit,
                    "constraint_type": payload.constraint_type,
                    "min_value": payload.min_value,
                    "max_value": payload.max_value,
                    "group_id": payload.group_id,
                    "target_value": payload.target_value,
                    "description": payload.description,
                    "order": payload.order,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            repo.insert_response(conn, response)
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="response",
                entity_id=response.response_id,
                action="create",
                after=self._snapshot_of(response),
                revision=revision,
            )
        return response

    def update_response(self, response_id: str, payload: ResponseUpdate) -> Response:
        now = utcnow()
        with self.db.write() as conn:
            response = self._response(conn, response_id)
            changes = payload.model_dump(exclude_unset=True)
            merged = response.model_dump()
            for key in ("name", "display_name", "unit", "description", "target_value", "order"):
                if key in changes and (changes[key] is not None or key == "target_value"):
                    merged[key] = changes[key]
            merged["updated_at"] = now
            updated = _validate_entity(Response, merged)
            if updated.name != response.name:
                duplicates = {
                    other.name
                    for other in repo.fetch_responses(conn, response.project_id)
                    if other.response_id != response.response_id
                }
                if updated.name in duplicates:
                    raise ConflictError(
                        f"response name {updated.name!r} already exists in this project",
                        details=[detail("name", "duplicate response name")],
                    )
            repo.update_response_row(conn, updated)
            revision = repo.bump_revision(conn, response.project_id)
            self._record(
                conn,
                project_id=response.project_id,
                entity_type="response",
                entity_id=response_id,
                action="update",
                before=self._snapshot_of(response),
                after=self._snapshot_of(updated),
                revision=revision,
            )
        return updated

    def delete_response(self, response_id: str) -> None:
        with self.db.write() as conn:
            response = self._response(conn, response_id)
            count = repo.measurement_count_for_response(conn, response_id)
            if count:
                raise ConflictError(
                    "delete the measurements before deleting a response",
                    details=[detail("response_id", f"{count} measurement(s) exist")],
                )
            if self.hooks.response_referenced and self.hooks.response_referenced(response_id):
                raise ConflictError("a model version references this response; archive it instead")
            repo.delete_response_row(conn, response_id)
            revision = repo.bump_revision(conn, response.project_id)
            self._record(
                conn,
                project_id=response.project_id,
                entity_type="response",
                entity_id=response_id,
                action="delete",
                before=self._snapshot_of(response),
                revision=revision,
            )

    def list_responses(self, project_id: str) -> list[Response]:
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            return repo.fetch_responses(conn, project_id)

    # ------------------------------------------------------------------
    # design estimation (D02 pre-calculation and warnings)
    # ------------------------------------------------------------------
    def estimate_design(
        self,
        project_id: str,
        *,
        strategy: GenerationStrategy | str = GenerationStrategy.FULL_FACTORIAL,
        max_combinations: int = 500,
        random_seed: int = 42,
    ) -> DesignEstimate:
        resolved = self._strategy(strategy)
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
        return design_module.estimate_design(
            project_id,
            factors,
            strategy=resolved,
            max_combinations=max(1, min(int(max_combinations), 5000)),
            response_count=len(responses),
            now=utcnow(),
        )

    @staticmethod
    def _strategy(value: GenerationStrategy | str) -> GenerationStrategy:
        if isinstance(value, GenerationStrategy):
            return value
        try:
            return _STRATEGY_ALIASES[str(value).lower()]
        except KeyError as exc:
            raise ValidationError(f"unknown generation strategy: {value!r}") from exc

    # ------------------------------------------------------------------
    # design: generation
    # ------------------------------------------------------------------
    def generate_combinations(
        self, project_id: str, payload: CombinationGenerateRequest
    ) -> CombinationGenerateResult:
        now = utcnow()
        if payload.strategy is GenerationStrategy.CUSTOM:
            raise ValidationError(
                "custom designs are registered through POST /projects/{id}/dataset/import"
            )
        with self.db.write() as conn:
            self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            if not factors:
                raise ValidationError("define at least one factor before generating a design")
            empty = [factor.name for factor in factors if not design_module.candidate_values(factor)]
            if empty:
                raise ValidationError(
                    "every factor needs at least one candidate value",
                    details=[detail("factors", ", ".join(empty))],
                )
            rows, candidates, truncated = design_module.build_design(
                factors,
                strategy=payload.strategy,
                max_combinations=payload.max_combinations,
                random_seed=payload.random_seed,
            )
            states = repo.combination_states(conn, project_id)
            created: list[Combination] = []
            re_included: list[Combination] = []
            skipped = 0
            for row in rows:
                factor_values = {factor.factor_id: row[factor.factor_id] for factor in factors}
                cid = derive_combination_id(project_id, factor_values)
                state = states.get(cid)
                if state is None:
                    combination = _validate_entity(
                        Combination,
                        {
                            "combination_id": cid,
                            "project_id": project_id,
                            "factor_values": factor_values,
                            "exclusion_status": ExclusionStatus.INCLUDED,
                            "exclusion_reason": None,
                            "created_at": now,
                            "updated_at": now,
                        },
                    )
                    repo.insert_combination(conn, combination)
                    states[cid] = (ExclusionStatus.INCLUDED, None)
                    created.append(combination)
                    continue
                skipped += 1
                if payload.skip_existing:
                    continue
                if payload.keep_exclusions and state[0] is ExclusionStatus.EXCLUDED:
                    continue
                if state[0] is ExclusionStatus.INCLUDED:
                    continue
                existing = self._combination(conn, cid)
                updated = _validate_entity(
                    Combination,
                    {
                        **existing.model_dump(),
                        "exclusion_status": ExclusionStatus.INCLUDED,
                        "exclusion_reason": None,
                        "updated_at": now,
                    },
                )
                repo.update_combination_row(conn, updated)
                states[cid] = (ExclusionStatus.INCLUDED, None)
                re_included.append(updated)
            revision = repo.bump_revision(conn, project_id)
            if created or re_included:
                for combination in created:
                    self._record(
                        conn,
                        project_id=project_id,
                        entity_type="combination",
                        entity_id=combination.combination_id,
                        action="generate",
                        after=self._snapshot_of(combination),
                        revision=revision,
                    )
                for combination in re_included:
                    self._record(
                        conn,
                        project_id=project_id,
                        entity_type="combination",
                        entity_id=combination.combination_id,
                        action="re-include",
                        after=self._snapshot_of(combination),
                        revision=revision,
                    )
            estimate = design_module.estimate_design(
                project_id,
                factors,
                strategy=payload.strategy,
                max_combinations=payload.max_combinations,
                response_count=0,
                now=now,
            )
            self._record(
                conn,
                project_id=project_id,
                entity_type="design",
                entity_id=project_id,
                action="generate",
                after={
                    "strategy": payload.strategy.value,
                    "candidates": candidates,
                    "created": len(created),
                    "re_included": len(re_included),
                    "skipped_existing": skipped,
                    "truncated": truncated,
                    "warnings": [warning.model_dump() for warning in estimate.warnings],
                    "random_seed": payload.random_seed,
                },
                revision=revision,
            )
        return CombinationGenerateResult(
            project_id=project_id,
            strategy=payload.strategy,
            candidates=candidates,
            created=created,
            skipped_existing=skipped,
            truncated=truncated,
            generated_at=now,
        )

    def query_combinations(self, project_id: str, query: CombinationQuery) -> Page[Combination]:
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            items, total = repo.page_combinations(
                conn,
                project_id,
                exclusion_status=query.exclusion_status,
                search=query.search,
                limit=query.limit,
                offset=query.offset,
            )
        return Page(items=items, total=total, limit=query.limit, offset=query.offset)

    def get_combination(self, combination_id: str) -> Combination:
        with self.db.read_transaction() as conn:
            return self._combination(conn, combination_id)

    def add_combination(
        self,
        project_id: str,
        factor_values: dict[str, float | str],
        *,
        exclusion_status: ExclusionStatus = ExclusionStatus.INCLUDED,
        exclusion_reason: str | None = None,
    ) -> Combination:
        """Register one user-defined combination (D02 사용자 정의 조합 추가).

        The combination id is derived from the factor values, so adding the same
        design twice is idempotent instead of creating a duplicate.
        """
        now = utcnow()
        with self.db.write() as conn:
            self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            coerced = self._validate_factor_values(factors, factor_values)
            cid = derive_combination_id(project_id, coerced)
            existing = repo.fetch_combination(conn, cid)
            if existing is not None:
                if (
                    existing.exclusion_status is exclusion_status
                    and existing.exclusion_reason == (exclusion_reason if exclusion_status is ExclusionStatus.EXCLUDED else None)
                ):
                    return existing
                updated = _validate_entity(
                    Combination,
                    {
                        **existing.model_dump(),
                        "exclusion_status": exclusion_status,
                        "exclusion_reason": exclusion_reason if exclusion_status is ExclusionStatus.EXCLUDED else None,
                        "updated_at": now,
                    },
                )
                repo.update_combination_row(conn, updated)
                revision = repo.bump_revision(conn, project_id)
                self._record(
                    conn,
                    project_id=project_id,
                    entity_type="combination",
                    entity_id=cid,
                    action="update",
                    before=self._snapshot_of(existing),
                    after=self._snapshot_of(updated),
                    revision=revision,
                )
                return updated
            combination = _validate_entity(
                Combination,
                {
                    "combination_id": cid,
                    "project_id": project_id,
                    "factor_values": coerced,
                    "exclusion_status": exclusion_status,
                    "exclusion_reason": exclusion_reason if exclusion_status is ExclusionStatus.EXCLUDED else None,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            repo.insert_combination(conn, combination)
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="combination",
                entity_id=cid,
                action="create",
                after=self._snapshot_of(combination),
                revision=revision,
            )
        return combination

    def _validate_factor_values(
        self, factors: Sequence[Factor], values: dict[str, float | str]
    ) -> dict[str, float | str]:
        expected = {factor.factor_id for factor in factors}
        provided = set(values.keys())
        missing = expected - provided
        unknown = provided - expected
        if missing or unknown:
            details = []
            if missing:
                details.append(detail("factor_values", f"missing factor id(s): {', '.join(sorted(missing))}"))
            if unknown:
                details.append(detail("factor_values", f"unknown factor id(s): {', '.join(sorted(unknown))}"))
            raise ValidationError("factor_values must cover exactly the project factors", details=details)
        coerced: dict[str, float | str] = {}
        for factor in factors:
            coerced[factor.factor_id] = self._coerce_factor_value(factor, values[factor.factor_id])
        return coerced

    @staticmethod
    def _coerce_factor_value(factor: Factor, value: Any) -> float | str:
        if factor.factor_type is FactorType.CATEGORICAL:
            text = str(value).strip()
            for level in factor.levels:
                if text in (level.level_id, level.label):
                    return level.level_id
            raise ValidationError(
                f"{text!r} is not a level of factor {factor.name!r}",
                details=[detail("factor_values", f"factor {factor.name!r} has no level {text!r}")],
            )
        if isinstance(value, bool):
            raise ValidationError(f"{value!r} is not numeric for factor {factor.name!r}")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                f"{value!r} is not numeric for factor {factor.name!r}",
                details=[detail("factor_values", f"factor {factor.name!r} needs a number")],
            ) from exc
        if not math.isfinite(number):
            raise ValidationError(f"{value!r} is not a finite number for factor {factor.name!r}")
        if factor.range is not None and not factor.range.contains(number):
            raise ValidationError(
                f"{number} is outside the range of factor {factor.name!r} "
                f"({factor.range.min}..{factor.range.max})",
                details=[detail("factor_values", f"factor {factor.name!r} range {factor.range.min}..{factor.range.max}")],
            )
        return number

    def update_combination(self, combination_id: str, payload: CombinationUpdate) -> Combination:
        now = utcnow()
        with self.db.write() as conn:
            combination = self._combination(conn, combination_id)
            updated = _validate_entity(
                Combination,
                {
                    **combination.model_dump(),
                    "exclusion_status": payload.exclusion_status,
                    "exclusion_reason": payload.exclusion_reason,
                    "updated_at": now,
                },
            )
            repo.update_combination_row(conn, updated)
            revision = repo.bump_revision(conn, combination.project_id)
            self._record(
                conn,
                project_id=combination.project_id,
                entity_type="combination",
                entity_id=combination_id,
                action="update",
                before=self._snapshot_of(combination),
                after=self._snapshot_of(updated),
                revision=revision,
            )
        return updated

    def bulk_update_combinations(self, payload: CombinationBulkUpdate) -> CombinationBulkResult:
        now = utcnow()
        updated_items: list[Combination] = []
        missing: list[str] = []
        with self.db.write() as conn:
            revisions: dict[str, int] = {}
            for cid in payload.combination_ids:
                combination = repo.fetch_combination(conn, cid)
                if combination is None:
                    missing.append(cid)
                    continue
                updated = _validate_entity(
                    Combination,
                    {
                        **combination.model_dump(),
                        "exclusion_status": payload.exclusion_status,
                        "exclusion_reason": payload.exclusion_reason,
                        "updated_at": now,
                    },
                )
                changed = (
                    updated.exclusion_status is not combination.exclusion_status
                    or updated.exclusion_reason != combination.exclusion_reason
                )
                if not changed:
                    updated_items.append(combination)
                    continue
                repo.update_combination_row(conn, updated)
                revision = revisions.get(combination.project_id)
                if revision is None:
                    revision = repo.bump_revision(conn, combination.project_id)
                    revisions[combination.project_id] = revision
                self._record(
                    conn,
                    project_id=combination.project_id,
                    entity_type="combination",
                    entity_id=cid,
                    action="bulk-update",
                    before=self._snapshot_of(combination),
                    after=self._snapshot_of(updated),
                    revision=revision,
                )
                updated_items.append(updated)
        return CombinationBulkResult(updated=updated_items, not_found=missing)

    def apply_exclusion_rules(
        self, project_id: str, rules: Sequence[ExclusionRule], *, dry_run: bool = True
    ) -> ExclusionRuleResult:
        """Evaluate rule-based exclusions over stored combinations (D02).

        ``dry_run`` defaults to True so a rule preview never changes data by accident.
        """
        now = utcnow()
        if not rules:
            raise ValidationError("at least one exclusion rule is required")
        with self.db.write() as conn:
            self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            factor_by_id = {factor.factor_id: factor for factor in factors}
            for rule in rules:
                for condition in rule.conditions:
                    if condition.factor_id not in factor_by_id:
                        raise ValidationError(
                            f"rule references an unknown factor: {condition.factor_id}",
                            details=[detail("conditions.factor_id", condition.factor_id)],
                        )
            combinations = repo.all_combinations(conn, project_id)
            matched: list[str] = []
            reasons: dict[str, str] = {}
            for combination in combinations:
                for rule in rules:
                    checks = []
                    for condition in rule.conditions:
                        factor = factor_by_id[condition.factor_id]
                        value = combination.factor_values.get(condition.factor_id)
                        if value is None:
                            checks.append(False)
                            continue
                        try:
                            checks.append(
                                design_module._condition_matches(
                                    factor, value, condition.operator, condition.value
                                )
                            )
                        except ValueError as exc:
                            raise ValidationError(str(exc)) from exc
                    hit = all(checks) if rule.mode == "all" else any(checks)
                    if hit:
                        matched.append(combination.combination_id)
                        reasons.setdefault(combination.combination_id, rule.reason)
                        break
            already = 0
            newly = 0
            if not dry_run:
                revision = repo.bump_revision(conn, project_id) if matched else repo.project_revision(conn, project_id)
                for combination in combinations:
                    if combination.combination_id not in reasons:
                        continue
                    if combination.exclusion_status is ExclusionStatus.EXCLUDED:
                        already += 1
                        continue
                    updated = _validate_entity(
                        Combination,
                        {
                            **combination.model_dump(),
                            "exclusion_status": ExclusionStatus.EXCLUDED,
                            "exclusion_reason": reasons[combination.combination_id],
                            "updated_at": now,
                        },
                    )
                    repo.update_combination_row(conn, updated)
                    newly += 1
                    self._record(
                        conn,
                        project_id=project_id,
                        entity_type="combination",
                        entity_id=combination.combination_id,
                        action="exclude-rule",
                        before=self._snapshot_of(combination),
                        after=self._snapshot_of(updated),
                        revision=revision,
                    )
            else:
                already = sum(
                    1
                    for combination in combinations
                    if combination.combination_id in reasons
                    and combination.exclusion_status is ExclusionStatus.EXCLUDED
                )
                newly = len(set(matched)) - already
        return ExclusionRuleResult(
            project_id=project_id,
            dry_run=dry_run,
            evaluated_combinations=len(combinations),
            matched=sorted(set(matched)),
            newly_excluded=max(newly, 0),
            already_excluded=already,
            applied_at=now,
        )

    def delete_combination(self, combination_id: str) -> None:
        with self.db.write() as conn:
            combination = self._combination(conn, combination_id)
            repo.delete_combination_row(conn, combination_id)
            revision = repo.bump_revision(conn, combination.project_id)
            self._record(
                conn,
                project_id=combination.project_id,
                entity_type="combination",
                entity_id=combination_id,
                action="delete",
                before=self._snapshot_of(combination),
                revision=revision,
            )

    # ------------------------------------------------------------------
    # measurements
    # ------------------------------------------------------------------
    def register_measurement(
        self, combination_id: str, payload: MeasurementCreate
    ) -> Measurement:
        with self.db.write() as conn:
            return self._register_measurement(conn, combination_id, payload)

    def _register_measurement(
        self, conn: sqlite3.Connection, combination_id: str, payload: MeasurementCreate
    ) -> Measurement:
        combination = self._combination(conn, combination_id)
        response = self._response(conn, payload.response_id)
        if response.project_id != combination.project_id:
            raise ValidationError("response and combination belong to different projects")
        measurement = self._build_measurement(combination, response, payload)
        self._insert_measurement(conn, measurement)
        revision = repo.bump_revision(conn, combination.project_id)
        self._record(
            conn,
            project_id=combination.project_id,
            entity_type="measurement",
            entity_id=measurement.measurement_id,
            action="create",
            after=self._snapshot_of(measurement),
            revision=revision,
        )
        return measurement

    def _insert_measurement(self, conn: sqlite3.Connection, measurement: Measurement) -> None:
        if measurement.value_type is DataValueType.ACTUAL:
            duplicate = conn.execute(
                "SELECT measurement_id FROM measurements "
                "WHERE combination_id = ? AND response_id = ? AND value_type = 'ACTUAL'",
                (measurement.combination_id, measurement.response_id),
            ).fetchone()
            if duplicate is not None:
                raise ConflictError(
                    "an ACTUAL measurement already exists for this combination and response",
                    details=[
                        detail("combination_id", measurement.combination_id),
                        detail("response_id", measurement.response_id),
                        detail("measurement_id", duplicate["measurement_id"]),
                    ],
                )
        try:
            repo.insert_measurement(conn, measurement)
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "the measurement violates a uniqueness or provenance constraint",
                details=[detail("measurement_id", str(exc))],
            ) from exc

    def _build_measurement(
        self,
        combination: Combination,
        response: Response,
        payload: MeasurementCreate,
    ) -> Measurement:
        now = utcnow()
        value = payload.value
        repeats = [float(item) for item in payload.repeats]
        if repeats and not all(math.isfinite(item) for item in repeats):
            raise ValidationError("a repeat reading must be a finite number")
        timestamp = payload.timestamp or now
        common = {
            "measurement_id": new_id("msr"),
            "project_id": combination.project_id,
            "combination_id": combination.combination_id,
            "response_id": response.response_id,
            "repeats": repeats,
            "timestamp": timestamp,
            "source_note": payload.source_note,
            "created_at": now,
        }
        if payload.value_type is DataValueType.ACTUAL:
            if repeats:
                mean = sum(repeats) / len(repeats)
                if value is None:
                    value = mean
                elif abs(float(value) - mean) > 1e-6:
                    raise ValidationError(
                        "value must equal the mean of repeats for an ACTUAL measurement",
                        details=[detail("value", f"mean of repeats is {mean}")],
                    )
            if value is None:
                raise ValidationError("an ACTUAL measurement requires value or repeats")
            if not math.isfinite(float(value)):
                raise ValidationError("an ACTUAL measurement requires a finite value")
            return _validate_entity(
                ActualMeasurement,
                {"value_type": DataValueType.ACTUAL, "value": float(value), **common},
            )
        if payload.value_type is DataValueType.PREDICTED:
            if value is None:
                raise ValidationError("a PREDICTED measurement requires a value")
            if not math.isfinite(float(value)):
                raise ValidationError("a PREDICTED measurement requires a finite value")
            if not payload.model_version_id:
                raise ValidationError("a PREDICTED measurement requires model_version_id")
            self._assert_model_predicts(
                combination.project_id, response.response_id, payload.model_version_id
            )
            return _validate_entity(
                PredictedMeasurement,
                {
                    "value_type": DataValueType.PREDICTED,
                    "value": float(value),
                    "model_version_id": payload.model_version_id,
                    **common,
                    "repeats": [],
                },
            )
        return _validate_entity(
            MissingMeasurement,
            {
                "value_type": DataValueType.MISSING,
                "missing_reason": payload.missing_reason,
                **common,
            },
        )

    def _assert_model_predicts(
        self, project_id: str, response_id: str, model_version_id: str
    ) -> None:
        if not ID_REGEX.fullmatch(model_version_id) or not model_version_id.startswith("mdl_"):
            raise ValidationError(
                "model_version_id must be a model identifier (mdl_...)",
                details=[detail("model_version_id", model_version_id)],
            )
        if self.hooks.model_scope is None:
            return
        scope = self.hooks.model_scope(model_version_id)
        if scope is None:
            raise not_found("model_version", model_version_id)
        if scope.project_id != project_id:
            raise ValidationError("model version belongs to another project")
        if response_id not in scope.response_ids:
            raise ValidationError("the model version does not predict this response")

    def register_measurements(
        self, project_id: str, payload: MeasurementBulkCreate
    ) -> MeasurementBulkResult:
        created: list[Measurement] = []
        errors: list[RowError] = []
        with self.db.write() as conn:
            self._project(conn, project_id)
            for index, row in enumerate(payload.rows):
                try:
                    with self.db.write():
                        combination = self._combination(conn, row.combination_id)
                        if combination.project_id != project_id:
                            raise ValidationError("combination belongs to another project")
                        response = self._response(conn, row.response_id)
                        if response.project_id != project_id:
                            raise ValidationError("response belongs to another project")
                        created.append(self._register_measurement(conn, row.combination_id, row))
                except AMREError as exc:
                    if not payload.continue_on_error:
                        raise
                    errors.append(
                        RowError(
                            row_index=index,
                            code=exc.code.value,
                            message=exc.message,
                        )
                    )
        return MeasurementBulkResult(created=created, errors=errors, committed=len(created))

    def update_measurement(self, measurement_id: str, payload: MeasurementUpdate) -> Measurement:
        with self.db.write() as conn:
            measurement = self._measurement(conn, measurement_id)
            changes = payload.model_dump(exclude_unset=True)
            value = changes.get("value", measurement.value)
            repeats = list(changes.get("repeats", measurement.repeats) or [])
            source_note = changes.get("source_note", measurement.source_note)
            missing_reason = changes.get("missing_reason", measurement.missing_reason)

            if measurement.value_type is DataValueType.MISSING:
                if value is not None:
                    raise ValidationError("a MISSING measurement cannot carry value")
                if repeats:
                    raise ValidationError("a MISSING measurement cannot carry repeats")
                updated_payload = {
                    **measurement.model_dump(),
                    "missing_reason": missing_reason,
                    "source_note": source_note,
                }
            elif measurement.value_type is DataValueType.ACTUAL:
                if repeats:
                    mean = sum(repeats) / len(repeats)
                    if value is None:
                        value = mean
                    elif abs(float(value) - mean) > 1e-6:
                        raise ValidationError(
                            "value must equal the mean of repeats for an ACTUAL measurement",
                            details=[detail("value", f"mean of repeats is {mean}")],
                        )
                if value is None:
                    raise ValidationError("an ACTUAL measurement requires value or repeats")
                updated_payload = {
                    **measurement.model_dump(),
                    "value": float(value),
                    "repeats": repeats,
                    "source_note": source_note,
                }
            else:  # PREDICTED
                if repeats:
                    raise ValidationError("a PREDICTED measurement cannot carry repeats")
                if value is None:
                    raise ValidationError("a PREDICTED measurement requires a value")
                updated_payload = {
                    **measurement.model_dump(),
                    "value": float(value),
                    "source_note": source_note,
                }
            updated = _validate_entity(Measurement, updated_payload)
            repo.update_measurement_row(conn, updated)
            revision = repo.bump_revision(conn, measurement.project_id)
            self._record(
                conn,
                project_id=measurement.project_id,
                entity_type="measurement",
                entity_id=measurement_id,
                action="update",
                before=self._snapshot_of(measurement),
                after=self._snapshot_of(updated),
                revision=revision,
            )
        return updated

    def delete_measurement(self, measurement_id: str) -> None:
        with self.db.write() as conn:
            measurement = self._measurement(conn, measurement_id)
            repo.delete_measurement_row(conn, measurement_id)
            revision = repo.bump_revision(conn, measurement.project_id)
            self._record(
                conn,
                project_id=measurement.project_id,
                entity_type="measurement",
                entity_id=measurement_id,
                action="delete",
                before=self._snapshot_of(measurement),
                revision=revision,
            )

    def query_measurements(self, project_id: str, query: MeasurementQuery) -> Page[Measurement]:
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            items, total = repo.page_measurements(
                conn,
                project_id,
                response_id=query.response_id,
                value_type=query.value_type,
                limit=query.limit,
                offset=query.offset,
            )
        return Page(items=items, total=total, limit=query.limit, offset=query.offset)

    # ------------------------------------------------------------------
    # import
    # ------------------------------------------------------------------
    def import_dataset(self, project_id: str, payload: DatasetImportRequest) -> DatasetImportResult:
        raw = transfer.decode_base64(payload.data_base64)
        rows, columns = transfer.read_rows(raw, payload.format)
        now = utcnow()
        with self.db.write() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
            if not factors or not responses:
                raise ValidationError("define factors and responses before importing a dataset")
            plan = self._plan_import(
                conn,
                project,
                factors,
                responses,
                payload,
                rows,
                columns,
            )
            if payload.dry_run:
                snapshot = None
            else:
                for combination in plan.combinations.values():
                    if combination.combination_id in plan.new_combination_ids:
                        repo.insert_combination(conn, combination)
                    else:
                        repo.update_combination_row(conn, combination)
                seen_actual = repo.actual_keys(conn, project_id)
                combos_cache: dict[str, Combination] = {}
                responses_cache: dict[str, Response] = {}
                for cid, draft in plan.drafts:
                    combination = combos_cache.get(cid)
                    if combination is None:
                        combination = repo.fetch_combination(conn, cid)
                        assert combination is not None
                        combos_cache[cid] = combination
                    response = responses_cache.get(draft.response_id)
                    if response is None:
                        response = repo.fetch_response(conn, draft.response_id)
                        assert response is not None
                        responses_cache[draft.response_id] = response
                    measurement = self._build_measurement(combination, response, draft)
                    if (
                        measurement.value_type is DataValueType.ACTUAL
                        and (cid, measurement.response_id) in seen_actual
                    ):
                        continue
                    try:
                        self._insert_measurement(conn, measurement)
                    except ConflictError:
                        # A concurrent writer stored the same ACTUAL first; the
                        # database unique index is the final arbiter.
                        continue
                    if measurement.value_type is DataValueType.ACTUAL:
                        seen_actual.add((cid, measurement.response_id))
                revision = repo.bump_revision(conn, project_id)
                self._record(
                    conn,
                    project_id=project_id,
                    entity_type="dataset",
                    entity_id=project_id,
                    action="import",
                    after={
                        "format": payload.format.value,
                        "rows_read": len(rows),
                        "combinations": len(plan.combo_ids_seen),
                        "new_combinations": len(plan.new_combination_ids),
                        "measurements": len(plan.drafts),
                        "skipped_rows": plan.skipped_rows,
                        "duplicate_actuals": plan.duplicate_actuals,
                        "error_count": sum(
                            1 for issue in plan.issues if issue.severity is ValidationSeverity.ERROR
                        ),
                    },
                    revision=revision,
                )
                snapshot = (
                    self.create_snapshot(
                        project_id, SnapshotCreateRequest(label=f"import {now.date().isoformat()}")
                    )
                    if payload.create_snapshot
                    else None
                )
        report = self.validate_dataset(project_id)
        report = validation.merge_reports(report, plan.issues, now=now)
        return DatasetImportResult(
            project_id=project_id,
            dry_run=payload.dry_run,
            imported_combinations=len(plan.combo_ids_seen),
            imported_measurements=len(plan.drafts),
            skipped_rows=plan.skipped_rows,
            validation=report,
            snapshot=snapshot,
        )

    def _plan_import(
        self,
        conn: sqlite3.Connection,
        project: Project,
        factors: Sequence[Factor],
        responses: Sequence[Response],
        payload: DatasetImportRequest,
        rows: Sequence[dict[str, Any]],
        columns: Sequence[str],
    ) -> _ImportPlan:
        plan = _ImportPlan()
        now = utcnow()
        factor_by_name = {factor.name: factor for factor in factors}
        response_by_name = {response.name: response for response in responses}
        mapping = {str(source): str(target) for source, target in payload.column_mapping.items()}
        plan.mapped_columns = dict(mapping)
        recognized = set(transfer.RESERVED_COLUMNS)
        recognized.update(factor_by_name)
        for response in responses:
            recognized.update(
                {response.name, f"{response.name}__type", f"{response.name}__model", f"{response.name}__note"}
            )
        plan.unknown_columns = sorted(
            column
            for column in columns
            if column and column not in recognized and column not in mapping
        )

        available = set(columns) | {target for target in mapping.values()}
        missing_columns = sorted(name for name in factor_by_name if name not in available)
        if rows and missing_columns:
            raise ValidationError(
                "factor column(s) are missing from the dataset; provide column_mapping",
                details=[detail("column_mapping", f"missing column(s): {', '.join(missing_columns)}")],
            )
        if not rows:
            plan.issues.append(
                ValidationIssue(
                    code="empty_dataset",
                    severity=ValidationSeverity.INFO,
                    message="the dataset contains a header but no data row",
                )
            )

        states = repo.combination_states(conn, project.project_id)
        existing_actual = repo.actual_keys(conn, project.project_id)
        seen_actual: set[tuple[str, str]] = set()
        existing_missing = {
            (measurement.combination_id, measurement.response_id)
            for measurement in repo.all_measurements(conn, project.project_id)
            if measurement.value_type is DataValueType.MISSING
        }
        seen_missing: set[tuple[str, str]] = set()

        for row_index, row in enumerate(rows):
            mapped = {mapping.get(key, key): value for key, value in row.items()}
            row_issues: list[str] = []
            values: dict[str, float | str] = {}
            row_ok = True
            for name, factor in factor_by_name.items():
                raw = _clean_cell(mapped.get(name))
                if raw is None:
                    plan.issues.append(
                        ValidationIssue(
                            code="missing_factor_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: factor {name!r} is missing",
                            factor_id=factor.factor_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: factor {name!r} is missing")
                    row_ok = False
                    continue
                try:
                    values[factor.factor_id] = self._coerce_factor_value(factor, raw)
                except ValidationError as exc:
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_factor_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: {exc.message}",
                            factor_id=factor.factor_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: {exc.message}")
                    row_ok = False
            if not row_ok:
                plan.skipped_rows += 1
                plan.preview_rows.append(
                    ImportPreviewRow(row_index=row_index, status="error", issues=row_issues)
                )
                continue

            cid = derive_combination_id(project.project_id, values)
            plan.combo_ids_seen.add(cid)
            state = states.get(cid)
            new_combination = state is None
            exclusion_status = state[0] if state else ExclusionStatus.INCLUDED
            exclusion_reason = state[1] if state else None
            status_cell = _clean_cell(mapped.get("exclusion_status"))
            if status_cell is not None:
                text = str(status_cell).strip().lower()
                if text not in {"included", "excluded"}:
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_exclusion_status",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: unknown exclusion_status {status_cell!r}",
                            row_index=row_index,
                        )
                    )
                else:
                    exclusion_status = ExclusionStatus(text)
                    if exclusion_status is ExclusionStatus.EXCLUDED:
                        reason_text = _clean_cell(mapped.get("exclusion_reason"))
                        if reason_text is None:
                            plan.issues.append(
                                ValidationIssue(
                                    code="exclusion_reason_missing",
                                    severity=ValidationSeverity.WARNING,
                                    message=f"row {row_index}: excluded combination has no reason; "
                                    "a placeholder reason was recorded",
                                    row_index=row_index,
                                )
                            )
                            reason_text = "import: reason not provided"
                        exclusion_reason = str(reason_text)[:200]
                    else:
                        exclusion_reason = None

            if new_combination:
                combination = _validate_entity(
                    Combination,
                    {
                        "combination_id": cid,
                        "project_id": project.project_id,
                        "factor_values": values,
                        "exclusion_status": exclusion_status,
                        "exclusion_reason": exclusion_reason,
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                plan.combinations[cid] = combination
                plan.new_combination_ids.add(cid)
                states[cid] = (exclusion_status, exclusion_reason)
            elif (exclusion_status, exclusion_reason) != state:
                existing = repo.fetch_combination(conn, cid)
                assert existing is not None
                plan.combinations[cid] = _validate_entity(
                    Combination,
                    {
                        **existing.model_dump(),
                        "exclusion_status": exclusion_status,
                        "exclusion_reason": exclusion_reason,
                        "updated_at": now,
                    },
                )
                states[cid] = (exclusion_status, exclusion_reason)

            measurements: list[PreviewMeasurement] = []
            attempted = 0
            added = 0
            for name, response in response_by_name.items():
                if name not in mapped:
                    continue
                attempted += 1
                raw = _clean_cell(mapped.get(name))
                type_cell = _clean_cell(mapped.get(f"{name}__type"))
                type_provided = type_cell is not None
                if not type_provided:
                    value_type_text = (
                        DataValueType.ACTUAL.value if raw is not None else DataValueType.MISSING.value
                    )
                else:
                    value_type_text = str(type_cell).strip().upper()
                if value_type_text not in {item.value for item in DataValueType}:
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_value_type",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: unknown value type {value_type_text!r} for {name}",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: unknown value type for {name}")
                    plan.skipped_rows += 1
                    continue
                value_type = DataValueType(value_type_text)
                note = _clean_cell(mapped.get(f"{name}__note")) or ""
                note = str(note)[:200]
                model_id = _clean_cell(mapped.get(f"{name}__model"))

                if value_type is DataValueType.MISSING:
                    if raw is None and not type_provided:
                        plan.issues.append(
                            ValidationIssue(
                                code="missing_value",
                                severity=ValidationSeverity.WARNING,
                                message=f"row {row_index}: {name} has no value; recorded as MISSING",
                                response_id=response.response_id,
                                row_index=row_index,
                            )
                        )
                    if raw is not None:
                        plan.issues.append(
                            ValidationIssue(
                                code="invalid_missing_value",
                                severity=ValidationSeverity.ERROR,
                                message=f"row {row_index}: {name} is MISSING but carries a value",
                                response_id=response.response_id,
                                row_index=row_index,
                            )
                        )
                        row_issues.append(f"row {row_index}: {name} is MISSING but carries a value")
                        plan.skipped_rows += 1
                        continue
                    if self._skip_duplicate_missing(
                        plan, cid, response.response_id, existing_missing, seen_missing, row_index, name
                    ):
                        row_issues.append(f"row {row_index}: {name} MISSING already recorded")
                        continue
                    draft = MeasurementCreate(
                        response_id=response.response_id,
                        value_type=DataValueType.MISSING,
                        source_note=note,
                    )
                    plan.drafts.append((cid, draft))
                    measurements.append(
                        PreviewMeasurement(
                            response_id=response.response_id,
                            value_type=DataValueType.MISSING,
                            note=note,
                        )
                    )
                    added += 1
                    continue

                if raw is None:
                    plan.issues.append(
                        ValidationIssue(
                            code="missing_value",
                            severity=ValidationSeverity.WARNING,
                            message=f"row {row_index}: {name} has no value; recorded as MISSING",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    if self._skip_duplicate_missing(
                        plan, cid, response.response_id, existing_missing, seen_missing, row_index, name
                    ):
                        continue
                    draft = MeasurementCreate(
                        response_id=response.response_id,
                        value_type=DataValueType.MISSING,
                        source_note=note,
                    )
                    plan.drafts.append((cid, draft))
                    measurements.append(
                        PreviewMeasurement(
                            response_id=response.response_id,
                            value_type=DataValueType.MISSING,
                            note=note,
                        )
                    )
                    added += 1
                    continue

                try:
                    number = float(raw)
                except (TypeError, ValueError):
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_response_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: {name} value {raw!r} is not numeric",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: {name} value is not numeric")
                    plan.skipped_rows += 1
                    continue
                if not math.isfinite(number):
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_response_value",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: {name} value must be finite",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: {name} value must be finite")
                    plan.skipped_rows += 1
                    continue

                if value_type is DataValueType.PREDICTED:
                    if not model_id:
                        plan.issues.append(
                            ValidationIssue(
                                code="predicted_row_without_model",
                                severity=ValidationSeverity.INFO,
                                message=f"row {row_index}: PREDICTED {name} has no model reference; skipped",
                                response_id=response.response_id,
                                row_index=row_index,
                            )
                        )
                        plan.skipped_measurements += 1
                        plan.skipped_rows += 1
                        continue
                    model_id = str(model_id)
                    try:
                        self._assert_model_predicts(
                            project.project_id, response.response_id, model_id
                        )
                    except AMREError as exc:
                        plan.issues.append(
                            ValidationIssue(
                                code=exc.code.value.lower(),
                                severity=ValidationSeverity.ERROR,
                                message=f"row {row_index}: {exc.message}",
                                response_id=response.response_id,
                                row_index=row_index,
                                context={"model_version_id": model_id},
                            )
                        )
                        row_issues.append(f"row {row_index}: {exc.message}")
                        plan.skipped_rows += 1
                        continue
                    draft = MeasurementCreate(
                        response_id=response.response_id,
                        value_type=DataValueType.PREDICTED,
                        value=number,
                        model_version_id=model_id,
                        source_note=note,
                    )
                    plan.drafts.append((cid, draft))
                    measurements.append(
                        PreviewMeasurement(
                            response_id=response.response_id,
                            value_type=DataValueType.PREDICTED,
                            value=number,
                            note=note,
                            model_version_id=model_id,
                        )
                    )
                    added += 1
                    continue

                # ACTUAL
                key = (cid, response.response_id)
                if key in existing_actual or key in seen_actual:
                    plan.duplicate_actuals += 1
                    plan.skipped_measurements += 1
                    plan.skipped_rows += 1
                    plan.issues.append(
                        ValidationIssue(
                            code="duplicate_actual_skipped",
                            severity=ValidationSeverity.INFO,
                            message=f"row {row_index}: an ACTUAL value already exists for {name}; skipped",
                            combination_id=cid,
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    continue
                try:
                    draft = MeasurementCreate(
                        response_id=response.response_id,
                        value_type=DataValueType.ACTUAL,
                        value=number,
                        source_note=note,
                    )
                except PydanticValidationError as exc:
                    plan.issues.append(
                        ValidationIssue(
                            code="invalid_measurement",
                            severity=ValidationSeverity.ERROR,
                            message=f"row {row_index}: {name} measurement is invalid ({exc.errors()[0]['msg']})",
                            response_id=response.response_id,
                            row_index=row_index,
                        )
                    )
                    row_issues.append(f"row {row_index}: {name} measurement is invalid")
                    plan.skipped_rows += 1
                    continue
                seen_actual.add(key)
                plan.drafts.append((cid, draft))
                measurements.append(
                    PreviewMeasurement(
                        response_id=response.response_id,
                        value_type=DataValueType.ACTUAL,
                        value=number,
                        note=note,
                    )
                )
                added += 1

            plan.preview_rows.append(
                ImportPreviewRow(
                    row_index=row_index,
                    status="ok" if row_issues == [] else "error",
                    combination_id=cid,
                    factor_values=values,
                    new_combination=new_combination,
                    measurements=measurements,
                    issues=row_issues,
                )
            )
        return plan

    def _skip_duplicate_missing(
        self,
        plan: _ImportPlan,
        combination_id: str,
        response_id: str,
        existing_missing: set[tuple[str, str]],
        seen_missing: set[tuple[str, str]],
        row_index: int,
        name: str,
    ) -> bool:
        key = (combination_id, response_id)
        if key not in existing_missing and key not in seen_missing:
            seen_missing.add(key)
            return False
        plan.skipped_measurements += 1
        plan.skipped_rows += 1
        plan.issues.append(
            ValidationIssue(
                code="duplicate_missing_skipped",
                severity=ValidationSeverity.INFO,
                message=f"row {row_index}: a MISSING state is already recorded for {name}; skipped",
                combination_id=combination_id,
                response_id=response_id,
                row_index=row_index,
            )
        )
        return True

    def preview_import(
        self,
        project_id: str,
        payload: DatasetImportRequest,
        *,
        row_limit: int = 20,
    ) -> ImportPreview:
        """Row-level preview of an import without touching stored data (D04)."""
        raw = transfer.decode_base64(payload.data_base64)
        rows, columns = transfer.read_rows(raw, payload.format)
        now = utcnow()
        with self.db.read_transaction() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
            if not factors or not responses:
                raise ValidationError("define factors and responses before importing a dataset")
            plan = self._plan_import(conn, project, factors, responses, payload, rows, columns)
        issues = plan.issues
        return ImportPreview(
            project_id=project_id,
            format=payload.format.value,
            total_rows=len(rows),
            detected_columns=list(columns),
            mapped_columns=plan.mapped_columns,
            unknown_columns=plan.unknown_columns,
            new_combinations=len(plan.new_combination_ids),
            existing_combinations=len(plan.combo_ids_seen) - len(plan.new_combination_ids),
            planned_measurements=len(plan.drafts),
            duplicate_actuals=plan.duplicate_actuals,
            skipped_rows=plan.skipped_rows,
            error_count=sum(1 for issue in issues if issue.severity is ValidationSeverity.ERROR),
            warning_count=sum(1 for issue in issues if issue.severity is ValidationSeverity.WARNING),
            info_count=sum(1 for issue in issues if issue.severity is ValidationSeverity.INFO),
            issues=issues,
            rows=plan.preview_rows[: max(0, row_limit)],
            generated_at=now,
        )

    def build_import_template(
        self,
        project_id: str,
        *,
        format: DatasetFormat = DatasetFormat.CSV,
        include_example_row: bool = True,
    ) -> bytes:
        with self.db.read_transaction() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
        return transfer.build_template(
            factors,
            responses,
            format,
            include_example_row=include_example_row,
            project_name=project.name,
        )

    # ------------------------------------------------------------------
    # export
    # ------------------------------------------------------------------
    def export_dataset(self, project_id: str, payload: DatasetExportRequest) -> DatasetExportResult:
        now = utcnow()
        with self.db.read_transaction() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
            combinations = repo.all_combinations(conn, project_id)
            combinations.sort(key=lambda combination: combination.combination_id)
            measurements = repo.measurements_for_combinations(
                conn, [combination.combination_id for combination in combinations]
            )
            rows = transfer.build_wide_rows(
                project,
                factors,
                responses,
                combinations,
                measurements,
                include_predicted=payload.include_predicted,
                include_excluded=payload.include_excluded,
            )
            header = transfer.wide_header(factors, responses)
            if payload.format is DatasetFormat.CSV:
                content = transfer.render_csv(rows, header)
            elif payload.format is DatasetFormat.XLSX:
                content = transfer.render_xlsx(rows, header)
            else:
                content = transfer.render_json(
                    rows,
                    project=project,
                    factors=factors,
                    responses=responses,
                    schema_version=SCHEMA_VERSION,
                    contract_version=CONTRACT_VERSION,
                )
        return DatasetExportResult(
            project_id=project_id,
            format=payload.format,
            filename=transfer.filename_for(project, payload.format, now.date().isoformat()),
            content_base64=base64.b64encode(content).decode("ascii"),
            sha256=transfer.sha256_hex(content),
            row_count=len(rows),
            exported_at=now,
        )

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    def validate_dataset(
        self, project_id: str, *, snapshot_id: str | None = None
    ) -> DatasetValidationReport:
        now = utcnow()
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            if snapshot_id is None:
                factors = repo.fetch_factors(conn, project_id)
                responses = repo.fetch_responses(conn, project_id)
                combinations = repo.all_combinations(conn, project_id)
                measurements = repo.all_measurements(conn, project_id)
                hash_valid = True
            else:
                snapshot = repo.fetch_snapshot(conn, snapshot_id)
                if snapshot is None:
                    raise not_found("snapshot", snapshot_id)
                if snapshot.project_id != project_id:
                    raise ValidationError("snapshot belongs to another project")
                payload = repo.fetch_snapshot_payload(conn, snapshot_id) or {}
                hash_valid = content_hash(payload) == snapshot.content_hash
                factors = [Factor.model_validate(item) for item in payload.get("factors", [])]
                responses = [Response.model_validate(item) for item in payload.get("responses", [])]
                combinations = [
                    Combination.model_validate(item) for item in payload.get("combinations", [])
                ]
                measurements = [
                    Measurement.model_validate(item) for item in payload.get("measurements", [])
                ]
        return validation.build_report(
            project_id=project_id,
            factors=factors,
            responses=responses,
            combinations=combinations,
            measurements=measurements,
            now=now,
            snapshot_id=snapshot_id,
            snapshot_hash_valid=hash_valid,
        )

    # ------------------------------------------------------------------
    # snapshots
    # ------------------------------------------------------------------
    def create_snapshot(
        self, project_id: str, payload: SnapshotCreateRequest
    ) -> DatasetSnapshot:
        now = utcnow()
        with self.db.write() as conn:
            project = self._project(conn, project_id)
            factors = repo.fetch_factors(conn, project_id)
            responses = repo.fetch_responses(conn, project_id)
            combinations = repo.all_combinations(conn, project_id)
            combinations.sort(key=lambda combination: combination.combination_id)
            measurements = repo.all_measurements(conn, project_id)
            if not payload.include_predicted:
                measurements = [
                    measurement
                    for measurement in measurements
                    if measurement.value_type is not DataValueType.PREDICTED
                ]
            measurements.sort(key=lambda measurement: measurement.measurement_id)
            document = {
                "project": self._snapshot_project(project),
                "factors": [factor.model_dump(mode="json") for factor in factors],
                "responses": [response.model_dump(mode="json") for response in responses],
                "combinations": [
                    combination.model_dump(mode="json") for combination in combinations
                ],
                "measurements": [
                    measurement.model_dump(mode="json") for measurement in measurements
                ],
            }
            digest = content_hash(document)
            included = sum(
                1
                for combination in combinations
                if combination.exclusion_status is ExclusionStatus.INCLUDED
            )
            counts = SnapshotCounts(
                factor_count=len(factors),
                response_count=len(responses),
                combination_count=len(combinations),
                included_combination_count=included,
                excluded_combination_count=len(combinations) - included,
                measurement_total=len(measurements),
                measurement_actual=sum(
                    1
                    for measurement in measurements
                    if measurement.value_type is DataValueType.ACTUAL
                ),
                measurement_predicted=sum(
                    1
                    for measurement in measurements
                    if measurement.value_type is DataValueType.PREDICTED
                ),
                measurement_missing=sum(
                    1
                    for measurement in measurements
                    if measurement.value_type is DataValueType.MISSING
                ),
            )
            parent = conn.execute(
                "SELECT snapshot_id FROM dataset_snapshots WHERE project_id = ? "
                "ORDER BY created_at DESC, snapshot_id DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            snapshot_id = new_id("snp")
            snapshot = _validate_entity(
                DatasetSnapshot,
                {
                    "snapshot_id": snapshot_id,
                    "project_id": project_id,
                    "label": payload.label,
                    "created_at": now,
                    "content_hash": digest,
                    "counts": counts.model_dump(),
                    "parent_snapshot_id": parent["snapshot_id"] if parent else None,
                    "storage_ref": f"sqlite:dataset_snapshots/{snapshot_id}/payload_json",
                },
            )
            repo.insert_snapshot(
                conn,
                snapshot,
                document,
                project_revision_value=repo.project_revision(conn, project_id),
            )
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="snapshot",
                entity_id=snapshot_id,
                action="create",
                after={"content_hash": digest, "counts": counts.model_dump(mode="json")},
                revision=revision,
            )
        return snapshot

    def get_snapshot(self, snapshot_id: str) -> DatasetSnapshot:
        with self.db.read_transaction() as conn:
            snapshot = repo.fetch_snapshot(conn, snapshot_id)
            if snapshot is None:
                raise not_found("snapshot", snapshot_id)
            return snapshot

    def get_snapshot_payload(self, snapshot_id: str) -> dict[str, Any]:
        """Canonical snapshot payload (extension used by WO-0002 for fitting)."""
        with self.db.read_transaction() as conn:
            snapshot = repo.fetch_snapshot(conn, snapshot_id)
            if snapshot is None:
                raise not_found("snapshot", snapshot_id)
            payload = repo.fetch_snapshot_payload(conn, snapshot_id)
            if payload is None:
                raise not_found("snapshot payload", snapshot_id)
            if content_hash(payload) != snapshot.content_hash:
                raise SnapshotMismatchError(
                    f"snapshot {snapshot_id} payload does not match its content_hash"
                )
            return payload

    def list_snapshots(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> Page[DatasetSnapshot]:
        limit, offset = _page_bounds(limit, offset)
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            items, total = repo.page_snapshots(conn, project_id, limit=limit, offset=offset)
        return Page(items=items, total=total, limit=limit, offset=offset)

    def restore_snapshot(
        self, snapshot_id: str, payload: SnapshotRestoreRequest
    ) -> SnapshotRestoreResult:
        now = utcnow()
        with self.db.write() as conn:
            snapshot = repo.fetch_snapshot(conn, snapshot_id)
            if snapshot is None:
                raise not_found("snapshot", snapshot_id)
            document = repo.fetch_snapshot_payload(conn, snapshot_id)
            if document is None:
                raise NotFoundError("snapshot payload is no longer available")
            if content_hash(document) != snapshot.content_hash:
                raise SnapshotMismatchError(
                    f"snapshot {snapshot_id} payload does not match its content_hash"
                )
            project_id = snapshot.project_id
            factors = [Factor.model_validate(item) for item in document.get("factors", [])]
            responses = [Response.model_validate(item) for item in document.get("responses", [])]
            combinations = [
                Combination.model_validate(item) for item in document.get("combinations", [])
            ]
            measurements = [
                Measurement.model_validate(item) for item in document.get("measurements", [])
            ]
            if payload.dry_run:
                return SnapshotRestoreResult(
                    snapshot_id=snapshot_id,
                    project_id=project_id,
                    dry_run=True,
                    restored_combinations=len(combinations),
                    restored_measurements=len(measurements),
                    restored_at=now,
                )
            current = {
                "project": self._snapshot_project(self._project(conn, project_id)),
                "factors": [item.model_dump(mode="json") for item in repo.fetch_factors(conn, project_id)],
                "responses": [item.model_dump(mode="json") for item in repo.fetch_responses(conn, project_id)],
                "combinations": [
                    item.model_dump(mode="json") for item in repo.all_combinations(conn, project_id)
                ],
                "measurements": [
                    item.model_dump(mode="json") for item in repo.all_measurements(conn, project_id)
                ],
            }
            previous_digest = content_hash(current)
            backup_id = None
            if payload.create_backup_snapshot:
                backup = self.create_snapshot(
                    project_id,
                    SnapshotCreateRequest(
                        label=f"pre-restore backup {now.isoformat(timespec='seconds')}"
                    ),
                )
                backup_id = backup.snapshot_id
            conn.execute("DELETE FROM measurements WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM combinations WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM responses WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM factors WHERE project_id = ?", (project_id,))
            try:
                for factor in factors:
                    repo.insert_factor(conn, factor)
                for response in responses:
                    repo.insert_response(conn, response)
                for combination in combinations:
                    repo.insert_combination(conn, combination)
                for measurement in measurements:
                    repo.insert_measurement(conn, measurement)
            except sqlite3.IntegrityError as exc:
                raise SnapshotMismatchError(
                    f"snapshot {snapshot_id} cannot be restored: {exc}"
                ) from exc
            revision = repo.bump_revision(conn, project_id)
            self._record(
                conn,
                project_id=project_id,
                entity_type="dataset",
                entity_id=project_id,
                action="restore",
                before={"content_hash": previous_digest},
                after={
                    "snapshot_id": snapshot_id,
                    "content_hash": snapshot.content_hash,
                    "restored_combinations": len(combinations),
                    "restored_measurements": len(measurements),
                    "backup_snapshot_id": backup_id,
                },
                revision=revision,
            )
        return SnapshotRestoreResult(
            snapshot_id=snapshot_id,
            project_id=project_id,
            dry_run=False,
            restored_combinations=len(combinations),
            restored_measurements=len(measurements),
            backup_snapshot_id=backup_id,
            restored_at=now,
        )

    # ------------------------------------------------------------------
    # history (D05) and WO-0002 hand-over helpers
    # ------------------------------------------------------------------
    def get_history(
        self,
        project_id: str,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[HistoryEntry]:
        limit, offset = _page_bounds(limit, offset)
        with self.db.read_transaction() as conn:
            items, total = repo.page_history(
                conn,
                project_id=project_id,
                entity_type=entity_type,
                entity_id=entity_id,
                limit=limit,
                offset=offset,
            )
        return Page(
            items=[HistoryEntry.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_measurement_history(
        self, measurement_id: str, *, limit: int = 50, offset: int = 0
    ) -> Page[HistoryEntry]:
        limit, offset = _page_bounds(limit, offset)
        with self.db.read_transaction() as conn:
            items, total = repo.page_history_by_entity(
                conn, entity_id=measurement_id, entity_type="measurement", limit=limit, offset=offset
            )
        if total == 0:
            raise not_found("measurement", measurement_id)
        return Page(
            items=[HistoryEntry.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    def project_revision(self, project_id: str) -> int:
        with self.db.read_transaction() as conn:
            self._project(conn, project_id)
            return repo.project_revision(conn, project_id)

    def build_training_frame(
        self,
        project_id: str,
        *,
        snapshot_id: str | None = None,
        include_excluded: bool = False,
    ) -> TrainingFrame:
        """ACTUAL-only frame for WO-0002; PREDICTED rows are counted and dropped."""
        now = utcnow()
        if snapshot_id is None:
            with self.db.read_transaction() as conn:
                self._project(conn, project_id)
                factors = repo.fetch_factors(conn, project_id)
                responses = repo.fetch_responses(conn, project_id)
                combinations = repo.all_combinations(conn, project_id)
                measurements = repo.all_measurements(conn, project_id)
        else:
            payload = self.get_snapshot_payload(snapshot_id)
            factors = [Factor.model_validate(item) for item in payload.get("factors", [])]
            responses = [Response.model_validate(item) for item in payload.get("responses", [])]
            combinations = [
                Combination.model_validate(item) for item in payload.get("combinations", [])
            ]
            measurements = [
                Measurement.model_validate(item) for item in payload.get("measurements", [])
            ]

        by_combination: dict[str, dict[str, Measurement]] = {}
        predicted_ignored = 0
        for measurement in measurements:
            if measurement.value_type is DataValueType.PREDICTED:
                predicted_ignored += 1
                continue
            if measurement.value_type is not DataValueType.ACTUAL:
                continue
            by_combination.setdefault(measurement.combination_id, {})[
                measurement.response_id
            ] = measurement

        rows: list[TrainingRow] = []
        excluded_ids: list[str] = []
        for combination in combinations:
            if combination.exclusion_status is ExclusionStatus.EXCLUDED:
                excluded_ids.append(combination.combination_id)
                if not include_excluded:
                    continue
            actual = by_combination.get(combination.combination_id, {})
            rows.append(
                TrainingRow(
                    combination_id=combination.combination_id,
                    factor_values=combination.factor_values,
                    responses={
                        response_id: float(measurement.effective_value)
                        for response_id, measurement in actual.items()
                        if measurement.effective_value is not None
                    },
                    measurement_ids={
                        response_id: measurement.measurement_id
                        for response_id, measurement in actual.items()
                    },
                )
            )
        return TrainingFrame(
            project_id=project_id,
            snapshot_id=snapshot_id,
            include_excluded=include_excluded,
            factor_columns=[
                {
                    "factor_id": factor.factor_id,
                    "name": factor.name,
                    "display_name": factor.display_name,
                    "factor_type": factor.factor_type.value,
                    "unit": factor.unit,
                    "range": factor.range.model_dump() if factor.range else None,
                    "levels": [
                        {"level_id": level.level_id, "label": level.label} for level in factor.levels
                    ],
                }
                for factor in factors
            ],
            response_columns=[
                {
                    "response_id": response.response_id,
                    "name": response.name,
                    "display_name": response.display_name,
                    "unit": response.unit,
                    "constraint_type": response.constraint_type.value,
                    "min_value": response.min_value,
                    "max_value": response.max_value,
                    "group_id": response.group_id,
                }
                for response in responses
            ],
            rows=rows,
            excluded_combination_ids=excluded_ids,
            predicted_measurements_ignored=predicted_ignored,
            generated_at=now,
        )

    # ------------------------------------------------------------------
    # diagnostics
    # ------------------------------------------------------------------
    def storage_summary(self) -> dict[str, Any]:
        """Counts and file facts for the technical report / CLI (extension)."""
        with self.db.read_transaction() as conn:
            tables = {}
            for table in (
                "projects",
                "factors",
                "factor_levels",
                "responses",
                "combinations",
                "combination_values",
                "measurements",
                "measurement_repeats",
                "dataset_snapshots",
                "change_history",
            ):
                tables[table] = int(
                    conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                )
        return {
            "path": self.db.path,
            "journal_mode": self.db.journal_mode(),
            "schema_version": self.db.schema_version(),
            "busy_timeout_ms": self.db.busy_timeout_ms,
            "tables": tables,
        }


__all__ = ["SqliteDataEngine"]
