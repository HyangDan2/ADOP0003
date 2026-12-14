"""Linear algorithms for R1.0 — OLS/multiple linear regression, Ridge and Lasso.

Only the three frozen algorithms exist (``ols``, ``ridge``, ``lasso``); anything else
is a ``VALIDATION_ERROR``. Polynomial degree and interactions are feature settings on
the design matrix, never algorithms.

Numerical conventions
---------------------
* The design matrix given here is already standardized (mean 0, unit variance) and
  the response is centred and scaled internally, so one ``alpha`` means the same
  thing for every response and every sample size.
* ``ols`` reports an explicit unidentifiability error when the design loses rank.
  ``ridge``/``lasso`` stay defined on rank-deficient designs and record a warning
  instead — collinearity is never silently swallowed.
* Standard errors are OLS-exact; for ridge they are the regularized sandwich
  approximation, and Lasso reports none (no closed-form sampling variance).
* VIF and the condition number are always computed and reported.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from backend.core.contracts.enums import AlgorithmName
from backend.core.contracts.errors import InsufficientDataError, ValidationError

DEFAULT_HYPERPARAMETERS: dict[AlgorithmName, dict[str, float]] = {
    AlgorithmName.OLS: {},
    AlgorithmName.RIDGE: {"alpha": 1.0},
    AlgorithmName.LASSO: {"alpha": 0.1, "max_iter": 5000, "tol": 1e-8},
}
#: Algorithms the contract accepts but this build cannot execute (ADOP0003-CO-0003
#: WO-R11-0002 implements ``huber``). Kept explicit so a contract-valid request fails
#: with a clear error instead of an internal one.
UNIMPLEMENTED_ALGORITHMS: frozenset[AlgorithmName] = frozenset(
    set(AlgorithmName) - set(DEFAULT_HYPERPARAMETERS)
)
CONSTRAINT_POLICIES = {"report", "proportional"}
VIF_WARNING = 10.0
CONDITION_WARNING = 1e10
ZERO_VARIANCE = 1e-12


@dataclass(frozen=True)
class LinearSolution:
    intercept: float
    coefficients: np.ndarray
    std_errors: np.ndarray | None
    rank: int
    condition_number: float
    vif: dict[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    residual_sum_squares: float = 0.0
    degrees_of_freedom: int = 0
    response_scale: float = 1.0
    nonzero_terms: int = 0

    def as_mapping(self, columns: Sequence[str]) -> dict[str, float]:
        return {column: float(value) for column, value in zip(columns, self.coefficients)}


def resolve_algorithm(value: AlgorithmName | str) -> AlgorithmName:
    if isinstance(value, AlgorithmName):
        return value
    try:
        return AlgorithmName(value)
    except ValueError as exc:
        raise ValidationError(
            f"unsupported algorithm {value!r}; R1.0 supports ols, ridge and lasso"
        ) from exc


def resolve_hyperparameters(
    algorithm: AlgorithmName | str, raw: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Merge defaults, reject unknown settings, and record the applied policy.

    ``constraints`` is a reserved settings block (not an algorithm hyperparameter):
    ``{"sum_100_correction": "report" | "proportional"}``. It is stored on the model
    version so prediction replays the same constraint handling.
    """

    name = resolve_algorithm(algorithm)
    if name in UNIMPLEMENTED_ALGORITHMS:
        raise ValidationError(
            f"algorithm {name.value!r} is accepted by the contract but not implemented "
            "in this build (ADOP0003-CO-0003 WO-R11-0002); supported: "
            f"{sorted(item.value for item in DEFAULT_HYPERPARAMETERS)}"
        )
    given = dict(raw or {})
    unknown = set(given) - set(DEFAULT_HYPERPARAMETERS[name]) - {"constraints"}
    if unknown:
        raise ValidationError(
            f"{name.value} does not accept hyperparameters: {sorted(unknown)}"
        )
    resolved: dict[str, Any] = dict(DEFAULT_HYPERPARAMETERS[name])
    for key, value in given.items():
        if key != "constraints":
            resolved[key] = value

    if name is AlgorithmName.RIDGE:
        alpha = _number(resolved["alpha"], "ridge alpha")
        if alpha < 0:
            raise ValidationError("ridge alpha must be zero or positive")
        resolved["alpha"] = alpha
    elif name is AlgorithmName.LASSO:
        alpha = _number(resolved["alpha"], "lasso alpha")
        if alpha <= 0:
            raise ValidationError("lasso alpha must be strictly positive")
        resolved["alpha"] = alpha
        resolved["max_iter"] = int(_number(resolved["max_iter"], "lasso max_iter", minimum=1))
        resolved["tol"] = _number(resolved["tol"], "lasso tol", minimum=0.0, strict=True)

    constraints = given.get("constraints", {})
    if constraints is None:
        constraints = {}
    if not isinstance(constraints, Mapping):
        raise ValidationError("constraints hyperparameters must be an object")
    unknown_constraints = set(constraints) - {"sum_100_correction"}
    if unknown_constraints:
        raise ValidationError(
            f"unknown constraint settings: {sorted(unknown_constraints)}"
        )
    policy = str(constraints.get("sum_100_correction", "report"))
    if policy not in CONSTRAINT_POLICIES:
        raise ValidationError(
            "sum_100_correction must be one of 'report' or 'proportional'"
        )
    resolved["constraints"] = {"sum_100_correction": policy}
    return resolved


