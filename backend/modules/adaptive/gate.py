"""WO-0003 A05 — the promotion gate.

A candidate is never activated directly. Before promotion the gate verifies, with the
thresholds of a :class:`PromotionPolicy` document:

1. training success (coefficients and evaluation exist),
2. performance on one common validation basis (the same dataset snapshot),
3. numerical stability (finite coefficients, bounded magnitude, sane spread),
4. response constraint compliance of the full re-prediction,
5. excessive prediction shift against the base model,
6. data sufficiency,
7. full valid-combination re-prediction success.

An unsatisfied gate is reported as FAIL — never as PASS. A candidate without a base
model uses the documented initial-model policy: comparison-dependent checks are
recorded as non-blocking and reported as such.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from backend.core.contracts.entities import EvaluationMetrics, ModelVersion
from backend.core.contracts.errors import (
    AMREError,
    ConstraintViolationError,
    ErrorCode,
    InsufficientDataError,
    detail,
)

from .analysis import HIGHER_IS_BETTER, metric_value, recompute_constraint_violations
from .config import PromotionPolicy
from .records import GateCheck, PredictionSnapshot, PromotionGateReport

#: Numeric slack when comparing a prediction to a contractual response bound.
CONSTRAINT_TOLERANCE = 1e-6


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _passed(name: str, actual: Any, threshold: Any, reason: str, code: str) -> GateCheck:
    return GateCheck(
        name=name, passed=True, code=code, actual=actual, threshold=threshold, reason=reason
    )


def _failed(
    name: str, actual: Any, threshold: Any, reason: str, code: str, blocking: bool = True
) -> GateCheck:
    return GateCheck(
        name=name,
        passed=False,
        code=code,
        actual=actual,
        threshold=threshold,
        reason=reason,
        blocking=blocking,
    )


def _skipped(name: str, reason: str, code: str) -> GateCheck:
    return GateCheck(
        name=name,
        passed=True,
        code=code,
        actual=None,
        threshold=None,
        reason=reason,
        blocking=False,
    )


class PromotionGate:
    """Evaluates the seven R1.0 gate checks against supplied evidence."""

    def __init__(self, policy: PromotionPolicy) -> None:
        self.policy = policy.validate()

    # -- individual checks ------------------------------------------------
    def _check_training(self, candidate: ModelVersion) -> GateCheck:
        code = ErrorCode.VALIDATION_ERROR.value
        if candidate.coefficients is None:
            return _failed(
                "training_success",
                None,
                1,
                "candidate carries no coefficients (training did not produce an artifact)",
                code,
            )
        responses = {entry.response_id for entry in candidate.response_schema}
        # A response is covered when it has an intercept; a sparse algorithm (lasso) may
        # legitimately drop every term of a response to zero.
        intercepts = candidate.coefficients.intercept
        absent = sorted(responses - set(intercepts))
        if absent:
            return _failed(
                "training_success",
                {"missing_intercepts": absent},
                "an intercept for every response",
                f"candidate has no intercept for {absent}",
                code,
            )
        if not candidate.coefficients.terms:
            return _failed(
                "training_success",
                {"terms": 0},
                ">0 coefficient terms",
                "candidate has no coefficient terms",
                code,
            )
        if candidate.evaluation_metrics is None:
            return _failed(
                "training_success",
                None,
                "evaluation present",
                "candidate has no evaluation metrics",
                code,
            )
        return _passed(
            "training_success",
            {"terms": len(candidate.coefficients.terms), "responses": len(responses)},
            "an intercept for every response and at least one term",
            "training produced coefficients and evaluation metrics",
            code,
        )

    def _check_performance(
        self,
        candidate_metrics: EvaluationMetrics,
        base_metrics: EvaluationMetrics | None,
    ) -> GateCheck:
        code = ErrorCode.CONSTRAINT_VIOLATION.value
        metric = self.policy.metric
        try:
            candidate_value = metric_value(candidate_metrics, metric)
        except Exception as exc:  # noqa: BLE001 - missing metric is a gate failure
            return _failed(
                "validation_performance", None, "metric present", str(exc), code
            )
        if not math.isfinite(candidate_value):
            return _failed(
                "validation_performance",
                candidate_value,
                "finite",
                f"candidate {metric.value} is not finite",
                code,
            )
        if self.policy.min_r2 is not None:
            r2 = candidate_metrics.r2_macro
            if r2 is None or r2 < self.policy.min_r2:
                return _failed(
                    "validation_performance",
                    {"r2_macro": r2},
                    {"min_r2": self.policy.min_r2},
                    f"candidate R² {r2} is below the policy floor {self.policy.min_r2}",
                    code,
                )
        if base_metrics is None:
            return _skipped(
                "validation_performance",
                f"initial model: no base model to compare; {metric.value}={candidate_value:.6g}",
                code,
            )
        base_value = metric_value(base_metrics, metric)
        ratio = self.policy.max_metric_degradation_ratio
        if metric in HIGHER_IS_BETTER:
            allowed = base_value - ratio * abs(base_value)
            passed = candidate_value >= allowed
        else:
            allowed = base_value + ratio * abs(base_value)
            passed = candidate_value <= allowed
        if not passed:
            return _failed(
                "validation_performance",
                {"candidate": candidate_value, "base": base_value},
                {"metric": metric.value, "allowed": allowed, "ratio": ratio},
                (
                    f"candidate {metric.value} {candidate_value:.6g} is worse than the allowed "
                    f"{allowed:.6g} (base {base_value:.6g}, tolerance {ratio:.0%})"
                ),
                code,
            )
        return _passed(
            "validation_performance",
            {"candidate": candidate_value, "base": base_value},
            {"metric": metric.value, "allowed": allowed, "ratio": ratio},
            f"candidate {metric.value} {candidate_value:.6g} is within tolerance of base {base_value:.6g}",
            code,
        )

    def _check_stability(self, candidate: ModelVersion) -> GateCheck:
        code = ErrorCode.VALIDATION_ERROR.value
        assert candidate.coefficients is not None  # guarded by training_success first
        values = [float(term.coefficient) for term in candidate.coefficients.terms]
        values.extend(float(value) for value in candidate.coefficients.intercept.values())
        if not values:
            return _failed("numerical_stability", 0, ">=1 coefficient", "no coefficients", code)
        if any(not math.isfinite(value) for value in values):
            return _failed(
                "numerical_stability",
                "non-finite",
                "all coefficients finite",
                "candidate contains NaN or infinite coefficients",
                code,
            )
        magnitude = max(abs(value) for value in values)
        if magnitude > self.policy.max_coefficient_magnitude:
            return _failed(
                "numerical_stability",
                magnitude,
                self.policy.max_coefficient_magnitude,
                f"largest |coefficient| {magnitude:.6g} exceeds the policy bound",
                code,
            )
        non_zero = [
            abs(term.coefficient)
            for term in candidate.coefficients.terms
            if abs(term.coefficient) > 1e-12
        ]
        spread = (max(non_zero) / min(non_zero)) if len(non_zero) > 1 else 1.0
        strategy_numerical = self._strategy_numerical(candidate)
        rank_deficient = bool(strategy_numerical.get("rank_deficient")) if strategy_numerical else False
        if spread > self.policy.max_condition_proxy and not rank_deficient:
            return _failed(
                "numerical_stability",
                spread,
                self.policy.max_condition_proxy,
                (
                    "standardized coefficient spread suggests an ill-conditioned design "
                    "(heuristic: intercepts are excluded from the spread)"
                ),
                code,
            )
        metrics = candidate.evaluation_metrics
        if metrics is None or metrics.rmse_macro is None or not math.isfinite(metrics.rmse_macro):
            return _failed(
                "numerical_stability",
                None,
                "finite rmse",
                "candidate evaluation has no finite RMSE",
                code,
            )
        strategy = self._check_strategy_evidence(candidate)
        if strategy is not None:
            if not strategy.passed:
                return strategy
            return _passed(
                "numerical_stability",
                {
                    "max_abs_coefficient": magnitude,
                    "spread": spread,
                    **(strategy.actual if isinstance(strategy.actual, dict) else {}),
                },
                {
                    "max_abs_coefficient": self.policy.max_coefficient_magnitude,
                    "spread": self.policy.max_condition_proxy,
                    **(strategy.threshold if isinstance(strategy.threshold, dict) else {}),
                },
                "coefficients are finite and bounded; the strategy's numerical evidence "
                "is within its guard"
                + (
                    "; the design is rank deficient, so the minimum-norm solution's "
                    "near-zero coefficients are expected and the spread heuristic is not "
                    "applied"
                    if rank_deficient
                    else ""
                ),
                code,
            )
        return _passed(
            "numerical_stability",
            {"max_abs_coefficient": magnitude, "spread": spread},
            {
                "max_abs_coefficient": self.policy.max_coefficient_magnitude,
                "spread": self.policy.max_condition_proxy,
            },
            "coefficients are finite and bounded",
            code,
        )

    @staticmethod
    def _strategy_numerical(candidate: ModelVersion) -> dict[str, Any]:
        diagnostics = candidate.training_diagnostics or {}
        numerical = diagnostics.get("numerical") if isinstance(diagnostics, dict) else None
        return numerical if isinstance(numerical, dict) else {}

    def _check_strategy_evidence(self, candidate: ModelVersion) -> GateCheck | None:
        """Verify the numerical evidence a streaming strategy recorded on the candidate.

        A strategy candidate carries ``training_diagnostics["numerical"]``: the design's
        condition number, whether the run diverged, the drift verdict and the ratio of
        its own accuracy to the full-retrain reference. A candidate without that block
        (a plain full retrain) is not affected by any of this. A candidate whose run
        diverged, whose design is ill-conditioned, or whose post-update accuracy misses
        the Gate A bound is blocked — a strategy is never promoted because it is new.
        """

        diagnostics = candidate.training_diagnostics or {}
        numerical = diagnostics.get("numerical") if isinstance(diagnostics, dict) else None
        if not isinstance(numerical, dict) or not numerical:
            return None
        strategy_name = str(diagnostics.get("strategy") or candidate.update_strategy or "strategy")
        code = ErrorCode.VALIDATION_ERROR.value
        evidence: dict[str, Any] = {
            "strategy": strategy_name,
            "condition_number": numerical.get("condition_number"),
            "diverged": numerical.get("diverged"),
            "degradation_vs_reference": numerical.get("degradation_vs_reference"),
            "drift": numerical.get("drift"),
            "recursion_delta": numerical.get("recursion_delta"),
            "rank_deficient": numerical.get("rank_deficient"),
        }
        threshold: dict[str, Any] = {
            "max_condition_number": self.policy.max_condition_proxy,
            "max_stationary_degradation_ratio": self.policy.max_stationary_degradation_ratio,
            "max_drift_degradation_ratio": self.policy.max_drift_degradation_ratio,
        }
        if numerical.get("diverged"):
            return _failed(
                "numerical_stability",
                evidence,
                threshold,
                f"strategy {strategy_name} diverged: {numerical.get('message') or 'no reason recorded'}",
                code,
            )
        if numerical.get("condition_number_finite") is False:
            return _failed(
                "numerical_stability",
                evidence,
                threshold,
                (
                    f"strategy {strategy_name} ran on a design whose identifiable subspace "
                    "has no usable condition number"
                ),
                code,
            )
        condition = numerical.get("condition_number")
        if condition is not None:
            try:
                value = float(condition)
            except (TypeError, ValueError):
                value = float("inf")
            if not math.isfinite(value) or value > self.policy.max_condition_proxy:
                return _failed(
                    "numerical_stability",
                    evidence,
                    threshold,
                    (
                        f"strategy {strategy_name} ran on a design whose condition number "
                        f"{value:.6g} exceeds the policy bound "
                        f"{self.policy.max_condition_proxy:.6g}"
                    ),
                    code,
                )
        degradation = numerical.get("degradation_vs_reference")
        drift = numerical.get("drift") if isinstance(numerical.get("drift"), dict) else {}
        drifting = bool(drift.get("detected"))
        limit = (
            self.policy.max_drift_degradation_ratio
            if drifting
            else self.policy.max_stationary_degradation_ratio
        )
        if degradation is not None:
            try:
                ratio = float(degradation)
            except (TypeError, ValueError):
                ratio = float("inf")
            if numerical.get("degradation_finite") is False or not math.isfinite(ratio) or ratio > limit:
                return _failed(
                    "numerical_stability",
                    evidence,
                    threshold,
                    (
                        f"strategy {strategy_name} is {ratio:.4%} less accurate than the "
                        f"full-retrain reference on the same basis; the "
                        f"{'drift' if drifting else 'stationary'} bound is {limit:.2%}"
                        " (Gate A §6.6/§6.7)"
                    ),
                    code,
                )
        return _passed(
            "numerical_stability",
            evidence,
            threshold,
            f"strategy {strategy_name} passed its numerical and accuracy guard",
            code,
        )

    def _check_constraints(
        self, snapshot: PredictionSnapshot, candidate: ModelVersion
    ) -> GateCheck:
        """Verify response constraints from the re-predicted values themselves.

        The gate recomputes the bounds from the model's own response schema instead of
        trusting the regression engine's violation list, so a prediction that breaks a
        bound is caught even if it was reported as clean (defence in depth).
        """

        code = ErrorCode.CONSTRAINT_VIOLATION.value
        predicted = snapshot.predicted_count
        if predicted == 0:
            return _failed(
                "response_constraints",
                0,
                ">0 predictions",
                "re-prediction produced no values to verify",
                code,
            )
        recomputed = recompute_constraint_violations(
            snapshot.predictions, candidate.response_schema
        )
        reported = {
            combination_id
            for combination_id, records in snapshot.constraint_violations.items()
            if records
        }
        violating = set(recomputed) | reported
        rate = len(violating) / predicted
        evidence = {
            "violating_combinations": len(violating),
            "rate": rate,
            "recomputed": len(recomputed),
            "engine_reported": len(reported),
            "examples": [
                {"combination_id": combination_id, **records[0]}
                for combination_id, records in list(recomputed.items())[:10]
            ],
        }
        if rate > self.policy.max_constraint_violation_rate:
            return _failed(
                "response_constraints",
                evidence,
                self.policy.max_constraint_violation_rate,
                (
                    f"{len(violating)}/{predicted} re-predicted combinations violate a "
                    "response constraint"
                ),
                code,
            )
        return _passed(
            "response_constraints",
            evidence,
            self.policy.max_constraint_violation_rate,
            "re-predicted values respect the response constraints",
            code,
        )

    def _check_shift(
        self,
        candidate_snapshot: PredictionSnapshot,
        base_snapshot: PredictionSnapshot | None,
    ) -> GateCheck:
        code = ErrorCode.CONSTRAINT_VIOLATION.value
        if base_snapshot is None:
            return _skipped(
                "excessive_prediction_shift",
                "initial model: no previous prediction snapshot to compare against",
                code,
            )
        tolerance = max(self.policy.impact_absolute_tolerance, 1e-12)
        compared = 0
        shifted = 0
        max_ratio = 0.0
        max_at: dict[str, Any] | None = None
        for combination_id, values in candidate_snapshot.predictions.items():
            previous_values = base_snapshot.predictions.get(combination_id)
            if previous_values is None:
                continue
            combination_shifted = False
            for response_id, updated in values.items():
                previous = previous_values.get(response_id)
                if previous is None:
                    continue
                compared += 1
                ratio = abs(updated - previous) / max(abs(previous), tolerance)
                if ratio > max_ratio:
                    max_ratio = ratio
                    max_at = {
                        "combination_id": combination_id,
                        "response_id": response_id,
                        "previous": previous,
                        "updated": updated,
                        "relative_shift": ratio,
                    }
                if ratio > self.policy.max_prediction_shift_ratio:
                    combination_shifted = True
            if combination_shifted:
                shifted += 1
        if compared == 0:
            return _skipped(
                "excessive_prediction_shift",
                "no combination is covered by both prediction snapshots",
                code,
            )
        rate = shifted / compared
        if rate > self.policy.max_shifted_combination_rate:
            return _failed(
                "excessive_prediction_shift",
                {"shifted_rate": rate, "max_relative_shift": max_ratio, "at": max_at},
                {
                    "max_relative_shift": self.policy.max_prediction_shift_ratio,
                    "max_shifted_rate": self.policy.max_shifted_combination_rate,
                },
                (
                    f"{shifted}/{compared} predicted values moved more than "
                    f"{self.policy.max_prediction_shift_ratio:.0%}"
                ),
                code,
            )
        return _passed(
            "excessive_prediction_shift",
            {"shifted_rate": rate, "max_relative_shift": max_ratio, "at": max_at},
            {
                "max_relative_shift": self.policy.max_prediction_shift_ratio,
                "max_shifted_rate": self.policy.max_shifted_combination_rate,
            },
            "prediction movement stays within the configured bounds",
            code,
        )

    def _check_data(
        self,
        *,
        complete_rows: int,
        included_combinations: int,
        actual_per_response: Mapping[str, int],
    ) -> GateCheck:
        code = ErrorCode.INSUFFICIENT_DATA.value
        problems: list[str] = []
        if complete_rows < self.policy.min_complete_rows:
            problems.append(
                f"complete ACTUAL rows {complete_rows} < {self.policy.min_complete_rows}"
            )
        if included_combinations < self.policy.min_included_combinations:
            problems.append(
                f"included combinations {included_combinations} < "
                f"{self.policy.min_included_combinations}"
            )
        thin = {
            response_id: count
            for response_id, count in actual_per_response.items()
            if count < self.policy.min_actual_measurements_per_response
        }
        if thin:
            problems.append(
                f"responses below {self.policy.min_actual_measurements_per_response} actual "
                f"measurements: {thin}"
            )
        evidence = {
            "complete_rows": complete_rows,
            "included_combinations": included_combinations,
            "actual_per_response": dict(actual_per_response),
        }
        threshold = {
            "min_complete_rows": self.policy.min_complete_rows,
            "min_included_combinations": self.policy.min_included_combinations,
            "min_actual_measurements_per_response": (
                self.policy.min_actual_measurements_per_response
            ),
        }
        if problems:
            return _failed(
                "data_sufficiency", evidence, threshold, "; ".join(problems), code
            )
        return _passed(
            "data_sufficiency", evidence, threshold, "dataset is sufficient for an update", code
        )

    def _check_reprediction(self, snapshot: PredictionSnapshot) -> GateCheck:
        code = ErrorCode.INTERNAL_ERROR.value
        blockers = [
            _failed(
                "full_reprediction",
                {"predicted": snapshot.predicted_count, "requested": len(snapshot.combinations)},
                "every valid combination predicted",
                f"{snapshot.failure_count} combination(s) could not be re-predicted",
                code,
                blocking=self.policy.require_full_reprediction,
            )
        ] if snapshot.failures else []
        if snapshot.predicted_count == 0:
            return blockers[0] if blockers else _failed(
                "full_reprediction",
                0,
                ">0 predictions",
                "the valid combination set is empty",
                code,
            )
        if snapshot.predicted_count < len(snapshot.combinations):
            return blockers[0] if blockers else _failed(
                "full_reprediction",
                {"predicted": snapshot.predicted_count, "requested": len(snapshot.combinations)},
                "every valid combination predicted",
                "re-prediction is incomplete",
                code,
                blocking=self.policy.require_full_reprediction,
            )
        return _passed(
            "full_reprediction",
            {"predicted": snapshot.predicted_count},
            {"requested": len(snapshot.combinations)},
            "every valid combination was re-predicted",
            code,
        )

    # -- report -----------------------------------------------------------
    def evaluate(
        self,
        *,
        candidate: ModelVersion,
        base: ModelVersion | None,
        candidate_metrics: EvaluationMetrics | None,
        base_metrics: EvaluationMetrics | None,
        candidate_snapshot: PredictionSnapshot,
        base_snapshot: PredictionSnapshot | None,
        complete_rows: int,
        included_combinations: int,
        actual_per_response: Mapping[str, int],
        dataset_fingerprint: str,
        forced: bool = False,
        evaluated_at: datetime | None = None,
    ) -> PromotionGateReport:
        checks: list[GateCheck] = []
        training = self._check_training(candidate)
        checks.append(training)
        if candidate_metrics is None:
            checks.append(
                _failed(
                    "validation_performance",
                    None,
                    "metrics present",
                    "candidate has no evaluation metrics",
                    ErrorCode.CONSTRAINT_VIOLATION.value,
                )
            )
        else:
            checks.append(self._check_performance(candidate_metrics, base_metrics))
        if candidate.coefficients is None:
            checks.append(
                _failed(
                    "numerical_stability",
                    None,
                    "coefficients present",
                    "no coefficients to inspect",
                    ErrorCode.VALIDATION_ERROR.value,
                )
            )
        else:
            checks.append(self._check_stability(candidate))
        checks.append(self._check_constraints(candidate_snapshot, candidate))
        checks.append(self._check_shift(candidate_snapshot, base_snapshot))
        checks.append(
            self._check_data(
                complete_rows=complete_rows,
                included_combinations=included_combinations,
                actual_per_response=actual_per_response,
            )
        )
        checks.append(self._check_reprediction(candidate_snapshot))

        passed = all(check.passed for check in checks if check.blocking)
        return PromotionGateReport(
            model_version_id=candidate.model_version_id,
            base_model_version_id=base.model_version_id if base else None,
            checks=tuple(checks),
            passed=passed,
            initial_model=base is None,
            evaluated_at=(evaluated_at or utcnow()).isoformat(),
            policy_digest=self.policy.digest(),
            dataset_fingerprint=dataset_fingerprint,
            forced=forced,
        )


def gate_error(report: PromotionGateReport) -> AMREError:
    """Turn a failed gate report into the contract's error envelope."""

    failed = report.failed_checks
    details = [detail(check.name, check.reason) for check in failed]
    message = "candidate model did not satisfy the promotion gate: " + "; ".join(
        f"{check.name}: {check.reason}" for check in failed
    )
    codes = {check.code for check in failed}
    if codes == {ErrorCode.INSUFFICIENT_DATA.value} or (
        ErrorCode.INSUFFICIENT_DATA.value in codes and len(codes) == 1
    ):
        return InsufficientDataError(message, details=details)
    return ConstraintViolationError(message, details=details)


def summarize_checks(checks: Sequence[GateCheck]) -> dict[str, Any]:
    return {
        "passed": all(check.passed for check in checks if check.blocking),
        "total": len(checks),
        "failed": [check.name for check in checks if not check.passed],
    }


__all__ = ["PromotionGate", "gate_error", "summarize_checks"]
