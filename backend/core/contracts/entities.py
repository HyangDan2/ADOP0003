"""Frozen entity contract for ADOP0003 (AMRE).

The entities below are the only shapes WO-0001 (data), WO-0002 (regression),
WO-0003 (adaptive) and WO-0004 (frontend) may exchange. They are intentionally
strict: unknown fields are rejected and a measurement's provenance
(``ACTUAL`` / ``PREDICTED`` / ``MISSING``) can never be lost or silently changed.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import Field, StringConstraints, field_validator, model_validator

from .base import (
    EntityModel,
    IdStr,
    ImmutableModel,
    LongText,
    NameStr,
    Sha256Hex,
    ShortText,
    UtcDatetime,
)
from .enums import (
    AlgorithmName,
    ConstraintType,
    DataValueType,
    ExclusionStatus,
    FactorType,
    JobStatus,
    JobStep,
    MetricName,
    ModelLifecycleStatus,
    PolynomialDegreeDecision,
    PreprocessingEncoder,
    PromotionDecisionType,
    StepStatus,
    UpdateStrategy,
    UpdateTriggerType,
    ValidationSplitMethod,
)
from .errors import InvalidStateTransitionError
from .ids import ID_REGEX
from . import version

# ---------------------------------------------------------------------------
# Shared value objects
# ---------------------------------------------------------------------------

FactorValue = Union[float, str]
"""A value assigned to a factor.