def constraint_policy(model_hyperparameters: Mapping[str, Any]) -> str:
    constraints = model_hyperparameters.get("constraints") or {}
    if isinstance(constraints, Mapping):
        policy = str(constraints.get("sum_100_correction", "report"))
        if policy in CONSTRAINT_POLICIES:
            return policy
    return "report"


def _number(
    value: Any,
    label: str,
    *,
    minimum: float | None = None,
    strict: bool = False,
) -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{label} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{label} must be a number") from exc
    if not math.isfinite(number):
        raise ValidationError(f"{label} must be finite")
    if minimum is not None:
        if strict and number <= minimum:
            raise ValidationError(f"{label} must be greater than {minimum}")
        if not strict and number < minimum:
            raise ValidationError(f"{label} must be at least {minimum}")
    return number


# ---------------------------------------------------------------------------
# Fitting
# ---------------------------------------------------------------------------


def fit_linear(
    algorithm: AlgorithmName | str,
    design: np.ndarray,
    target: np.ndarray,
    columns: Sequence[str],
    hyperparameters: Mapping[str, Any],
) -> LinearSolution:
    name = resolve_algorithm(algorithm)
    matrix = np.asarray(design, dtype=float)
    values = np.asarray(target, dtype=float)
    if matrix.ndim != 2:
        raise ValidationError("design matrix must be two-dimensional")
    n, p = matrix.shape
    if n != values.shape[0]:
        raise ValidationError("design matrix and response length differ")
    if n < 2:
        raise InsufficientDataError(
            f"at least 2 rows are required to fit a model; got {n}"
        )
    if p == 0:
        raise ValidationError("design matrix has no feature columns")

    warnings: list[str] = []
    y_mean = float(np.mean(values))
    scale = float(np.std(values))
    if scale <= ZERO_VARIANCE:
        scale = 1.0
        warnings.append("응답 값의 분산이 0이다 — 절편만으로 적합했다")
    centered = (values - y_mean) / scale

    rank = int(np.linalg.matrix_rank(matrix))
    condition = _condition_number(matrix)
    vif = _vif(matrix, columns, warnings)
    if rank < p:
        warnings.append(
            f"설계행렬의 rank가 {rank}으로 열 수 {p}보다 작다 (다중공선성)"
        )
    if condition > CONDITION_WARNING:
        warnings.append(f"설계행렬의 조건수가 매우 크다 (cond={condition:.3e})")

    if name is AlgorithmName.OLS:
        if rank < p:
            raise UnidentifiableRegressionError(
                "regression is not identifiable: the design matrix has rank "
                f"{rank} for {p} columns — remove collinear factors or use ridge/lasso",
                details=[
                    _detail(column, "collinear column (design matrix is rank deficient)")
                    for column in _collinear_candidates(matrix, columns)
                ],
            )
        beta, *_ = np.linalg.lstsq(matrix, centered, rcond=None)
        solution = _post_fit(
            beta, y_mean, scale, matrix, centered, rank, condition, vif, warnings
        )
        sigma2 = solution.residual_sum_squares / max(n - rank, 1)
        try:
            inverse = np.linalg.inv(matrix.T @ matrix)
        except np.linalg.LinAlgError:  # pragma: no cover - rank check above
            inverse = np.linalg.pinv(matrix.T @ matrix)
        std = np.sqrt(np.clip(np.diag(inverse) * sigma2, 0.0, None)) * scale
        return _replace(solution, std_errors=std.astype(float))

    if name is AlgorithmName.RIDGE:
        alpha = float(hyperparameters["alpha"])
        penalty = alpha * np.eye(p)
        information = matrix.T @ matrix
        if alpha > 0:
            beta = np.linalg.solve(information + penalty, matrix.T @ centered)
        else:
            warnings.append("ridge alpha=0은 OLS와 동일하다")
            beta, *_ = np.linalg.lstsq(matrix, centered, rcond=None)
        solution = _post_fit(
            beta, y_mean, scale, matrix, centered, rank, condition, vif, warnings
        )
        sigma2 = solution.residual_sum_squares / max(n - rank, 1)
        regularized = information + penalty
        try:
            inverse = np.linalg.inv(regularized)
        except np.linalg.LinAlgError:  # pragma: no cover - alpha > 0 keeps it invertible
            inverse = np.linalg.pinv(regularized)
        covariance = inverse @ information @ inverse
        std = np.sqrt(np.clip(np.diag(covariance) * sigma2, 0.0, None)) * scale
        warnings.append(
            f"ridge 표준오차는 정규화 근사값이다 (alpha={alpha:g})"
        )
        return _replace(
            solution, std_errors=std.astype(float), warnings=tuple(warnings)
        )

    # -- lasso ------------------------------------------------------------
    alpha = float(hyperparameters["alpha"])
    max_iter = int(hyperparameters["max_iter"])
    tol = float(hyperparameters["tol"])
    beta, iterations, converged = _coordinate_descent(
        matrix, centered, alpha, max_iter=max_iter, tol=tol
    )
    if not converged:
        warnings.append(
            f"lasso 좌표하강이 {iterations}회 안에 수렴하지 않았다 (tol={tol:g})"
        )
    solution = _post_fit(
        beta, y_mean, scale, matrix, centered, rank, condition, vif, warnings
    )
    nonzero = int(np.count_nonzero(np.abs(beta) > 1e-12))
    return _replace(solution, std_errors=None, nonzero_terms=nonzero)


