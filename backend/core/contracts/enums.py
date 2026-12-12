"""Frozen enumerations shared across WO-0001 ~ WO-0004.

Values are the wire representation. They are lower_snake unless the domain speaks
in upper case (``DataValueType``, ``ModelLifecycleStatus``).
"""

from __future__ import annotations

from enum import Enum


class ContractEnum(str, Enum):
    """String enum whose ``str()`` is its wire value."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return str(self.value)


class FactorType(ContractEnum):
    """Kind of an experimental factor (X)."""

    CATEGORICAL = "categorical"
    CONTINUOUS = "continuous"


class ExclusionStatus(ContractEnum):
    """Whether a combination takes part in fitting and validation."""

    INCLUDED = "included"
    EXCLUDED = "excluded"


class ConstraintType(ContractEnum):
    """Valid range semantics of a response (Y)."""

    CONTINUOUS = "continuous"
    BOUNDED = "bounded"
    PERCENTAGE_0_100 = "percentage_0_100"
    SUM_100_GROUP = "sum_100_group"


class DataValueType(ContractEnum):
    """Provenance of a measurement value.

    ``PREDICTED`` values never satisfy a reply for an ``ACTUAL`` query, and a
    dataset snapshot records how many rows of each type it holds.
    """

    ACTUAL = "ACTUAL"
    PREDICTED = "PREDICTED"
    MISSING = "MISSING"


class ModelLifecycleStatus(ContractEnum):
    """Lifecycle of a model version."""

    CANDIDATE = "CANDIDATE"
    VALIDATED = "VALIDATED"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    ARCHIVED = "ARCHIVED"


class AlgorithmName(ContractEnum):
    """Algorithms frozen for R1.0 (WO-0002 may implement them in any order).

    R1.0 model scope is the linear family of WO-0002 R02: ``ols`` (ordinary least
    squares / multiple linear regression), ``ridge`` and ``lasso``. Tree-ensemble
    algorithms are outside the R1.0 contract (``ADOP0003-PO-GATE-A-CLARIFY-001``).
    """

    OLS = "ols"
    RIDGE = "ridge"
    LASSO = "lasso"
    ELASTIC_NET = "elastic_net"
    POLYNOMIAL = "polynomial"


class PreprocessingEncoder(ContractEnum):
    ONE_HOT = "one_hot"
    ORDINAL = "ordinal"


class MissingPolicy(ContractEnum):
    DROP = "drop"
    IMPUTE_MEAN = "impute_mean"
    IMPUTE_MEDIAN = "impute_median"


class ImportanceMethod(ContractEnum):
    COEFFICIENT = "coefficient"
    PERMUTATION = "permutation"
    IMPURITY = "impurity"


class MetricName(ContractEnum):
    """Metrics a model comparison may rank by (lower is better except r2)."""

    RMSE = "rmse"
    MAE = "mae"
    R2 = "r2"
    MAPE = "mape"


class ImpactStrategy(ContractEnum):
    """How WO-0003 measures a combination's impact."""

    MAIN_EFFECT = "main_effect"
    RANGE_SWEEP = "range_sweep"


class GenerationStrategy(ContractEnum):
    """How WO-0001 builds a combination design."""

    FULL_FACTORIAL = "full_factorial"
    RANDOM = "random"
    LATIN_HYPERCUBE = "latin_hypercube"
    CUSTOM = "custom"


class UpdateTriggerType(ContractEnum):
    """Why an adaptive update was requested."""

    MANUAL = "manual"
    SCHEDULED = "scheduled"
    DATA_THRESHOLD = "data_threshold"
    DRIFT_DETECTED = "drift_detected"
    PERFORMANCE_DEGRADATION = "performance_degradation"
    API = "api"


class UpdateStrategy(ContractEnum):
    """How a candidate is trained."""

    FULL_RETRAIN = "full_retrain"
    INCREMENTAL = "incremental"
    WINDOWED = "windowed"
    CHALLENGER = "challenger"


class JobStatus(ContractEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class JobStep(ContractEnum):
    VALIDATE_INPUT = "validate_input"
    BUILD_SNAPSHOT = "build_snapshot"
    TRAIN_CANDIDATE = "train_candidate"
    EVALUATE_CANDIDATE = "evaluate_candidate"
    COMPARE_MODELS = "compare_models"
    VALIDATE_CANDIDATE = "validate_candidate"
    PROMOTE = "promote"
    REJECT = "reject"
    FINALIZE = "finalize"


class StepStatus(ContractEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class ValidationSeverity(ContractEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class DatasetFormat(ContractEnum):
    CSV = "csv"
    XLSX = "xlsx"
    JSON = "json"


class PromotionDecisionType(ContractEnum):
    PROMOTED = "promoted"
    REJECTED = "rejected"
    HELD = "held"
