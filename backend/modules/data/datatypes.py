"""Module-local value objects for the Data Engine.

Nothing in this file is part of the frozen wire contract
(``backend/core/contracts``). These models back the engine's *extension* helpers —
design estimation, exclusion rules, import preview, change history and the
training frame handed to WO-0002 — so the contract surface stays untouched while
the D02/D04/D05 features that have no REST operation are still implemented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.core.contracts.dto import ValidationIssue
from backend.core.contracts.enums import DataValueType, GenerationStrategy

ShortReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _ModuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# design estimation (D02: scale pre-calculation, warnings and limits)
# ---------------------------------------------------------------------------
class DesignWarning(_ModuleModel):
    code: str
    message: str


class DesignEstimate(_ModuleModel):
    project_id: str
    strategy: GenerationStrategy
    factor_count: int = Field(ge=0)
    values_per_factor: dict[str, int] = Field(default_factory=dict)
    candidate_count: int = Field(ge=0)
    max_combinations: int = Field(ge=1)
    will_truncate: bool
    planned_combinations: int = Field(ge=0)
    estimated_measurements: int = Field(ge=0)
    estimated_export_rows: int = Field(ge=0)
    warnings: list[DesignWarning] = Field(default_factory=list)
    generated_at: datetime


# ---------------------------------------------------------------------------
# exclusion rules (D02: 조합 제외 조건)
# ---------------------------------------------------------------------------
class RuleCondition(_ModuleModel):
    """One predicate over a combination's factor value.

    ``value`` is a level id / level label for categorical factors and a number for
    continuous ones. ``in`` / ``not_in`` take a list.
    """

    factor_id: str
    operator: Literal["eq", "ne", "lt", "le", "gt", "ge", "in", "not_in"]
    value: float | str | list[float | str]


class ExclusionRule(_ModuleModel):
    reason: ShortReason
    mode: Literal["all", "any"] = "all"
    conditions: list[RuleCondition] = Field(min_length=1)


class ExclusionRuleResult(_ModuleModel):
    project_id: str
    dry_run: bool
    evaluated_combinations: int = Field(ge=0)
    matched: list[str] = Field(default_factory=list)
    newly_excluded: int = Field(ge=0)
    already_excluded: int = Field(ge=0)
    applied_at: datetime


# ---------------------------------------------------------------------------
# import preview (D04: 컬럼 매핑 · 미리보기 · 오류 행 식별)
# ---------------------------------------------------------------------------
class PreviewMeasurement(_ModuleModel):
    response_id: str
    value_type: DataValueType
    value: float | None = None
    note: str = ""
    model_version_id: str | None = None


class ImportPreviewRow(_ModuleModel):
    row_index: int = Field(ge=0)
    status: Literal["ok", "skipped", "error"]
    combination_id: str | None = None
    factor_values: dict[str, float | str] = Field(default_factory=dict)
    new_combination: bool = False
    measurements: list[PreviewMeasurement] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class ImportPreview(_ModuleModel):
    project_id: str
    format: str
    total_rows: int = Field(ge=0)
    detected_columns: list[str] = Field(default_factory=list)
    mapped_columns: dict[str, str] = Field(default_factory=dict)
    unknown_columns: list[str] = Field(default_factory=list)
    new_combinations: int = Field(ge=0)
    existing_combinations: int = Field(ge=0)
    planned_measurements: int = Field(ge=0)
    duplicate_actuals: int = Field(ge=0)
    skipped_rows: int = Field(ge=0)
    error_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    info_count: int = Field(ge=0)
    issues: list[ValidationIssue] = Field(default_factory=list)
    rows: list[ImportPreviewRow] = Field(default_factory=list)
    generated_at: datetime


# ---------------------------------------------------------------------------
# change history (D05)
# ---------------------------------------------------------------------------
class HistoryEntry(_ModuleModel):
    change_id: int = Field(ge=1)
    project_id: str
    entity_type: str
    entity_id: str
    action: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    occurred_at: datetime
    actor: str
    revision: int = Field(ge=0)


# ---------------------------------------------------------------------------
# training frame (proves ACTUAL/PREDICTED isolation for WO-0002)
# ---------------------------------------------------------------------------
class TrainingRow(_ModuleModel):
    combination_id: str
    factor_values: dict[str, float | str]
    responses: dict[str, float] = Field(default_factory=dict)
    measurement_ids: dict[str, str] = Field(default_factory=dict)


class TrainingFrame(_ModuleModel):
    project_id: str
    snapshot_id: str | None = None
    include_excluded: bool = False
    factor_columns: list[dict[str, Any]] = Field(default_factory=list)
    response_columns: list[dict[str, Any]] = Field(default_factory=list)
    rows: list[TrainingRow] = Field(default_factory=list)
    excluded_combination_ids: list[str] = Field(default_factory=list)
    predicted_measurements_ignored: int = Field(ge=0)
    generated_at: datetime


# ---------------------------------------------------------------------------
# integration hooks (WO-0002 / WO-0003 bridge — never a hard dependency)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ModelScope:
    """What a model version can legitimately predict."""

    project_id: str
    response_ids: frozenset[str]


@dataclass
class EngineHooks:
    """Optional callbacks that let the standalone engine see other modules.

    All hooks default to ``None``; the engine then stays fully independent
    (WO-0001 must be testable without WO-0002/0003). When the Lead Engineer wires
    the engines together these hooks supply cross-module facts:

    * ``model_scope`` — existence, project and predicted responses of a model
      version, used to validate PREDICTED measurements.
    * ``factor_referenced`` / ``response_referenced`` — whether a trained model
      references a schema element, used to refuse destructive deletes.
    * ``active_model`` — the ACTIVE model version of a project, surfaced in
      ``ProjectSummary`` / ``ProjectDetail``.
    """

    model_scope: Callable[[str], ModelScope | None] | None = None
    factor_referenced: Callable[[str], bool] | None = None
    response_referenced: Callable[[str], bool] | None = None
    active_model: Callable[[str], str | None] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "DesignWarning",
    "DesignEstimate",
    "RuleCondition",
    "ExclusionRule",
    "ExclusionRuleResult",
    "PreviewMeasurement",
    "ImportPreviewRow",
    "ImportPreview",
    "HistoryEntry",
    "TrainingRow",
    "TrainingFrame",
    "ModelScope",
    "EngineHooks",
]