class UnidentifiableRegressionError(ValidationError):
    """OLS cannot separate the factors: the design matrix loses rank."""


def _detail(field_name: str, reason: str):  # noqa: ANN202
    from backend.core.contracts.errors import detail

    return detail(field_name, reason)


def _condition_number(matrix: np.ndarray) -> float:
    if matrix.size == 0:
        return 0.0
    svd = np.linalg.svd(matrix, compute_uv=False)
    if svd.size == 0:
        return 0.0
    smallest = float(svd[-1])
    if smallest <= ZERO_VARIANCE:
        return math.inf
    return float(svd[0] / smallest)


def _vif(
    matrix: np.ndarray, columns: Sequence[str], warnings: list[str]
) -> dict[str, float]:
    p = matrix.shape[1]
    if p < 2:
        return {column: 1.0 for column in columns}
    try:
        correlation = np.corrcoef(matrix, rowvar=False)
    except FloatingPointError:  # pragma: no cover - defensive
        return {column: math.inf for column in columns}
    if not np.all(np.isfinite(correlation)) or np.linalg.matrix_rank(correlation) < p:
        values: dict[str, float] = {}
        for column in columns:
            values[column] = math.inf
            warnings.append(
                f"다중공선성: {column!r}의 분산팽창계수를 계산할 수 없다 (완전공선)"
            )
        return values
    inverse = np.linalg.pinv(correlation)
    values = {}
    for index, column in enumerate(columns):
        vif = float(inverse[index, index])
        values[column] = vif
        if vif > VIF_WARNING:
            warnings.append(f"다중공선성 의심: {column!r}의 VIF={vif:.1f}")
    return values


