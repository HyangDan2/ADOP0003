"""WO-0003 — Adaptive Learning & Update Engine (owner: Subagent C).

Public surface:

* :class:`AdaptiveLearningEngine` — ``AdaptiveEngineProtocol`` implementation.
* :class:`PromotionPolicy`, :class:`EngineSettings` — A05 thresholds and engine
  settings ("성능 허용 기준 및 변경량 기준은 설정으로 관리한다").
* :class:`LearningStrategyBenchmark` — A02 benchmark used as ADR evidence.
* :class:`UpdateOrchestrator` — the eleven-step adaptive update workflow.

WO-R11-0001 adds the streaming strategies (``rls``, ``forgetting_sgd``,
``incremental``, ``windowed``) and their evidence layer:

* :func:`resolve_strategy_parameters` — which parameters belong to which strategy,
* :func:`build_design_basis` — the fitted model's own design matrix, in stream order,
* :func:`fit_strategy` / :func:`detect_drift` — estimation and drift evidence,
* :func:`run_controlled_comparison` — the stationary/drifting comparison the Gate A
  acceptance criteria are stated against (also reachable as
  ``AdaptiveLearningEngine.evaluate_strategies``).

The engine depends only on ``backend/core/contracts`` plus the injected
``DataEngineProtocol`` / ``RegressionEngineProtocol``; it never imports another
module or the mock engines.
"""

from __future__ import annotations

from .benchmark import LearningStrategyBenchmark
from .config import EngineSettings, PromotionPolicy, PolicyError, SUPPORTED_STRATEGIES
from .engine import AdaptiveLearningEngine
from .strategies import (
    RETRAIN_STRATEGIES,
    STREAMING_STRATEGIES,
    StrategyError,
    StrategyFit,
    StrategyParameters,
    build_design_basis,
    detect_drift,
    fit_strategy,
    resolve_strategy_parameters,
    run_controlled_comparison,
)
from .workflow import UpdateOrchestrator

__all__ = [
    "AdaptiveLearningEngine",
    "EngineSettings",
    "LearningStrategyBenchmark",
    "PolicyError",
    "PromotionPolicy",
    "RETRAIN_STRATEGIES",
    "STREAMING_STRATEGIES",
    "SUPPORTED_STRATEGIES",
    "StrategyError",
    "StrategyFit",
    "StrategyParameters",
    "UpdateOrchestrator",
    "build_design_basis",
    "detect_drift",
    "fit_strategy",
    "resolve_strategy_parameters",
    "run_controlled_comparison",
]
