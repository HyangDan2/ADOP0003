"""WO-0003 configuration: promotion policy and engine settings.

WO-0003 A05 requires that "성능 허용 기준 및 변경량 기준은 설정으로 관리한다" — every
threshold the promotion gate uses therefore lives here instead of being hardcoded in
the gate or the workflow. The defaults are conservative R1.0 starting points for the
synthetic dataset; they are *not* domain-calibrated values (the PO explicitly left
현업 재료 비율·판정 임계값 undecided), so a deployment is expected to supply its own
policy document.

Nothing in this module depends on a concrete data or regression engine.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Mapping

from backend.core.contracts.enums import MetricName, UpdateStrategy, UpdateTriggerType

from .strategies import RETRAIN_STRATEGIES, STREAMING_STRATEGIES

#: Update strategies this build can execute.
#:
#: R1.0 could execute ``full_retrain`` only and treated ``challenger`` as its alias.
#: WO-R11-0001 adds the streaming strategies (``rls``, ``forgetting_sgd``,
#: ``incremental``, ``windowed``): each is a deterministic replay of the ordered
#: dataset on the candidate's own design basis, and each is promotable only through the
#: per-candidate gate evidence plus the recorded outcome of the controlled comparison
#: (``AdaptiveLearningEngine.evaluate_strategies``). ``full_retrain`` stays the reference
#: and the fallback of every other strategy.
SUPPORTED_STRATEGIES: frozenset[UpdateStrategy] = frozenset(
    RETRAIN_STRATEGIES | STREAMING_STRATEGIES
)


class PolicyError(ValueError):
    """A policy document is structurally valid but semantically unusable."""


def _require_rate(name: str, value: float) -> None:
    if not 0.0 <= float(value) <= 1.0:
        raise PolicyError(f"{name} must be within [0, 1], got {value!r}")


def _require_non_negative(name: str, value: float) -> None:
    if float(value) < 0.0:
        raise PolicyError(f"{name} must be >= 0, got {value!r}")


@dataclass(frozen=True)
class PromotionPolicy:
    """Thresholds of the WO-0003 A05 promotion gate.

    Every gate check reports its own ``actual`` and ``threshold`` so a held or
    rejected candidate always shows *why*: the policy is data, not branch logic.
    """

    # -- performance ------------------------------------------------------
    metric: MetricName = MetricName.RMSE
    #: Candidate metric may exceed the base metric by at most this ratio.
    #: ``0.0`` means "must not be worse at all".
    max_metric_degradation_ratio: float = 0.05
    #: Optional absolute floor: a candidate below this R² is blocked.
    min_r2: float | None = None

    # -- numerical stability ---------------------------------------------
    max_coefficient_magnitude: float = 1.0e6
    max_condition_proxy: float = 1.0e8
    #: A strategy candidate's post-update accuracy against the full-retrain reference on
    #: the same basis. Gate A §6.6 (stationary) and §6.7 (drifting) fix the two bounds;
    #: which of them applies is decided by the drift evidence recorded on the candidate.
    max_stationary_degradation_ratio: float = 0.005
    max_drift_degradation_ratio: float = 0.05
    #: Drift statistic above which a run is treated as drifting (residual or input shift).
    drift_threshold: float = 1.0

    # -- response constraints --------------------------------------------
    max_constraint_violation_rate: float = 0.0

    # -- excessive prediction shift (skipped for the first model) ---------
    max_prediction_shift_ratio: float = 0.25
    max_shifted_combination_rate: float = 0.50

    # -- data sufficiency -------------------------------------------------
    min_complete_rows: int = 8
    min_included_combinations: int = 4
    min_actual_measurements_per_response: int = 4

    # -- re-prediction ----------------------------------------------------
    require_full_reprediction: bool = True

    # -- impact analysis reporting ---------------------------------------
    impact_absolute_tolerance: float = 1.0e-6
    impact_top_rows: int = 20

    def validate(self) -> "PromotionPolicy":
        for name in (
            "max_metric_degradation_ratio",
            "max_constraint_violation_rate",
            "max_prediction_shift_ratio",
            "max_shifted_combination_rate",
            "max_stationary_degradation_ratio",
            "max_drift_degradation_ratio",
        ):
            _require_rate(name, getattr(self, name))
        for name in (
            "max_coefficient_magnitude",
            "max_condition_proxy",
            "impact_absolute_tolerance",
            "drift_threshold",
        ):
            _require_non_negative(name, getattr(self, name))
        if not isinstance(self.metric, MetricName):
            raise PolicyError("metric must be a MetricName")
        for name in (
            "min_complete_rows",
            "min_included_combinations",
            "min_actual_measurements_per_response",
            "impact_top_rows",
        ):
            if int(getattr(self, name)) < 1:
                raise PolicyError(f"{name} must be >= 1")
        if self.min_r2 is not None and not -1.0 <= float(self.min_r2) <= 1.0:
            raise PolicyError("min_r2 must be within [-1, 1]")
        return self

    def to_dict(self) -> dict[str, Any]:
        document = asdict(self)
        document["metric"] = self.metric.value
        return document

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "PromotionPolicy":
        prepared = dict(document)
        if "metric" in prepared:
            prepared["metric"] = MetricName(prepared["metric"])
        known = {item.name for item in fields(cls)}
        unknown = set(prepared) - known
        if unknown:
            raise PolicyError(f"unknown promotion policy keys: {sorted(unknown)}")
        return cls(**prepared).validate()

    @classmethod
    def from_file(cls, path: str | Path) -> "PromotionPolicy":
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise PolicyError("a promotion policy file must contain a JSON object")
        return cls.from_dict(document)

    def digest(self) -> str:
        """Stable digest recorded on every gate report (policy provenance)."""
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class AutoUpdatePolicy:
    """Per-project automatic update policy (A01 activate/deactivate).

    The engine does not run a scheduler; it exposes the policy, the evaluation
    (``evaluate_auto_update``) and the execution hook (``apply_auto_update``) that a
    cron job, a data-threshold trigger or the Lead Engineer's wiring can call. With
    ``enabled=False`` every automatic update is refused, which is the off switch.
    """

    enabled: bool = False
    trigger_type: UpdateTriggerType = UpdateTriggerType.DATA_THRESHOLD
    strategy: UpdateStrategy = UpdateStrategy.FULL_RETRAIN
    #: How many newly measured values justify an automatic update.
    min_new_actual_measurements: int = 1
    #: Or: force an update when the last one is older than this (``None`` disables).
    max_interval_hours: float | None = None
    #: Or: update when the active model's error on current data degrades by this ratio.
    max_metric_degradation_ratio: float | None = None
    #: Promote automatically when the gate is satisfied (still gated).
    auto_promote: bool = False

    def validate(self) -> "AutoUpdatePolicy":
        if self.strategy not in SUPPORTED_STRATEGIES:
            raise PolicyError(
                f"auto update strategy {self.strategy.value!r} is not supported in R1.0"
            )
        if self.trigger_type not in {
            UpdateTriggerType.DATA_THRESHOLD,
            UpdateTriggerType.SCHEDULED,
            UpdateTriggerType.PERFORMANCE_DEGRADATION,
            UpdateTriggerType.MANUAL,
            UpdateTriggerType.API,
        }:
            # DRIFT_DETECTED is a contract enum value and R1.1 does measure drift, but
            # nothing in this build *starts* an update from it: the drift evidence is
            # reported by the strategy evaluation and by every strategy candidate, and
            # deciding when a drift verdict should trigger a job belongs to the runtime
            # stream (WO-R11-0003). Refusing keeps the policy honest.
            raise PolicyError(
                f"auto update trigger {self.trigger_type.value!r} has no detector that "
                "starts an update in R1.1; drift is reported by evaluate_strategies and "
                "by every strategy candidate's evidence"
            )
        if int(self.min_new_actual_measurements) < 1:
            raise PolicyError("min_new_actual_measurements must be >= 1")
        if self.max_interval_hours is not None and float(self.max_interval_hours) <= 0:
            raise PolicyError("max_interval_hours must be > 0")
        if self.max_metric_degradation_ratio is not None:
            _require_non_negative(
                "max_metric_degradation_ratio", self.max_metric_degradation_ratio
            )
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "trigger_type": self.trigger_type.value,
            "strategy": self.strategy.value,
            "min_new_actual_measurements": self.min_new_actual_measurements,
            "max_interval_hours": self.max_interval_hours,
            "max_metric_degradation_ratio": self.max_metric_degradation_ratio,
            "auto_promote": self.auto_promote,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "AutoUpdatePolicy":
        prepared = dict(document)
        if "trigger_type" in prepared:
            prepared["trigger_type"] = UpdateTriggerType(prepared["trigger_type"])
        if "strategy" in prepared:
            prepared["strategy"] = UpdateStrategy(prepared["strategy"])
        known = {item.name for item in fields(cls)}
        unknown = set(prepared) - known
        if unknown:
            raise PolicyError(f"unknown auto update policy keys: {sorted(unknown)}")
        return cls(**prepared).validate()


@dataclass(frozen=True)
class EngineSettings:
    """Operational settings that are not modelling thresholds."""

    #: Absolute path of the persisted adaptive state. ``None`` keeps the engine
    #: process-local (useful for unit tests and for a mock-only deployment).
    state_path: Path | None = None
    #: Combinations per ``query_combinations`` page (contract maximum is 500).
    combination_page_size: int = 500
    #: Items per ``batch_predict`` call (contract maximum is 1000).
    prediction_batch_size: int = 500
    #: An identical update request (same trigger, base, settings and dataset) that
    #: arrives while its predecessor is in flight — or within this many seconds of a
    #: successful one — is answered with that job instead of starting a second run
    #: (A01 duplicate-execution prevention). ``0`` disables the completed-job window.
    dedupe_window_seconds: float = 300.0
    #: Measurements per ``query_measurements`` page (contract maximum is 1000).
    measurement_page_size: int = 1000
    #: Dataset fingerprint entries kept per project for edit/delete detection.
    max_fingerprints_per_project: int = 10
    #: Upper bound of measurement digests inside one fingerprint document.
    max_fingerprint_entries: int = 20_000
    #: Change-history events retained in the state document.
    max_change_events: int = 5_000
    #: Update jobs retained per project (oldest are pruned from state).
    max_jobs_per_project: int = 500
    #: Epochs of an exponentially weighted SGD run (``forgetting_sgd``/``incremental``).
    strategy_sgd_epochs: int = 400
    #: Prior covariance of the recursive estimator's streaming recursion. The reported
    #: coefficients are the exact solution of the accumulated weighted equations, so the
    #: prior cannot bias them; it only affects the intermediate recursion.
    strategy_prior_covariance: float = 1.0e12
    #: Extra user-supplied policy overrides, kept for the technical record.
    notes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.state_path is not None:
            object.__setattr__(self, "state_path", Path(self.state_path))
        for name in (
            "combination_page_size",
            "prediction_batch_size",
            "measurement_page_size",
            "max_fingerprints_per_project",
            "max_fingerprint_entries",
            "max_change_events",
            "max_jobs_per_project",
        ):
            if int(getattr(self, name)) < 1:
                raise PolicyError(f"{name} must be >= 1")
        if self.combination_page_size > 500:
            raise PolicyError("combination_page_size cannot exceed the contract limit of 500")
        if self.prediction_batch_size > 1000:
            raise PolicyError("prediction_batch_size cannot exceed the contract limit of 1000")
        if self.measurement_page_size > 1000:
            raise PolicyError("measurement_page_size cannot exceed the contract limit of 1000")
        if float(self.dedupe_window_seconds) < 0:
            raise PolicyError("dedupe_window_seconds must be >= 0")
        if int(self.strategy_sgd_epochs) < 1:
            raise PolicyError("strategy_sgd_epochs must be >= 1")
        if not float(self.strategy_prior_covariance) > 0:
            raise PolicyError("strategy_prior_covariance must be strictly positive")

    def to_dict(self) -> dict[str, Any]:
        document = asdict(self)
        document["state_path"] = str(self.state_path) if self.state_path else None
        return document


__all__ = [
    "SUPPORTED_STRATEGIES",
    "PolicyError",
    "PromotionPolicy",
    "AutoUpdatePolicy",
    "EngineSettings",
]
