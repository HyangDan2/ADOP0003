"""Request/response DTOs for the REST contract (OpenAPI 3.1 source of truth).

Entities are used directly where a resource is returned unchanged; these DTOs
exist for payloads that are not a single entity (create/update, bulk operations,
import/export, analysis reports, paged listings).
"""

from __future__ import annotations

from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import Field, StringConstraints, model_validator

from .base import (
    ContractModel,
    IdStr,
    ImmutableModel,
    LongText,
    NameStr,
    ShortText,
    UtcDatetime,
)
from .entities import (
    Combination,
    ConstraintViolation,
    DatasetSnapshot,
    EvaluationMetrics,
    Factor,
    Measurement,
    ModelCoefficients,
    ModelVersion,
    NumericRange,
    OutOfDomainWarning,
    PredictionRecord,
    Project,
    ProjectSummary,
    Response,
    SnapshotCounts,
    UpdateJob,
)
from .enums import (
    AlgorithmName,
    ConstraintType,
    DataValueType,
    DatasetFormat,
    ExclusionStatus,
    FactorType,
    GenerationStrategy,
    ImpactStrategy,
    ImportanceMethod,
    MetricName,
    PreprocessingEncoder,
    UpdateStrategy,
    UpdateTriggerType,
    ValidationSeverity,
)

T = TypeVar("T")


class Page(ContractModel, Generic[T]):
    """Uniform paged envelope."""

    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.items) < self.total


# ---------------------------------------------------------------------------
# Service metadata
# ---------------------------------------------------------------------------


class ServiceMeta(ContractModel):
    service: str
    contract_version: str
    schema_version: str
    api_version: str
    openapi_version: str
    server_time: UtcDatetime
    closed_network: bool = True


class HealthStatus(ContractModel):
    status: Literal["ok"] = "ok"
    service: str
    contract_version: str
    seeded: bool
    uptime_seconds: float = Field(ge=0)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


