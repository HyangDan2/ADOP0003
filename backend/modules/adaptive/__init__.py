"""WO-0003 — Adaptive Learning & Update Engine (owner: Subagent C).

Public surface:

* :class:`AdaptiveLearningEngine` — ``AdaptiveEngineProtocol`` implementation.
* :class:`PromotionPolicy`, :class:`EngineSettings` — A05 thresholds and engine
  settings ("성능 허용 기준 및 변경량 기준은 설정으로 관리한다").
* :class:`LearningStrategyBenchmark` — A02 benchmark used as ADR evidence.
* :class:`UpdateOrchestrator` — the eleven-step adaptive update workflow.

The engine depends only on ``backend/core/contracts`` plus the injected
``DataEngineProtocol`` / ``RegressionEngineProtocol``; it never imports another
module or the mock engines.
"""

from __future__ import annotations

from .benchmark import LearningStrategyBenchmark
from .config import EngineSettings, PromotionPolicy, PolicyError, SUPPORTED_STRATEGIES
from .engine import AdaptiveLearningEngine
from .workflow import UpdateOrchestrator

__all__ = [
    "AdaptiveLearningEngine",
    "EngineSettings",
    "LearningStrategyBenchmark",
    "PolicyError",
    "PromotionPolicy",
    "SUPPORTED_STRATEGIES",
    "UpdateOrchestrator",
]
