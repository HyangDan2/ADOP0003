"""WO-0002 — Regression & Prediction Engine (owner: Subagent B).

Public surface:

* :class:`~backend.modules.regression.engine.RegressionEngine` — the
  ``RegressionEngineProtocol`` implementation used by the product path.
* :class:`~backend.modules.regression.dataset.DataEngineDatasetSource` — the WO-0001
  adapter; ``RegressionEngine(data_engine)`` wires it automatically.
* :class:`~backend.modules.regression.dataset.StaticDatasetSource` — pre-built bundles
  for numerical tests.
* :class:`~backend.modules.regression.synthetic.SyntheticDataset` builders.

Contracts are frozen: this package never edits ``backend/core/contracts``.
"""

from .algorithms import (
    DEFAULT_HYPERPARAMETERS,
    LinearSolution,
    UnidentifiableRegressionError,
    resolve_hyperparameters,
)
from .constraints import (
    ConstraintPolicy,
    ProjectionOutcome,
    check_constraints,
    policy_from_hyperparameters,
    project_constraints,
)
from .diagnostics import (
    ResponseDiagnostics,
    build_training_diagnostics,
    multicollinearity_summary,
    response_diagnostics,
)
from .uncertainty import (
    INTERVAL_LEVEL,
    IntervalState,
    build_interval_state,
    coverage_rate,
    interval_state_from_model,
)
from .analysis import (
    CoefficientAnalysis,
    FactorImpactReport,
    PredictionExplanation,
    ResidualAnalysis,
)
from .artifacts import SERIALIZER_VERSION, ArtifactStore, build_artifact, restore_model
from .dataset import (
    DataEngineDatasetSource,
    DatasetBundle,
    DatasetSource,
    StaticDatasetSource,
    TrainingRow,
    prepare_training_rows,
)
from .degree import DegreeComparisonOutcome, compare_degrees
from .engine import (
    ENGINE_VERSION,
    InMemoryModelRepository,
    ModelRepository,
    RegressionEngine,
)
from .features import FeatureLayout, FittedPreprocessor, factor_specs
from .synthetic import (
    CategoricalFactor,
    ContinuousFactor,
    SyntheticDataset,
    SyntheticResponse,
    build_dataset,
)

__all__ = [
    "ENGINE_VERSION",
    "SERIALIZER_VERSION",
    "RegressionEngine",
    "ModelRepository",
    "InMemoryModelRepository",
    "DatasetSource",
    "DatasetBundle",
    "DataEngineDatasetSource",
    "StaticDatasetSource",
    "TrainingRow",
    "prepare_training_rows",
    "FeatureLayout",
    "FittedPreprocessor",
    "factor_specs",
    "DEFAULT_HYPERPARAMETERS",
    "LinearSolution",
    "UnidentifiableRegressionError",
    "resolve_hyperparameters",
    "ConstraintPolicy",
    "ProjectionOutcome",
    "check_constraints",
    "policy_from_hyperparameters",
    "project_constraints",
    "ResponseDiagnostics",
    "build_training_diagnostics",
    "multicollinearity_summary",
    "response_diagnostics",
    "INTERVAL_LEVEL",
    "IntervalState",
    "build_interval_state",
    "coverage_rate",
    "interval_state_from_model",
    "DegreeComparisonOutcome",
    "compare_degrees",
    "CoefficientAnalysis",
    "ResidualAnalysis",
    "FactorImpactReport",
    "PredictionExplanation",
    "ArtifactStore",
    "build_artifact",
    "restore_model",
    "ContinuousFactor",
    "CategoricalFactor",
    "SyntheticResponse",
    "SyntheticDataset",
    "build_dataset",
]
