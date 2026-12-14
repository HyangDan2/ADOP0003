"""Dataset validation for WO-0001 (D03/D04/D05).

Produces the frozen ``DatasetValidationReport``. The same code validates live data
and the content of an immutable snapshot, so a restored or imported dataset is
checked with identical rules.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Iterable, Sequence

from backend.core.contracts.dto import (
    DatasetCoverage,
    DatasetValidationReport,
    ValidationIssue,
)
from backend.core.contracts.entities import Combination, Factor, Measurement, Response
from backend.core.contracts.enums import (
    ConstraintType,
    DataValueType,
    ExclusionStatus,
    FactorType,
    ValidationSeverity,
)

SUM_TOLERANCE = 1e-6

# R1.1 (WO-R11-0003, Gate B §6 c): an *advisory* band for SUM_100_GROUP diagnostics.
# 0 (the default) keeps the R1.0 rule exactly — a group sum outside ``SUM_TOLERANCE``
# is an error. Setting it widens the band in which a deviation is reported as a
# WARNING (with the deviation in the issue context) instead of invalidating the
# dataset. The band is an operator choice on purpose: Gate A §6.11 leaves the
# real-world tolerance unconfirmed and forbids pinning one by default.
SUM_ADVISORY_TOLERANCE_ENV = "AMRE_SUM_100_ADVISORY_TOLERANCE"
DEFAULT_SUM_ADVISORY_TOLERANCE = 0.0


def sum_advisory_tolerance() -> float:
    """Advisory deviation band for group sums (0 disables the warning band)."""

    raw = os.environ.get(SUM_ADVISORY_TOLERANCE_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_SUM_ADVISORY_TOLERANCE
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_SUM_ADVISORY_TOLERANCE
    return value if value > 0.0 else DEFAULT_SUM_ADVISORY_TOLERANCE


def _issue(
    code: str,
    severity: ValidationSeverity,
    message: str,
    *,
    combination_id: str | None = None,
    response_id: str | None = None,
    factor_id: str | None = None,
    row_index: int | None = None,
    context: dict | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        severity=severity,
        message=message,
        combination_id=combination_id,
        response_id=response_id,
        factor_id=factor_id,
        row_index=row_index,
        context=context or {},
    )


def build_report(
    *,
    project_id: str,
    factors: Sequence[Factor],
    responses: Sequence[Response],
    combinations: Sequence[Combination],
    measurements: Sequence[Measurement],
    now: datetime,
    snapshot_id: str | None = None,
    extra_issues: Iterable[ValidationIssue] = (),
    snapshot_hash_valid: bool = True,
) -> DatasetValidationReport:
    issues: list[ValidationIssue] = []
    factor_by_id = {factor.factor_id: factor for factor in factors}
    response_by_id = {response.response_id: response for response in responses}
    levels_by_factor = {
        factor.factor_id: {level.level_id for level in factor.levels} for factor in factors
    }

    if not factors:
        issues.append(_issue("no_factors", ValidationSeverity.ERROR, "project has no factors"))
    if not responses:
        issues.append(_issue("no_responses", ValidationSeverity.ERROR, "project has no responses"))

    if snapshot_id is not None and not snapshot_hash_valid:
        issues.append(
            _issue(
                "snapshot_content_hash_mismatch",
                ValidationSeverity.ERROR,
                f"snapshot {snapshot_id} payload does not match its content_hash",
                context={"snapshot_id": snapshot_id},
            )
        )

    by_combination: dict[str, list[Measurement]] = {}
    for measurement in measurements:
        by_combination.setdefault(measurement.combination_id, []).append(measurement)

    group_values: dict[tuple[str, str], dict[str, float]] = {}
    actual_combinations: set[str] = set()
    missing_by_combination: dict[str, int] = {}

    for combination in combinations:
        combo_actual = 0
        missing_values = 0

        for factor_id, value in combination.factor_values.items():
            factor = factor_by_id.get(factor_id)
            if factor is None:
                issues.append(
                    _issue(
                        "unknown_factor",
                       ValidationSeverity.ERROR,
                        "combination references a factor that no longer exists",
                        combination_id=combination.combination_id,
                        factor_id=factor_id,
                    )
                )
                continue
            if factor.factor_type is FactorType.CATEGORICAL:
                if not isinstance(value, str) or value not in levels_by_factor[factor_id]:
                    issues.append(
                        _issue(
                            "unknown_level",
                            ValidationSeverity.ERROR,
                            f"value {value!r} is not a level of {factor.name}",
                            combination_id=combination.combination_id,
                            factor_id=factor_id,
                        )
                    )
            else:
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    issues.append(
                        _issue(
                            "invalid_factor_value",
                            ValidationSeverity.ERROR,
                            f"value {value!r} is not numeric for {factor.name}",
                            combination_id=combination.combination_id,
                            factor_id=factor_id,
                        )
                    )
                elif factor.range is not None and not factor.range.contains(float(value)):
                    issues.append(
                        _issue(
                            "out_of_range_factor",
                            ValidationSeverity.ERROR,
                            f"value {value!r} is outside the range of {factor.name}",
                            combination_id=combination.combination_id,
                            factor_id=factor_id,
                        )
                    )

        for factor in factors:
            if factor.factor_id not in combination.factor_values:
                issues.append(
                    _issue(
                        "missing_factor_value",
                        ValidationSeverity.ERROR,
                        f"combination is missing factor {factor.name}",
                        combination_id=combination.combination_id,
                        factor_id=factor.factor_id,
                    )
                )

        rows = by_combination.get(combination.combination_id, [])
        seen_actual: set[str] = set()
        for measurement in rows:
            response = response_by_id.get(measurement.response_id)
            if response is None:
                issues.append(
                    _issue(
                        "unknown_response",
                        ValidationSeverity.ERROR,
                        "measurement references a response that no longer exists",
                        combination_id=combination.combination_id,
                        response_id=measurement.response_id,
                    )
                )
                continue
            if measurement.value_type is DataValueType.MISSING:
                missing_values += 1
                continue
            if measurement.value_type is DataValueType.PREDICTED:
                continue

            combo_actual += 1
            if measurement.response_id in seen_actual:
                issues.append(
                    _issue(
                        "duplicate_actual",
                        ValidationSeverity.ERROR,
                        f"duplicate ACTUAL measurement for {response.name}",
                        combination_id=combination.combination_id,
                        response_id=response.response_id,
                    )
                )
            seen_actual.add(measurement.response_id)
            value = measurement.effective_value
            if value is None:
                continue
            if response.min_value is not None and value < response.min_value - SUM_TOLERANCE:
                issues.append(
                    _issue(
                        "below_minimum",
                        ValidationSeverity.ERROR,
                        f"{response.name}={value} is below {response.min_value}",
                        combination_id=combination.combination_id,
                        response_id=response.response_id,
                    )
                )
            if response.max_value is not None and value > response.max_value + SUM_TOLERANCE:
                issues.append(
                    _issue(
                        "above_maximum",
                        ValidationSeverity.ERROR,
                        f"{response.name}={value} is above {response.max_value}",
                        combination_id=combination.combination_id,
                        response_id=response.response_id,
                    )
                )
            if response.constraint_type is ConstraintType.SUM_100_GROUP and response.group_id:
                group_values.setdefault((combination.combination_id, response.group_id), {})[
                    response.response_id
                ] = value

        if combo_actual:
            actual_combinations.add(combination.combination_id)
        if combination.exclusion_status is ExclusionStatus.EXCLUDED and combo_actual:
            issues.append(
                _issue(
                    "excluded_combination_measured",
                    ValidationSeverity.WARNING,
                    "an excluded combination carries ACTUAL data; it will not be used for fitting",
                    combination_id=combination.combination_id,
                )
            )
        if not rows:
            issues.append(
                _issue(
                    "unmeasured_combination",
                    ValidationSeverity.WARNING,
                    "combination has no measurement of any type",
                    combination_id=combination.combination_id,
                )
            )
        elif missing_values and not combo_actual:
            issues.append(
                _issue(
                    "all_missing",
                    ValidationSeverity.INFO,
                    "combination has only MISSING values",
                    combination_id=combination.combination_id,
                )
            )
        missing_by_combination[combination.combination_id] = missing_values

    for (combination_id, group_id), values in group_values.items():
        group_responses = [
            response
            for response in responses
            if response.group_id == group_id
            and response.constraint_type is ConstraintType.SUM_100_GROUP
        ]
        if len(group_responses) < 2:
            continue
        names = {response.response_id: response.name for response in group_responses}
        shares = {names[response_id]: value for response_id, value in values.items()}
        if len(values) == len(group_responses):
            total = sum(values.values())
            deviation = total - 100.0
            if abs(deviation) > SUM_TOLERANCE:
                advisory = sum_advisory_tolerance()
                context = {
                    "group_id": group_id,
                    "total": total,
                    "deviation": deviation,
                    "tolerance": SUM_TOLERANCE,
                    "advisory_tolerance": advisory,
                    "measured": len(values),
                    "expected": len(group_responses),
                    "responses": shares,
                }
                if advisory > SUM_TOLERANCE and abs(deviation) <= advisory:
                    # Inside the operator's advisory band: report it, keep the
                    # dataset valid, and carry the numbers instead of a bare pass.
                    issues.append(
                        _issue(
                            "sum_100_group_deviation",
                            ValidationSeverity.WARNING,
                            f"group {group_id!r} sums to {total:.6f} "
                            f"(deviation {deviation:+.6f}) — inside the advisory band "
                            f"of {advisory:g}; treat as a rounding/diagnostic signal",
                            combination_id=combination_id,
                            context=context,
                        )
                    )
                else:
                    issues.append(
                        _issue(
                            "sum_100_group_mismatch",
                            ValidationSeverity.ERROR,
                            f"group {group_id!r} sums to {total:.4f}, not 100 "
                            f"(deviation {deviation:+.4f})",
                            combination_id=combination_id,
                            context=context,
                        )
                    )
        else:
            missing = [
                response.name
                for response in group_responses
                if response.response_id not in values
            ]
            issues.append(
                _issue(
                    "sum_100_group_incomplete",
                    ValidationSeverity.INFO,
                    f"group {group_id!r} is not fully measured for this combination",
                    combination_id=combination_id,
                    context={
                        "group_id": group_id,
                        "measured": len(values),
                        "expected": len(group_responses),
                        "measured_responses": sorted(shares),
                        "missing_responses": missing,
                    },
                )
            )

    predicted_count = sum(
        1 for measurement in measurements if measurement.value_type is DataValueType.PREDICTED
    )
    if predicted_count:
        issues.append(
            _issue(
                "predicted_values_present",
                ValidationSeverity.INFO,
                f"{predicted_count} PREDICTED value(s) are stored and never used as ACTUAL",
            )
        )

    issues.extend(extra_issues)

    error_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.ERROR)
    warning_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.WARNING)
    info_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.INFO)

    included = [
        combination
        for combination in combinations
        if combination.exclusion_status is ExclusionStatus.INCLUDED
    ]
    included_ids = {combination.combination_id for combination in included}
    measured_included = len(actual_combinations & included_ids)
    coverage = DatasetCoverage(
        factor_count=len(factors),
        response_count=len(responses),
        combination_count=len(combinations),
        included_combination_count=len(included),
        excluded_combination_count=len(combinations) - len(included),
        measured_combinations=measured_included,
        missing_combinations=len(included_ids) - measured_included,
        actual_measurements=sum(
            1 for measurement in measurements if measurement.value_type is DataValueType.ACTUAL
        ),
        predicted_measurements=predicted_count,
        missing_measurements=sum(
            1 for measurement in measurements if measurement.value_type is DataValueType.MISSING
        ),
        responses_with_data=len(
            {
                measurement.response_id
                for measurement in measurements
                if measurement.value_type is DataValueType.ACTUAL
            }
        ),
    )
    return DatasetValidationReport(
        project_id=project_id,
        snapshot_id=snapshot_id,
        checked_at=now,
        is_valid=error_count == 0,
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        issues=issues,
        coverage=coverage,
    )


def merge_reports(
    base: DatasetValidationReport, extra_issues: Sequence[ValidationIssue], *, now: datetime
) -> DatasetValidationReport:
    """Append import-specific issues to a validation report without losing coverage."""
    issues = list(base.issues) + list(extra_issues)
    error_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.ERROR)
    warning_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.WARNING)
    info_count = sum(1 for issue in issues if issue.severity is ValidationSeverity.INFO)
    return base.model_copy(
        update={
            "checked_at": now,
            "issues": issues,
            "error_count": error_count,
            "warning_count": warning_count,
            "info_count": info_count,
            "is_valid": error_count == 0,
        }
    )


__all__ = ["build_report", "merge_reports", "SUM_TOLERANCE", "sum_advisory_tolerance"]