def _collinear_candidates(matrix: np.ndarray, columns: Sequence[str]) -> list[str]:
    """Columns that can be dropped to restore full rank (deterministic, QR-pivot)."""

    if matrix.shape[1] == 0:
        return []
    from scipy.linalg import qr

    _, triangular, pivots = qr(matrix, mode="economic", pivoting=True)
    diagonal = np.abs(np.diag(triangular)) if triangular.size else np.asarray([])
    if diagonal.size == 0:
        return []
    largest = float(diagonal.max())
    threshold = max(matrix.shape) * np.finfo(float).eps * max(largest, 1.0)
    dependent = set()
    for index in range(matrix.shape[1]):
        value = float(diagonal[index]) if index < diagonal.size else 0.0
        if value <= threshold:
            dependent.add(int(pivots[index]))
    return [column for index, column in enumerate(columns) if index in dependent]


def _post_fit(
    beta: np.ndarray,
    y_mean: float,
    scale: float,
    matrix: np.ndarray,
    centered: np.ndarray,
    rank: int,
    condition: float,
    vif: dict[str, float],
    warnings: list[str],
) -> LinearSolution:
    residual = centered - matrix @ beta
    rss = float(residual @ residual)
    return LinearSolution(
        intercept=y_mean,
        coefficients=np.asarray(beta, dtype=float) * scale,
        std_errors=None,
        rank=rank,
        condition_number=condition,
        vif=dict(vif),
        warnings=tuple(warnings),
        residual_sum_squares=rss * scale * scale,
        degrees_of_freedom=max(matrix.shape[0] - rank, 1),
        response_scale=scale,
    )


def _replace(solution: LinearSolution, **updates: Any) -> LinearSolution:
    data = {field_name: getattr(solution, field_name) for field_name in solution.__dataclass_fields__}
    data.update(updates)
    return LinearSolution(**data)


def _soft_threshold(value: float, threshold: float) -> float:
    if value > threshold:
        return value - threshold
    if value < -threshold:
        return value + threshold
    return 0.0


def _coordinate_descent(
    matrix: np.ndarray,
    centered: np.ndarray,
    alpha: float,
    *,
    max_iter: int,
    tol: float,
) -> tuple[np.ndarray, int, bool]:
    n, p = matrix.shape
    beta = np.zeros(p, dtype=float)
    residual = centered.copy()
    column_squares = np.mean(matrix * matrix, axis=0)
    column_squares = np.where(column_squares <= ZERO_VARIANCE, 1.0, column_squares)
    for iteration in range(1, max_iter + 1):
        largest_change = 0.0
        for index in range(p):
            column = matrix[:, index]
            old = beta[index]
            residual += column * old
            rho = float(column @ residual) / n
            new = _soft_threshold(rho, alpha) / column_squares[index]
            beta[index] = new
            residual -= column * new
            largest_change = max(largest_change, abs(new - old))
        if largest_change < tol:
            return beta, iteration, True
    return beta, max_iter, False


__all__ = [
    "DEFAULT_HYPERPARAMETERS",
    "CONSTRAINT_POLICIES",
    "LinearSolution",
    "UnidentifiableRegressionError",
    "resolve_algorithm",
    "resolve_hyperparameters",
    "constraint_policy",
    "fit_linear",
]