class ProjectCreate(ContractModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: LongText = ""


class ProjectUpdate(ContractModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    description: LongText | None = None
    is_archived: bool | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> "ProjectUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self


class ProjectDetail(ContractModel):
    project: Project
    factors: list[Factor] = Field(default_factory=list)
    responses: list[Response] = Field(default_factory=list)
    active_model_version_id: IdStr | None = None
    counts: SnapshotCounts


class ProjectList(Page[ProjectSummary]):
    pass


# ---------------------------------------------------------------------------
# Factors and responses (schema)
# ---------------------------------------------------------------------------


class FactorLevelInput(ImmutableModel):
    """Level definition supplied by a client; ``level_id`` may be kept for imports."""

    level_id: IdStr | None = None
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: LongText = ""
    order: int = Field(default=0, ge=0)


class FactorCreate(ContractModel):
    name: NameStr
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    factor_type: FactorType
    unit: str | None = Field(default=None, max_length=40)
    description: LongText = ""
    levels: list[FactorLevelInput] = Field(default_factory=list)
    range: NumericRange | None = None
    discrete_values: list[float] = Field(default_factory=list)
    order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _shape(self) -> "FactorCreate":
        if self.factor_type is FactorType.CATEGORICAL:
            if not self.levels:
                raise ValueError("a categorical factor requires at least one level")
            if self.range is not None:
                raise ValueError("a categorical factor cannot declare a numeric range")
            if self.discrete_values:
                raise ValueError("a categorical factor cannot declare discrete_values")
        else:
            if self.levels:
                raise ValueError("a continuous factor cannot declare levels")
            if self.range is None:
                raise ValueError("a continuous factor requires range {min, max}")
        labels = [level.label for level in self.levels]
        if len(labels) != len(set(labels)):
            raise ValueError("factor level labels must be unique")
        return self

    def normalised_display_name(self) -> str:
        return self.display_name or self.name


class FactorUpdate(ContractModel):
    name: NameStr | None = None
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    unit: str | None = Field(default=None, max_length=40)
    description: LongText | None = None
    levels: list[FactorLevelInput] | None = None
    range: NumericRange | None = None
    discrete_values: list[float] | None = None
    order: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _something_to_change(self) -> "FactorUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self


class ResponseCreate(ContractModel):
    name: NameStr
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    unit: str | None = Field(default=None, max_length=40)
    constraint_type: ConstraintType = ConstraintType.CONTINUOUS
    min_value: float | None = None
    max_value: float | None = None
    group_id: NameStr | None = None
    target_value: float | None = None
    description: LongText = ""
    order: int = Field(default=0, ge=0)

    def normalised_display_name(self) -> str:
        return self.display_name or self.name


class ResponseUpdate(ContractModel):
    name: NameStr | None = None
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    unit: str | None = Field(default=None, max_length=40)
    description: LongText | None = None
    target_value: float | None = None
    order: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _something_to_change(self) -> "ResponseUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self


# ---------------------------------------------------------------------------
# Combinations
# ---------------------------------------------------------------------------


class CombinationGenerateRequest(ContractModel):
    strategy: GenerationStrategy = GenerationStrategy.FULL_FACTORIAL
    max_combinations: int = Field(default=500, ge=1, le=5000)
    random_seed: int = Field(default=42, ge=0, le=2**31 - 1)
    skip_existing: bool = True
    keep_exclusions: bool = True


class CombinationGenerateResult(ContractModel):
    project_id: IdStr
    strategy: GenerationStrategy
    candidates: int = Field(ge=0)
    created: list[Combination] = Field(default_factory=list)
    skipped_existing: int = Field(ge=0)
    truncated: bool = False
    generated_at: UtcDatetime


class CombinationQuery(ContractModel):
    exclusion_status: ExclusionStatus | None = None
    search: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class CombinationUpdate(ContractModel):
    exclusion_status: ExclusionStatus
    exclusion_reason: ShortText | None = None

    @model_validator(mode="after")
    def _reason_required(self) -> "CombinationUpdate":
        if self.exclusion_status is ExclusionStatus.EXCLUDED and not self.exclusion_reason:
            raise ValueError("excluding a combination requires exclusion_reason")
        return self


class CombinationBulkUpdate(ContractModel):
    combination_ids: list[IdStr] = Field(min_length=1, max_length=1000)
    exclusion_status: ExclusionStatus
    exclusion_reason: ShortText | None = None

    @model_validator(mode="after")
    def _reason_required(self) -> "CombinationBulkUpdate":
        if self.exclusion_status is ExclusionStatus.EXCLUDED and not self.exclusion_reason:
            raise ValueError("excluding combinations requires exclusion_reason")
        return self


class CombinationBulkResult(ContractModel):
    updated: list[Combination] = Field(default_factory=list)
    not_found: list[IdStr] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------


class MeasurementCreate(ContractModel):
    """Body for registering one measurement.

    ``project_id`` and ``combination_id`` come from the URL. Provenance rules are
    identical to the entity contract and are enforced again by the engine.
    """

    response_id: IdStr
    value_type: DataValueType = DataValueType.ACTUAL
    value: float | None = None
    repeats: list[float] = Field(default_factory=list)
    timestamp: UtcDatetime | None = None
    source_note: ShortText = ""
    model_version_id: IdStr | None = None
    missing_reason: ShortText | None = None

    @model_validator(mode="after")
    def _provenance(self) -> "MeasurementCreate":
        if self.value_type is DataValueType.ACTUAL:
            if self.value is None and not self.repeats:
                raise ValueError("an ACTUAL measurement requires value or repeats")
            if self.model_version_id is not None:
                raise ValueError("an ACTUAL measurement cannot reference a model_version_id")
            if self.missing_reason is not None:
                raise ValueError("an ACTUAL measurement cannot carry missing_reason")
        elif self.value_type is DataValueType.PREDICTED:
            if self.value is None:
                raise ValueError("a PREDICTED measurement requires value")
            if self.model_version_id is None:
                raise ValueError("a PREDICTED measurement requires model_version_id")
            if self.repeats:
                raise ValueError("a PREDICTED measurement cannot carry repeats")
        else:
            if self.value is not None:
                raise ValueError("a MISSING measurement cannot carry value")
            if self.model_version_id is not None:
                raise ValueError("a MISSING measurement cannot reference a model_version_id")
        return self


class MeasurementUpdate(ContractModel):
    """Only the value payload can change; provenance is immutable by design."""

    value: float | None = None
    repeats: list[float] | None = None
    source_note: ShortText | None = None
    missing_reason: ShortText | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> "MeasurementUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self


class MeasurementBulkRow(MeasurementCreate):
    """One bulk row, explicitly bound to its combination."""

    combination_id: IdStr


class MeasurementBulkCreate(ContractModel):
    rows: list[MeasurementBulkRow] = Field(min_length=1, max_length=5000)
    continue_on_error: bool = False


class RowError(ContractModel):
    row_index: int = Field(ge=0)
    code: str
    message: str


class MeasurementBulkResult(ContractModel):
    created: list[Measurement] = Field(default_factory=list)
    errors: list[RowError] = Field(default_factory=list)
    committed: int = Field(ge=0)


class MeasurementQuery(ContractModel):
    response_id: IdStr | None = None
    value_type: DataValueType | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)


# ---------------------------------------------------------------------------
# Dataset import / export / validation / snapshots
# ---------------------------------------------------------------------------


class DatasetImportRequest(ContractModel):
    format: DatasetFormat
    data_base64: str = Field(min_length=1)
    dry_run: bool = False
    create_snapshot: bool = True
    column_mapping: dict[str, str] = Field(default_factory=dict)


class ValidationIssue(ImmutableModel):
    code: str
    severity: ValidationSeverity
    message: str
    combination_id: IdStr | None = None
    response_id: IdStr | None = None
    factor_id: IdStr | None = None
    row_index: int | None = Field(default=None, ge=0)
    context: dict[str, Any] = Field(default_factory=dict)


class DatasetCoverage(ImmutableModel):
    factor_count: int = Field(ge=0)
    response_count: int = Field(ge=0)
    combination_count: int = Field(ge=0)
    included_combination_count: int = Field(ge=0)
    excluded_combination_count: int = Field(ge=0)
    measured_combinations: int = Field(ge=0)
    missing_combinations: int = Field(ge=0)
    actual_measurements: int = Field(ge=0)
    predicted_measurements: int = Field(ge=0)
    missing_measurements: int = Field(ge=0)
    responses_with_data: int = Field(ge=0)


class DatasetValidationReport(ImmutableModel):
    project_id: IdStr
    snapshot_id: IdStr | None = None
    checked_at: UtcDatetime
    is_valid: bool
    error_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    info_count: int = Field(ge=0)
    issues: list[ValidationIssue] = Field(default_factory=list)
    coverage: DatasetCoverage


class DatasetImportResult(ContractModel):
    project_id: IdStr
    dry_run: bool
    imported_combinations: int = Field(ge=0)
    imported_measurements: int = Field(ge=0)
    skipped_rows: int = Field(ge=0)
    validation: DatasetValidationReport
    snapshot: DatasetSnapshot | None = None


class DatasetExportRequest(ContractModel):
    format: DatasetFormat = DatasetFormat.CSV
    include_predicted: bool = False
    include_excluded: bool = False


class DatasetExportResult(ImmutableModel):
    project_id: IdStr
    format: DatasetFormat
    filename: str
    content_base64: str
    sha256: str
    row_count: int = Field(ge=0)
    exported_at: UtcDatetime


class SnapshotCreateRequest(ContractModel):
    label: ShortText = ""
    include_predicted: bool = True


class SnapshotRestoreRequest(ContractModel):
    dry_run: bool = False
    create_backup_snapshot: bool = True


class SnapshotRestoreResult(ContractModel):
    snapshot_id: IdStr
    project_id: IdStr
    dry_run: bool
    restored_combinations: int = Field(ge=0)
    restored_measurements: int = Field(ge=0)
    backup_snapshot_id: IdStr | None = None
    restored_at: UtcDatetime


# ---------------------------------------------------------------------------
# Regression (WO-0002)
# ---------------------------------------------------------------------------


class PreprocessingRequestInput(ContractModel):
    """User-selected feature transformation (WO-0002 R01, REV.01 §1).

    ``polynomial_degree`` is 1 (1차항) by default; selecting 2 requests the
    연속형 인자의 2차항. ``include_interactions`` is an independent option for
    pairwise interaction terms between continuous factors. The accepted settings
    are stored on the model version and replayed identically for prediction.

    R1.1 closes Gate B §6 d: 3차 이상은 계약에서도 422다. R1.0 already refused
    degree 3/4 inside the engine while the schema advertised 1..4; the schema now
    states the range the wire actually allows, so the observable behaviour (HTTP 422
    ``VALIDATION_ERROR``) is unchanged for every R1.0 client.
    """

    encoder: PreprocessingEncoder = PreprocessingEncoder.ONE_HOT
    missing_policy: Literal["drop", "impute_mean", "impute_median"] = "drop"
    standardize: bool = True
    polynomial_degree: int = Field(default=1, ge=1, le=2)
    include_interactions: bool = False
    random_seed: int = Field(default=42, ge=0, le=2**31 - 1)


class FitModelRequest(ContractModel):
    algorithm: AlgorithmName = AlgorithmName.OLS
    response_ids: list[IdStr] = Field(min_length=1, max_length=20)
    snapshot_id: IdStr | None = None
    parent_model_version_id: IdStr | None = None
    test_size: float = Field(default=0.2, ge=0.05, le=0.5)
    cv_folds: int | None = Field(default=5, ge=2, le=20)
    preprocessing: PreprocessingRequestInput = Field(default_factory=PreprocessingRequestInput)
    hyperparameters: dict[str, Any] = Field(default_factory=dict)


class PredictRequest(ContractModel):
    """Predict for a stored combination, or for ad-hoc factor values."""

    combination_id: IdStr | None = None
    factor_values: dict[IdStr, float | str] | None = None
    response_ids: list[IdStr] | None = None

    @model_validator(mode="after")
    def _exactly_one_input(self) -> "PredictRequest":
        if (self.combination_id is None) == (self.factor_values is None):
            raise ValueError("provide exactly one of combination_id or factor_values")
        return self


class BatchPredictRequest(ContractModel):
    items: list[PredictRequest] = Field(min_length=1, max_length=1000)
    batch_id: str | None = Field(default=None, max_length=80)


class BatchPredictionResult(ContractModel):
    batch_id: str
    records: list[PredictionRecord] = Field(default_factory=list)
    out_of_domain_count: int = Field(ge=0)
    constraint_violation_count: int = Field(ge=0)
    predicted_at: UtcDatetime


class EvaluateModelRequest(ContractModel):
    snapshot_id: IdStr | None = None
    test_size: float = Field(default=0.2, ge=0.05, le=0.5)
    cv_folds: int | None = Field(default=5, ge=2, le=20)
    random_seed: int = Field(default=42, ge=0, le=2**31 - 1)


class EvaluationReport(ImmutableModel):
    model_version_id: IdStr
    snapshot_id: IdStr | None = None
    metrics: EvaluationMetrics
    out_of_domain_rate: float = Field(ge=0, le=1)
    constraint_violation_rate: float = Field(ge=0, le=1)
    generated_at: UtcDatetime


class FeatureImportanceEntry(ImmutableModel):
    rank: int = Field(ge=1)
    feature_name: str
    factor_id: IdStr
    importance: float = Field(ge=0)
    direction: Literal["positive", "negative", "mixed", "n/a"] = "n/a"


class FeatureImportanceReport(ImmutableModel):
    model_version_id: IdStr
    method: ImportanceMethod
    entries: list[FeatureImportanceEntry] = Field(default_factory=list)
    generated_at: UtcDatetime
    note: str = ""


class PredictionValidationResult(ImmutableModel):
    prediction_id: IdStr
    model_version_id: IdStr
    is_out_of_domain: bool
    out_of_domain_warning: OutOfDomainWarning | None = None
    constraint_violation: list[ConstraintViolation] = Field(default_factory=list)
    within_specification: bool
    checked_at: UtcDatetime


class ModelArtifact(ImmutableModel):
    model_version_id: IdStr
    serializer_version: str
    format: Literal["json"] = "json"
    created_at: UtcDatetime
    checksum: str
    payload: dict[str, Any]


class ModelDeserializeRequest(ContractModel):
    artifact: ModelArtifact
    project_id: IdStr
    version_label: str | None = Field(default=None, pattern=r"^v[0-9]{1,4}$")


class ModelList(Page[ModelVersion]):
    pass


# ---------------------------------------------------------------------------
# Adaptive (WO-0003)
# ---------------------------------------------------------------------------


class UpdateRequest(ContractModel):
    """Request an adaptive update job.

    R1.1 adds the optional strategy parameters and an idempotency key
    (``ADOP0003-CO-0003``). All are optional, so an R1.0 request is unchanged; the
    resolved values are recorded on the resulting ``UpdateJob``.
    """

    trigger_type: UpdateTriggerType = UpdateTriggerType.MANUAL
    strategy: UpdateStrategy = UpdateStrategy.FULL_RETRAIN
    base_model_version_id: IdStr | None = None
    notes: str = Field(default="", max_length=1000)
    auto_promote: bool = False
    idempotency_key: str | None = Field(default=None, max_length=120)
    forgetting_factor: float | None = Field(default=None, gt=0.0, le=1.0)
    window_size: int | None = Field(default=None, ge=1)
    learning_rate: float | None = Field(default=None, gt=0.0)


class ModelComparisonRequest(ContractModel):
    model_ids: list[IdStr] = Field(min_length=2, max_length=10)
    metric: MetricName = MetricName.RMSE
    snapshot_id: IdStr | None = None

    @model_validator(mode="after")
    def _unique_models(self) -> "ModelComparisonRequest":
        if len(set(self.model_ids)) != len(self.model_ids):
            raise ValueError("model_ids must be unique")
        return self


class ModelComparisonRow(ImmutableModel):
    model_version_id: IdStr
    version_label: str
    status: str
    metric_value: float
    rank: int = Field(ge=1)
    delta_to_best: float


class ModelComparisonResult(ImmutableModel):
    metric: MetricName
    snapshot_id: IdStr | None = None
    winner_model_id: IdStr
    rows: list[ModelComparisonRow]
    compared_at: UtcDatetime
    note: str = ""


class WeightDeltaRequest(ContractModel):
    candidate_model_id: IdStr
    base_model_version_id: IdStr
    response_id: IdStr | None = None
    top_n: int = Field(default=20, ge=1, le=200)


class WeightDeltaEntry(ImmutableModel):
    term: str
    response_id: IdStr
    base_coefficient: float
    candidate_coefficient: float
    delta: float
    relative_delta: float | None = None


class WeightDeltaReport(ImmutableModel):
    candidate_model_id: IdStr
    base_model_version_id: IdStr
    entries: list[WeightDeltaEntry] = Field(default_factory=list)
    l1_delta: float = Field(ge=0)
    l2_delta: float = Field(ge=0)
    max_abs_delta: float = Field(ge=0)
    generated_at: UtcDatetime
    summary: str = ""


class CombinationImpactRequest(ContractModel):
    model_version_id: IdStr
    response_id: IdStr
    factor_id: IdStr | None = None
    top_n: int = Field(default=10, ge=1, le=100)
    strategy: ImpactStrategy = ImpactStrategy.MAIN_EFFECT


class CombinationImpactEntry(ImmutableModel):
    factor_id: IdStr
    factor_name: str
    level_id: IdStr | None = None
    value: float | None = None
    predicted_mean: float
    effect: float
    rank: int = Field(ge=1)


class CombinationImpactReport(ImmutableModel):
    model_version_id: IdStr
    response_id: IdStr
    entries: list[CombinationImpactEntry] = Field(default_factory=list)
    generated_at: UtcDatetime
    note: str = ""


class PromoteModelRequest(ContractModel):
    reason: ShortText
    expected_active_model_version_id: IdStr | None = None
    force: bool = False


class RejectModelRequest(ContractModel):
    reason: ShortText


class RollbackModelRequest(ContractModel):
    target_model_version_id: IdStr
    reason: ShortText


class RollbackResult(ContractModel):
    project_id: IdStr
    previous_active_model_version_id: IdStr | None = None
    active_model_version_id: IdStr
    archived_model_ids: list[IdStr] = Field(default_factory=list)
    rolled_back_at: UtcDatetime


class UpdateJobList(Page[UpdateJob]):
    pass


class ModelCoefficientsView(ContractModel):
    model_version_id: IdStr
    coefficients: ModelCoefficients


__all__ = [name for name in dir() if not name.startswith("_")]