* continuous factor -> ``float``
* categorical factor -> the stable ``level_id`` (``lvl_...``), never the display label
"""


class NumericRange(ImmutableModel):
    """Closed numeric interval used by a continuous factor."""

    min: float
    max: float
    step: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> "NumericRange":
        if not self.min < self.max:
            raise ValueError("range.min must be strictly less than range.max")
        return self

    def contains(self, value: float) -> bool:
        return self.min <= value <= self.max


class FactorLevel(ImmutableModel):
    """One categorical level of a factor."""

    level_id: IdStr
    factor_id: IdStr
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: LongText = ""
    order: int = Field(default=0, ge=0)


class Project(EntityModel):
    project_id: IdStr
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    description: LongText = ""
    is_archived: bool = False
    schema_version: str = version.SCHEMA_VERSION
    contract_version: str = version.CONTRACT_VERSION
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @model_validator(mode="after")
    def _timeline(self) -> "Project":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not be earlier than created_at")
        return self


class ProjectSummary(ImmutableModel):
    """Cheap listing row for the project switcher."""

    project_id: IdStr
    name: str
    description: str = ""
    is_archived: bool = False
    factor_count: int = Field(default=0, ge=0)
    response_count: int = Field(default=0, ge=0)
    combination_count: int = Field(default=0, ge=0)
    included_combination_count: int = Field(default=0, ge=0)
    actual_measurement_count: int = Field(default=0, ge=0)
    active_model_version_id: IdStr | None = None
    updated_at: UtcDatetime


class Factor(EntityModel):
    """An experimental input (X)."""

    factor_id: IdStr
    project_id: IdStr
    name: NameStr
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    factor_type: FactorType
    unit: str | None = Field(default=None, max_length=40)
    description: LongText = ""
    levels: list[FactorLevel] = Field(default_factory=list)
    range: NumericRange | None = None
    discrete_values: list[float] = Field(default_factory=list)
    order: int = Field(default=0, ge=0)
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @model_validator(mode="after")
    def _shape_matches_type(self) -> "Factor":
        level_ids = [level.level_id for level in self.levels]
        labels = [level.label for level in self.levels]
        if len(level_ids) != len(set(level_ids)):
            raise ValueError("factor levels must have unique level_id values")
        if len(labels) != len(set(labels)):
            raise ValueError("factor levels must have unique labels")
        for level in self.levels:
            if level.factor_id != self.factor_id:
                raise ValueError("every level.factor_id must equal factor.factor_id")

        if self.factor_type is FactorType.CATEGORICAL:
            if not self.levels:
                raise ValueError("a categorical factor requires at least one level")
            if self.range is not None:
                raise ValueError("a categorical factor cannot declare a numeric range")
            if self.discrete_values:
                raise ValueError("a categorical factor cannot declare discrete_values")
        else:  # continuous
            if self.levels:
                raise ValueError("a continuous factor cannot declare levels")
            if self.range is None:
                raise ValueError("a continuous factor requires range {min, max}")
            if len(self.discrete_values) != len(set(self.discrete_values)):
                raise ValueError("discrete_values must not contain duplicates")
            for value in self.discrete_values:
                if not self.range.contains(value):
                    raise ValueError(f"discrete value {value} is outside range")
        return self

    @field_validator("name")
    @classmethod
    def _reserved_names(cls, value: str) -> str:
        if value in {"combination_id", "project_id", "factor_id", "response_id", "value_type"}:
            raise ValueError(f"factor name {value!r} is reserved")
        return value


class Response(EntityModel):
    """An experimental output (Y) with its constraint semantics."""

    response_id: IdStr
    project_id: IdStr
    name: NameStr
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    unit: str | None = Field(default=None, max_length=40)
    constraint_type: ConstraintType = ConstraintType.CONTINUOUS
    min_value: float | None = None
    max_value: float | None = None
    group_id: NameStr | None = None
    target_value: float | None = None
    description: LongText = ""
    order: int = Field(default=0, ge=0)
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @model_validator(mode="before")
    @classmethod
    def _default_bounds(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        prepared = dict(data)
        ctype = prepared.get("constraint_type")
        if ctype in (
            ConstraintType.PERCENTAGE_0_100,
            ConstraintType.PERCENTAGE_0_100.value,
            ConstraintType.SUM_100_GROUP,
            ConstraintType.SUM_100_GROUP.value,
        ):
            if prepared.get("min_value") is None:
                prepared["min_value"] = 0.0
            if prepared.get("max_value") is None:
                prepared["max_value"] = 100.0
        return prepared

    @model_validator(mode="after")
    def _constraint_consistent(self) -> "Response":
        ctype = self.constraint_type
        if ctype is ConstraintType.PERCENTAGE_0_100:
            if (self.min_value, self.max_value) != (0.0, 100.0):
                raise ValueError("percentage_0_100 responses are fixed to [0, 100]")
        elif ctype is ConstraintType.SUM_100_GROUP:
            if not self.group_id:
                raise ValueError("sum_100_group responses require group_id")
            if self.min_value is None or self.max_value is None:
                raise ValueError("sum_100_group responses require 0..100 bounds")
            if self.min_value < 0 or self.max_value > 100:
                raise ValueError("sum_100_group responses are bounded by [0, 100]")
        elif ctype is ConstraintType.BOUNDED:
            if self.min_value is None or self.max_value is None:
                raise ValueError("bounded responses require min_value and max_value")
        elif self.min_value is None and self.max_value is not None:
            raise ValueError("max_value requires min_value")
        elif self.min_value is not None and self.max_value is not None and self.min_value >= self.max_value:
            raise ValueError("min_value must be strictly less than max_value")

        if self.min_value is not None and self.max_value is not None and self.min_value >= self.max_value:
            raise ValueError("min_value must be strictly less than max_value")
        if self.target_value is not None:
            if self.min_value is not None and self.target_value < self.min_value:
                raise ValueError("target_value is below min_value")
            if self.max_value is not None and self.target_value > self.max_value:
                raise ValueError("target_value is above max_value")
        return self


class Combination(EntityModel):
    """One point of the experimental design with a stable, derived id."""

    combination_id: IdStr
    project_id: IdStr
    factor_values: dict[IdStr, FactorValue]
    exclusion_status: ExclusionStatus = ExclusionStatus.INCLUDED
    exclusion_reason: ShortText | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @field_validator("factor_values", mode="before")
    @classmethod
    def _reject_boolean_values(cls, value: Any) -> Any:
        # bool is an int subclass, so Pydantic would coerce True to 1.0 before the
        # after-validator could see it. Reject it while the raw JSON is still visible.
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, bool):
                    raise ValueError("factor values must be a float or a level_id string")
        return value

    @field_validator("factor_values")
    @classmethod
    def _non_empty(cls, value: dict[str, FactorValue]) -> dict[str, FactorValue]:
        if not value:
            raise ValueError("factor_values must not be empty")
        for key, item in value.items():
            if not ID_REGEX.fullmatch(key):
                raise ValueError(f"factor_values key is not a valid factor_id: {key}")
            if item is None or isinstance(item, bool):
                raise ValueError("factor values must be a float or a level_id string")
            if isinstance(item, str) and not item:
                raise ValueError("a categorical factor value must be a level_id")
        return value

    @model_validator(mode="after")
    def _exclusion_reason(self) -> "Combination":
        if self.exclusion_status is ExclusionStatus.EXCLUDED and not self.exclusion_reason:
            raise ValueError("an excluded combination must record exclusion_reason")
        if self.exclusion_status is ExclusionStatus.INCLUDED and self.exclusion_reason:
            raise ValueError("exclusion_reason is only valid for an excluded combination")
        return self


# ---------------------------------------------------------------------------
# Measurements: provenance is part of the type
# ---------------------------------------------------------------------------


class Measurement(EntityModel):
    """A single measured or predicted value of one response for one combination.

    ``value_type`` is the discriminator. The concrete subclasses below narrow the
    permitted fields, so a PREDICTED value always carries ``model_version_id`` and
    an ACTUAL value never can. Use :data:`MeasurementValue` (the discriminated
    union) when accepting measurements from outside this module.
    """

    measurement_id: IdStr
    project_id: IdStr
    combination_id: IdStr
    response_id: IdStr
    value_type: DataValueType
    value: float | None = None
    repeats: list[float] = Field(default_factory=list)
    timestamp: UtcDatetime
    source_note: ShortText = ""
    model_version_id: IdStr | None = None
    missing_reason: ShortText | None = None
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _provenance_fields(self) -> "Measurement":
        if len(self.repeats) > 100:
            raise ValueError("at most 100 repeat readings are allowed per measurement")
        if any(not isinstance(item, (int, float)) for item in self.repeats):
            raise ValueError("repeats must contain numbers only")

        if self.value_type is DataValueType.ACTUAL:
            if self.value is None:
                raise ValueError("an ACTUAL measurement requires value")
            if self.model_version_id is not None:
                raise ValueError("an ACTUAL measurement cannot reference a model_version_id")
            if self.missing_reason is not None:
                raise ValueError("an ACTUAL measurement cannot carry missing_reason")
        elif self.value_type is DataValueType.PREDICTED:
            if self.value is None:
                raise ValueError("a PREDICTED measurement requires value")
            if self.model_version_id is None:
                raise ValueError("a PREDICTED measurement requires model_version_id")
            if self.missing_reason is not None:
                raise ValueError("a PREDICTED measurement cannot carry missing_reason")
            if self.repeats:
                raise ValueError("a PREDICTED measurement cannot carry repeats")
        else:  # MISSING
            if self.value is not None:
                raise ValueError("a MISSING measurement cannot carry value")
            if self.model_version_id is not None:
                raise ValueError("a MISSING measurement cannot reference a model_version_id")
        return self

    @property
    def effective_value(self) -> float | None:
        """Value used by models: the measurement mean over repeats when present."""
        if self.value_type is not DataValueType.ACTUAL:
            return self.value
        if self.repeats:
            return sum(self.repeats) / len(self.repeats)
        return self.value


class ActualMeasurement(Measurement):
    value_type: Literal[DataValueType.ACTUAL] = DataValueType.ACTUAL
    value: float
    model_version_id: None = None
    missing_reason: None = None


class PredictedMeasurement(Measurement):
    value_type: Literal[DataValueType.PREDICTED] = DataValueType.PREDICTED
    value: float
    model_version_id: IdStr
    missing_reason: None = None


class MissingMeasurement(Measurement):
    value_type: Literal[DataValueType.MISSING] = DataValueType.MISSING
    value: None = None
    model_version_id: None = None


MeasurementValue = Annotated[
    Union[ActualMeasurement, PredictedMeasurement, MissingMeasurement],
    Field(discriminator="value_type"),
]


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------


class SnapshotCounts(ImmutableModel):
    factor_count: int = Field(default=0, ge=0)
    response_count: int = Field(default=0, ge=0)
    combination_count: int = Field(default=0, ge=0)
    included_combination_count: int = Field(default=0, ge=0)
    excluded_combination_count: int = Field(default=0, ge=0)
    measurement_total: int = Field(default=0, ge=0)
    measurement_actual: int = Field(default=0, ge=0)
    measurement_predicted: int = Field(default=0, ge=0)
    measurement_missing: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _totals(self) -> "SnapshotCounts":
        if self.measurement_actual + self.measurement_predicted + self.measurement_missing != self.measurement_total:
            raise ValueError("measurement_total must equal actual + predicted + missing")
        if self.included_combination_count + self.excluded_combination_count != self.combination_count:
            raise ValueError("included + excluded must equal combination_count")
        return self


class DatasetSnapshot(ImmutableModel):
    """An immutable point-in-time dataset descriptor.

    The snapshot payload itself is stored module-locally and referenced by
    ``storage_ref``; ``content_hash`` covers the canonical payload so any reader can
    prove it received the same data.
    """

    snapshot_id: IdStr
    project_id: IdStr
    label: ShortText = ""
    created_at: UtcDatetime
    content_hash: Sha256Hex
    counts: SnapshotCounts
    parent_snapshot_id: IdStr | None = None
    storage_ref: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------------
# Predictions
# ---------------------------------------------------------------------------


class OutOfDomainWarning(ImmutableModel):
    """The input lies outside the design region the model was fitted on."""

    is_out_of_domain: bool
    factor_ids: list[IdStr] = Field(default_factory=list)
    max_relative_distance: float | None = Field(default=None, ge=0)
    message: str = ""


class ConstraintViolation(ImmutableModel):
    response_id: IdStr
    constraint_type: ConstraintType
    message: str
    value: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    group_id: str | None = None


class PredictionRecord(ImmutableModel):
    """One prediction event. Never merged into ACTUAL data automatically.

    R1.1 adds optional uncertainty and constraint information (``ADOP0003-CO-0003``
    WO-R11-0002). Point predictions stay in ``predicted_values``; every added field is
    keyed by ``response_id`` over exactly the responses present there, so one record
    can carry a multi-response model's intervals without reshaping.

    * ``prediction_interval_*`` — interval for a new observation (includes residual
      noise); ``confidence_interval_*`` — interval for the model's mean response.
      They are different quantities and are never derived from each other silently.
    * ``interval_level`` — the coverage level both interval families were built at
      (e.g. ``0.95``); ``None`` means no interval was computed.
    * ``constraint_applied`` — the identifier of the constraint handling applied to
      that response's point prediction (free-form short token recorded by the engine).

    All of them default to ``None``, so an R1.0 record parses and round-trips exactly.
    """

    prediction_id: IdStr
    project_id: IdStr
    model_version_id: IdStr
    snapshot_id: IdStr | None = None
    combination_id: IdStr | None = None
    input_values: dict[IdStr, FactorValue]
    predicted_values: dict[IdStr, float]
    out_of_domain_warning: OutOfDomainWarning | None = None
    constraint_violation: list[ConstraintViolation] = Field(default_factory=list)
    prediction_interval_lower: dict[IdStr, float] | None = None
    prediction_interval_upper: dict[IdStr, float] | None = None
    confidence_interval_lower: dict[IdStr, float] | None = None
    confidence_interval_upper: dict[IdStr, float] | None = None
    interval_level: float | None = Field(default=None, gt=0.0, lt=1.0)
    constraint_applied: dict[IdStr, str] | None = None
    predicted_at: UtcDatetime
    batch_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _prediction_shape(self) -> "PredictionRecord":
        if not self.predicted_values:
            raise ValueError("a prediction record requires at least one predicted value")
        if self.combination_id is None and not self.input_values:
            raise ValueError("an ad-hoc prediction requires input_values")

        interval_pairs = (
            ("prediction_interval", self.prediction_interval_lower, self.prediction_interval_upper),
            ("confidence_interval", self.confidence_interval_lower, self.confidence_interval_upper),
        )
        for label, lower, upper in interval_pairs:
            if (lower is None) != (upper is None):
                raise ValueError(f"{label}_lower and {label}_upper must be given together")
            if lower is None or upper is None:
                continue
            if set(lower) != set(upper):
                raise ValueError(f"{label} bounds must cover the same responses")
            unknown = set(lower) - set(self.predicted_values)
            if unknown:
                raise ValueError(f"{label} bound refers to an unpredicted response: {sorted(unknown)}")
            for response_id, low in lower.items():
                if low > upper[response_id]:
                    raise ValueError(f"{label} lower bound exceeds its upper bound for {response_id}")

        if self.constraint_applied:
            unknown = set(self.constraint_applied) - set(self.predicted_values)
            if unknown:
                raise ValueError(
                    f"constraint_applied refers to an unpredicted response: {sorted(unknown)}"
                )
            for response_id, token in self.constraint_applied.items():
                if not token or not token.strip():
                    raise ValueError(f"constraint_applied[{response_id}] must not be empty")
        return self


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class FeatureSchemaEntry(ImmutableModel):
    """Snapshot of one factor definition at training time."""

    factor_id: IdStr
    name: str
    display_name: str
    factor_type: FactorType
    unit: str | None = None
    levels: list[FactorLevel] = Field(default_factory=list)
    range: NumericRange | None = None
    columns: list[str] = Field(default_factory=list)


class ResponseSchemaEntry(ImmutableModel):
    response_id: IdStr
    name: str
    display_name: str
    unit: str | None = None
    constraint_type: ConstraintType
    min_value: float | None = None
    max_value: float | None = None
    group_id: str | None = None


class PreprocessingConfig(ImmutableModel):
    """Feature configuration stored on the model version (WO-0002 R01).

    ``polynomial_degree`` is 1 (1차항) by default; the user may explicitly select
    2 (연속형 인자의 2차항). ``include_interactions`` is an independent input
    option that adds pairwise interaction terms between continuous factors. The
    recorded settings are replayed unchanged for prediction. R1.1 accepts 1 or 2 only
    (Gate B §6 d); no R1.0 model record holds a higher degree.
    """

    encoder: PreprocessingEncoder = PreprocessingEncoder.ONE_HOT
    missing_policy: str = "drop"
    standardize: bool = True
    polynomial_degree: int = Field(default=1, ge=1, le=2)
    include_interactions: bool = False
    random_seed: int = 42


class DegreeComparison(ImmutableModel):
    """1차 vs 2차 comparison recorded on a model version (REV.01 §2).

    Both degrees are scored on the *same* validation split: whole formulations
    (``combination_id``) are assigned to train or validation by group, so repeated
    measurements of one formulation never sit on both sides. Preprocessing is
    fitted on the train split only, and both degrees use ``metric``.
    Degree 2 is adopted only when its validation error is strictly lower;
    otherwise degree 1 stays selected and ``reason`` records why. Domain-specific
    error thresholds are not part of this contract.
    """

    metric: MetricName = MetricName.RMSE
    split_method: ValidationSplitMethod = ValidationSplitMethod.GROUP_BY_FORMULATION
    formulation_key: str = "combination_id"
    compared_degrees: list[int] = Field(default_factory=lambda: [1, 2], min_length=2)
    validation_error: dict[str, float | None] = Field(default_factory=dict)
    selected_degree: int = Field(default=1, ge=1, le=4)
    decision: PolynomialDegreeDecision = PolynomialDegreeDecision.RETAINED
    reason: str = ""

    @model_validator(mode="after")
    def _comparison_shape(self) -> "DegreeComparison":
        if sorted(self.compared_degrees) != [1, 2]:
            raise ValueError("a degree comparison compares degree 1 and degree 2")
        if self.selected_degree not in self.compared_degrees:
            raise ValueError("selected_degree must be one of compared_degrees")
        if set(self.validation_error) - {str(degree) for degree in self.compared_degrees}:
            raise ValueError("validation_error keys must be the compared degrees")
        first = self.validation_error.get("1")
        second = self.validation_error.get("2")
        if self.decision is PolynomialDegreeDecision.ADOPTED:
            if self.selected_degree != 2:
                raise ValueError("adopting degree 2 requires selected_degree 2")
            if first is None or second is None:
                raise ValueError(
                    "adopting degree 2 requires the validation error of both degrees"
                )
            if not second < first:
                raise ValueError("degree 2 is adopted only when it lowers the validation error")
        else:
            if self.selected_degree != 1:
                raise ValueError("retaining degree 1 keeps selected_degree 1")
            if not self.reason:
                raise ValueError("retaining degree 1 requires the reason")
        return self


class CoefficientTerm(ImmutableModel):
    term: str
    response_id: IdStr
    coefficient: float
    std_error: float | None = None


class FeatureStat(ImmutableModel):
    """Scaling statistics per encoded column, needed to replay preprocessing."""

    column: str
    mean: float = 0.0
    std: float = 1.0
    min_value: float | None = None
    max_value: float | None = None


class ModelCoefficients(ImmutableModel):
    """Fitted coefficients of a model version.

    ``terms`` are the coefficients of the *transformed* (encoded, optionally
    standardized) design columns; ``intercept`` is per response. R1.1 adds
    ``raw_terms``: the same terms expressed on the original factor scale, so a
    reported coefficient can be read as a physical effect (``ADOP0003-CO-0003``
    WO-R11-0002, Gate B §6 b). Each entry is a JSON object with at least
    ``{"term": str, "response_id": str, "coefficient": number}`` and may carry its
    own ``std_error``. ``None`` means the engine did not produce raw terms.
    """

    intercept: dict[IdStr, float]
    terms: list[CoefficientTerm] = Field(default_factory=list)
    raw_terms: list[dict[str, Any]] | None = None
    computed_at: UtcDatetime

    @model_validator(mode="after")
    def _raw_terms_shape(self) -> "ModelCoefficients":
        if self.raw_terms is None:
            return self
        for entry in self.raw_terms:
            term = entry.get("term")
            if not isinstance(term, str) or not term.strip():
                raise ValueError("every raw term requires a non-empty 'term'")
            response_id = entry.get("response_id")
            if response_id is not None and not isinstance(response_id, str):
                raise ValueError("raw term 'response_id' must be a string")
            if "coefficient" in entry and not isinstance(entry["coefficient"], (int, float)):
                raise ValueError("raw term 'coefficient' must be a number")
        return self


class FoldScore(ImmutableModel):
    fold: int = Field(ge=0)
    train_size: int = Field(ge=0)
    test_size: int = Field(ge=0)
    r2: float | None = None
    rmse: float


class ResponseMetrics(ImmutableModel):
    response_id: IdStr
    r2: float | None = None
    rmse: float
    mae: float | None = None
    mape: float | None = None
    n_train: int = Field(ge=0)
    n_test: int = Field(ge=0)


class EvaluationMetrics(ImmutableModel):
    """Evaluation record of a model version.

    R1.1 adds three optional metrics (``ADOP0003-CO-0003`` WO-R11-0002):
    ``adjusted_r2_macro`` (macro mean of per-response adjusted R², so a model is not
    rewarded for extra terms), ``constraint_violation_rate`` (share of scored
    predictions outside their response constraint) and ``interval_coverage``
    (empirical coverage of the reported intervals, measured out of sample). They stay
    ``None`` when not measured — never filled with a placeholder number.
    """

    response_metrics: dict[IdStr, ResponseMetrics] = Field(default_factory=dict)
    r2_macro: float | None = None
    adjusted_r2_macro: float | None = None
    rmse_macro: float | None = None
    constraint_violation_rate: float | None = Field(default=None, ge=0, le=1)
    interval_coverage: float | None = Field(default=None, ge=0, le=1)
    cv_folds: int | None = Field(default=None, ge=2, le=20)
    cv_r2_mean: float | None = None
    cv_rmse_mean: float | None = None
    fold_scores: list[FoldScore] = Field(default_factory=list)
    evaluated_at: UtcDatetime
    snapshot_id: IdStr | None = None


class PromotionDecision(ImmutableModel):
    decision: PromotionDecisionType
    reason: str
    decided_at: UtcDatetime
    decided_by: str = "adaptive-engine"
    compared_to_model_id: IdStr | None = None
    metric_name: str | None = None
    metric_delta: float | None = None


ALLOWED_MODEL_TRANSITIONS: dict[ModelLifecycleStatus, frozenset[ModelLifecycleStatus]] = {
    ModelLifecycleStatus.CANDIDATE: frozenset(
        {ModelLifecycleStatus.VALIDATED, ModelLifecycleStatus.REJECTED, ModelLifecycleStatus.ARCHIVED}
    ),
    ModelLifecycleStatus.VALIDATED: frozenset(
        {ModelLifecycleStatus.ACTIVE, ModelLifecycleStatus.REJECTED, ModelLifecycleStatus.ARCHIVED}
    ),
    ModelLifecycleStatus.ACTIVE: frozenset({ModelLifecycleStatus.ARCHIVED}),
    ModelLifecycleStatus.REJECTED: frozenset({ModelLifecycleStatus.ARCHIVED}),
    ModelLifecycleStatus.ARCHIVED: frozenset({ModelLifecycleStatus.ACTIVE}),
}


def can_transition(current: ModelLifecycleStatus, target: ModelLifecycleStatus) -> bool:
    return target in ALLOWED_MODEL_TRANSITIONS[current]


def assert_transition(current: ModelLifecycleStatus, target: ModelLifecycleStatus) -> None:
    if not can_transition(current, target):
        raise InvalidStateTransitionError(
            f"model cannot move from {current.value} to {target.value}"
        )


class ModelVersion(EntityModel):
    """A trained model version and its evaluation record.

    R1.1 adds two optional records (``ADOP0003-CO-0003`` WO-R11-0002/0003):
    ``training_diagnostics`` (free-form diagnostics the engine wants on the wire, e.g.
    VIF, residual/outlier summary, solver warnings) and ``update_strategy`` (the
    strategy that produced this version, as an ``UpdateStrategy`` wire value). Both are
    ``None`` for an R1.0 record and never required to parse a stored model.
    """

    model_version_id: IdStr
    project_id: IdStr
    version_label: Annotated[str, StringConstraints(pattern=r"^v[0-9]{1,4}$")]
    status: ModelLifecycleStatus = ModelLifecycleStatus.CANDIDATE
    parent_model_version_id: IdStr | None = None
    snapshot_id: IdStr | None = None
    algorithm: AlgorithmName
    hyperparameters: dict[str, Any] = Field(default_factory=dict)
    feature_schema: list[FeatureSchemaEntry] = Field(default_factory=list)
    response_schema: list[ResponseSchemaEntry] = Field(default_factory=list)
    preprocessing_config: PreprocessingConfig = Field(default_factory=PreprocessingConfig)
    degree_comparison: DegreeComparison | None = None
    training_diagnostics: dict[str, Any] | None = None
    update_strategy: str | None = Field(default=None, max_length=40)
    feature_stats: list[FeatureStat] = Field(default_factory=list)
    coefficients: ModelCoefficients | None = None
    evaluation_metrics: EvaluationMetrics | None = None
    promotion_decision: PromotionDecision | None = None
    artifact_path: str | None = Field(default=None, max_length=500)
    trained_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @model_validator(mode="after")
    def _model_shape(self) -> "ModelVersion":
        if not self.feature_schema:
            raise ValueError("a model version requires a feature_schema")
        if not self.response_schema:
            raise ValueError("a model version requires a response_schema")
        response_ids = {entry.response_id for entry in self.response_schema}
        feature_ids = {entry.factor_id for entry in self.feature_schema}
        for term in (self.coefficients.terms if self.coefficients else []):
            if term.response_id not in response_ids:
                raise ValueError("coefficient term references an unknown response_id")
        for entry in self.feature_schema:
            for column in entry.columns:
                if not column:
                    raise ValueError("feature column names must not be empty")
        if len(feature_ids) != len(self.feature_schema):
            raise ValueError("feature_schema factor_ids must be unique")
        if len(response_ids) != len(self.response_schema):
            raise ValueError("response_schema response_ids must be unique")
        return self


# ---------------------------------------------------------------------------
# Adaptive update jobs
# ---------------------------------------------------------------------------


class JobError(ImmutableModel):
    code: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class JobStepLog(ImmutableModel):
    step: JobStep
    status: StepStatus
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    message: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)


class UpdateJob(EntityModel):
    """An adaptive update job and its record.

    R1.1 adds the optional request parameters that decide how a non-full-retrain
    strategy runs, plus an idempotency key (``ADOP0003-CO-0003`` WO-R11-0001/0003,
    Gate B §6 f). They are recorded on the job so a recovered or replayed job can be
    audited against the request that started it. A build that does not implement a
    parameter rejects it explicitly instead of silently ignoring it.

    * ``idempotency_key`` — client-supplied key; one key may create at most one job.
    * ``forgetting_factor`` — exponential forgetting weight in (0, 1] for recursive
      strategies (``1.0`` = no forgetting).
    * ``window_size`` — number of most recent observations a ``windowed`` run keeps.
    * ``learning_rate`` — step size of a gradient-based strategy.
    """

    job_id: IdStr
    project_id: IdStr
    trigger_type: UpdateTriggerType
    strategy: UpdateStrategy
    status: JobStatus = JobStatus.QUEUED
    requested_by: str = "user"
    requested_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    base_model_version_id: IdStr | None = None
    snapshot_id: IdStr | None = None
    candidate_model_id: IdStr | None = None
    auto_promote: bool = False
    idempotency_key: str | None = Field(default=None, max_length=120)
    forgetting_factor: float | None = Field(default=None, gt=0.0, le=1.0)
    window_size: int | None = Field(default=None, ge=1)
    learning_rate: float | None = Field(default=None, gt=0.0)
    progress: float = Field(default=0.0, ge=0.0, le=100.0)
    steps: list[JobStepLog] = Field(default_factory=list)
    error: JobError | None = None
    notes: str = ""

    @model_validator(mode="after")
    def _job_consistency(self) -> "UpdateJob":
        terminal = {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}
        if self.status in terminal and self.finished_at is None:
            raise ValueError("a terminal job requires finished_at")
        if self.status is JobStatus.SUCCEEDED:
            if self.progress != 100.0:
                raise ValueError("a SUCCEEDED job must report progress 100")
            if self.error is not None:
                raise ValueError("a SUCCEEDED job cannot carry an error")
        if self.status is JobStatus.FAILED and self.error is None:
            raise ValueError("a FAILED job must carry an error")
        if self.status is JobStatus.RUNNING and self.started_at is None:
            raise ValueError("a RUNNING job requires started_at")
        if self.finished_at is not None and self.started_at is not None:
            if self.finished_at < self.started_at:
                raise ValueError("finished_at must not precede started_at")
        return self


__all__ = [
    "FactorValue",
    "NumericRange",
    "FactorLevel",
    "Project",
    "ProjectSummary",
    "Factor",
    "Response",
    "Combination",
    "Measurement",
    "ActualMeasurement",
    "PredictedMeasurement",
    "MissingMeasurement",
    "MeasurementValue",
    "SnapshotCounts",
    "DatasetSnapshot",
    "OutOfDomainWarning",
    "ConstraintViolation",
    "PredictionRecord",
    "FeatureSchemaEntry",
    "ResponseSchemaEntry",
    "PreprocessingConfig",
    "CoefficientTerm",
    "FeatureStat",
    "ModelCoefficients",
    "FoldScore",
    "ResponseMetrics",
    "EvaluationMetrics",
    "PromotionDecision",
    "ModelVersion",
    "ALLOWED_MODEL_TRANSITIONS",
    "can_transition",
    "assert_transition",
    "JobError",
    "JobStepLog",
    "UpdateJob",
]
