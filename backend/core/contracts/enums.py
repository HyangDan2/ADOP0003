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
    """Algorithms supported in the contract — the linear family (WO-0002 R02).

    R1.0 scope is ``ols`` (ordinary least squares / multiple linear regression),
    ``ridge`` and ``lasso``; any other value is a request validation error (HTTP 422).

    R1.1 adds ``huber`` as the robust-regression candidate (``ADOP0003-CO-0003``
    WO-R11-0002). It is an *alternative estimator* for the same linear model, not a
    new model family: an implementation may exist only while it is validated, and
    existing R1.0 algorithms keep working unchanged. Whether a running build can
    execute ``huber`` is reported by that build, not by this enum.

    ``elastic_net`` is not a separate algorithm, and polynomial regression is not an
    algorithm at all: it is a user-selected feature transformation carried by
    ``PreprocessingRequestInput.polynomial_degree`` (default 1 = 1차항; the contract
    accepts 1 or 2). Tree ensembles stay outside the contract.
    (``ADOP0003-PO-GATE-A-CLARIFY-002`` / ``...-REV01``, ``ADOP0003-CO-0003``)
    """

    OLS = "ols"
    RIDGE = "ridge"
    LASSO = "lasso"
    HUBER = "huber"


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


class ValidationSplitMethod(ContractEnum):
    """How a 1차/2차 comparison builds its single validation split (REV.01 §2)."""

    GROUP_BY_FORMULATION = "group_by_formulation"


class PolynomialDegreeDecision(ContractEnum):
    """Outcome of the 1차 vs 2차 comparison recorded on the model version."""

    ADOPTED = "adopted"
    RETAINED = "retained"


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
    """How a candidate is trained.

    ``full_retrain`` stays the reference strategy and the fallback of every other
    one. R1.1 adds the two recursive/streaming candidates WO-R11-0001 benchmarks
    (``rls`` = recursive least squares, ``forgetting_sgd`` = SGD with a forgetting
    weight). A value being in this enum means the wire accepts it; a build that
    cannot execute a strategy must reject the request with an explicit error, never
    silently fall back to another strategy.
    """

    FULL_RETRAIN = "full_retrain"
    INCREMENTAL = "incremental"
    WINDOWED = "windowed"
    CHALLENGER = "challenger"
    RLS = "rls"
    FORGETTING_SGD = "forgetting_sgd"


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
