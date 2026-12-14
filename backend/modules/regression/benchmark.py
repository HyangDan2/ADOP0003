"""WO-0002 model benchmark report (§7 deliverable).

Run offline with::

    python3 -m backend.modules.regression.benchmark

It prints a JSON report for synthetic, known-answer datasets: coefficient recovery,
holdout accuracy of OLS/Ridge/Lasso, the 1차/2차 comparison, interaction recovery,
collinearity handling, and the sum-100 constraint policy. Deterministic: same seeds,
same data, same numbers. No network, no external model.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from backend.core.contracts.dto import FitModelRequest, PreprocessingRequestInput
from backend.core.contracts.enums import ConstraintType
from backend.core.contracts.errors import AMREError

from . import (
    CategoricalFactor,
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)
from .engine import ENGINE_VERSION

PROJECT = "prj_00000000000000000001"


def _engine(dataset) -> RegressionEngine:
    directory = Path(tempfile.mkdtemp(prefix="amre-benchmark-"))
    os.environ.setdefault("AMRE_ARTIFACT_DIR", str(directory))
    return RegressionEngine(StaticDatasetSource(dataset.bundle), artifact_dir=directory)


def _linear_dataset(noise: float, seed: int = 7):
    return build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 10.0, steps=3),
            ContinuousFactor("x2", 0.0, 5.0, steps=3),
            CategoricalFactor("cat", ("A", "B", "C")),
        ],
        responses=[
            SyntheticResponse(
                "viscosity",
                lambda values: 10.0 + 2.0 * values["x1"] - 1.5 * values["x2"] + 3.0 * (values["cat"] == "B"),
                noise=noise,
            ),
            SyntheticResponse(
                "haze", lambda values: 5.0 - 0.5 * values["x1"] + 4.0 * (values["cat"] == "C"), noise=noise
            ),
        ],
        seed=seed,
    )


def coefficient_recovery() -> dict[str, Any]:
    dataset = _linear_dataset(noise=0.0)
    engine = _engine(dataset)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=list(dataset.response_ids.values())),
    )
    analysis = engine.get_coefficient_analysis(model.model_version_id)
    expected = {"viscosity": {"x1": 2.0, "x2": -1.5, "cat=B": 3.0, "cat=C": 0.0}}
    errors = {}
    for response in analysis.responses:
        name = next(
            key
            for key, value in dataset.response_ids.items()
            if value == response.response_id
        )
        if name not in expected:
            continue
        raw = {entry.term: entry.raw for entry in response.entries}
        errors[name] = max(
            abs(raw[term] - truth) for term, truth in expected[name].items()
        )
    return {
        "case": "known linear coefficients (noise-free)",
        "formulations": 27,
        "max_abs_coefficient_error": errors,
        "holdout_rmse_macro": model.evaluation_metrics.rmse_macro,
        "holdout_r2_macro": model.evaluation_metrics.r2_macro,
    }


def algorithm_comparison() -> dict[str, Any]:
    dataset = _linear_dataset(noise=0.5, seed=13)
    results: dict[str, Any] = {}
    for algorithm, hyperparameters in (
        ("ols", {}),
        ("ridge", {"alpha": 5.0}),
        ("lasso", {"alpha": 0.05}),
        ("huber", {}),
    ):
        engine = _engine(dataset)
        started = time.perf_counter()
        model = engine.fit_model(
            PROJECT,
            FitModelRequest(
                algorithm=algorithm,
                response_ids=list(dataset.response_ids.values()),
                hyperparameters=hyperparameters,
            ),
        )
        elapsed = time.perf_counter() - started
        results[algorithm] = {
            "holdout_rmse_macro": model.evaluation_metrics.rmse_macro,
            "holdout_r2_macro": model.evaluation_metrics.r2_macro,
            "cv_rmse_mean": model.evaluation_metrics.cv_rmse_mean,
            "fit_seconds": round(elapsed, 4),
            "columns": len(model.feature_stats),
        }
    return {
        "case": "noisy linear (sigma=0.5), 27 formulations, grouped holdout + 5-fold grouped CV",
        **results,
    }


def degree_comparison() -> dict[str, Any]:
    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=10)],
        responses=[SyntheticResponse("y", lambda values: 2.0 + 0.4 * values["x"] ** 2, noise=0.05)],
        n_formulations=10,
        seed=11,
    )
    engine = _engine(dataset)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=[dataset.response_ids["y"]],
            preprocessing=PreprocessingRequestInput(polynomial_degree=2),
        ),
    )
    comparison = model.degree_comparison
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    return {
        "case": "quadratic truth (2 + 0.4x^2), degree 2 requested",
        "validation_error": dict(comparison.validation_error),
        "selected_degree": comparison.selected_degree,
        "decision": comparison.decision.value,
        "split_method": comparison.split_method.value,
        "train_formulations": diagnostics["split"]["train_formulations"],
        "validation_formulations": diagnostics["split"]["validation_formulations"],
        "formulation_overlap": diagnostics["split"]["overlap"],
    }


def interaction_recovery() -> dict[str, Any]:
    dataset = build_dataset(
        factors=[
            ContinuousFactor("x1", 0.0, 4.0, steps=5),
            ContinuousFactor("x2", 0.0, 4.0, steps=5),
        ],
        responses=[SyntheticResponse("y", lambda values: 1.0 + 0.5 * values["x1"] * values["x2"])],
        n_formulations=25,
    )
    engine = _engine(dataset)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=[dataset.response_ids["y"]],
            preprocessing=PreprocessingRequestInput(include_interactions=True),
        ),
    )
    analysis = engine.get_coefficient_analysis(model.model_version_id)
    raw = {entry.term: entry.raw for entry in analysis.responses[0].entries}
    return {
        "case": "interaction truth (1 + 0.5*x1*x2)",
        "raw_interaction_coefficient": raw.get("x1*x2"),
        "expected": 0.5,
    }


def collinearity_handling() -> dict[str, Any]:
    formulations = [{"a": value, "a2": value} for value in (0.0, 2.0, 4.0, 6.0, 8.0, 10.0)]
    dataset = build_dataset(
        factors=[ContinuousFactor("a", 0, 10), ContinuousFactor("a2", 0, 10)],
        responses=[SyntheticResponse("y", lambda values: 1.0 + 3.0 * values["a"])],
        formulations=formulations,
    )
    engine = _engine(dataset)
    outcome: dict[str, Any] = {"case": "perfect collinearity (a2 == a)"}
    try:
        engine.fit_model(
            PROJECT,
            FitModelRequest(algorithm="ols", response_ids=[dataset.response_ids["y"]]),
        )
        outcome["ols"] = "fitted (unexpected)"
    except AMREError as error:
        outcome["ols"] = {"error": error.code.value, "message": error.message}
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ridge", response_ids=[dataset.response_ids["y"]], hyperparameters={"alpha": 1.0}
        ),
    )
    diagnostics = engine.get_training_diagnostics(model.model_version_id)
    outcome["ridge"] = {
        "fitted": True,
        "complete_collinearity": diagnostics["multicollinearity"]["complete_collinearity"],
        "warnings": diagnostics["warnings"],
    }
    return outcome


def constraint_policy() -> dict[str, Any]:
    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=6)],
        responses=[
            SyntheticResponse(
                "organic", lambda values: 40.0 + 2.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP, group_id="cured",
            ),
            SyntheticResponse(
                "inorganic", lambda values: 30.0 + 1.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP, group_id="cured",
            ),
        ],
        n_formulations=6,
    )
    from backend.core.contracts.dto import PredictRequest

    response_ids = list(dataset.response_ids.values())
    report: dict[str, Any] = {"case": "sum_100_group at x=5 (raw sum 85)"}
    for policy in ("report", "proportional"):
        engine = _engine(dataset)
        model = engine.fit_model(
            PROJECT,
            FitModelRequest(
                algorithm="ols",
                response_ids=response_ids,
                hyperparameters={"constraints": {"sum_100_correction": policy}},
            ),
        )
        record = engine.predict(
            model.model_version_id, PredictRequest(factor_values={dataset.factor_ids["x"]: 5.0})
        )
        report[policy] = {
            "predicted_sum": sum(record.predicted_values.values()),
            "constraint_violations": len(record.constraint_violation),
            "values": list(record.predicted_values.values()),
        }
    return report


def robust_comparison() -> dict[str, Any]:
    """huber vs OLS on clean and 5%-contaminated training data (Gate A criterion #3).

    Three fixed response draws are reported (not cherry-picked): the criterion has to
    hold on the median, and the spread shows how much the noise realization matters.
    """

    import numpy as np

    from .algorithms import fit_linear, resolve_hyperparameters

    design_rng = np.random.default_rng(3)
    rows = 160
    factors = design_rng.uniform(-1.0, 1.0, size=(rows, 4))
    columns = np.column_stack([factors, factors[:, 0] ** 2, factors[:, 1] ** 2])
    truth = factors @ np.array([2.0, -1.5, 0.75, 1.0]) + 4.0
    order = np.arange(rows)
    np.random.default_rng(7).shuffle(order)

    def fold_rmse(response: np.ndarray, algorithm: str, contamination: float) -> float:
        squared: list[float] = []
        for fold in range(5):
            validation = np.sort(order[fold::5])
            train = np.setdiff1d(order, validation)
            target = response[train].copy()
            if contamination:
                bad_rng = np.random.default_rng(99 + fold)
                count = max(1, int(round(len(train) * contamination)))
                bad = bad_rng.choice(len(train), size=count, replace=False)
                target[bad] += (
                    bad_rng.choice([-1.0, 1.0], size=count)
                    * bad_rng.uniform(0.6, 1.0, size=count)
                    * 20.0
                )
            means = columns[train].mean(axis=0)
            stds = columns[train].std(axis=0)
            stds[stds <= 1e-12] = 1.0
            design_train = np.column_stack([np.ones(len(train)), (columns[train] - means) / stds])
            design_validation = np.column_stack(
                [np.ones(len(validation)), (columns[validation] - means) / stds]
            )
            if algorithm == "ols":
                beta, *_ = np.linalg.lstsq(design_train, target, rcond=None)
            else:
                solution = fit_linear(
                    algorithm,
                    design_train[:, 1:],
                    target,
                    [f"c{index}" for index in range(design_train.shape[1] - 1)],
                    resolve_hyperparameters(algorithm, None),
                )
                beta = np.concatenate(([solution.intercept], solution.coefficients))
            squared.extend((response[validation] - design_validation @ beta) ** 2)
        return float(np.sqrt(np.mean(squared)))

    per_seed = []
    for response_seed in (17, 3, 29):
        rng = np.random.default_rng(response_seed)
        response = truth + rng.normal(0.0, 1.0, size=rows)
        clean = {name: fold_rmse(response, name, 0.0) for name in ("ols", "huber")}
        contaminated = {name: fold_rmse(response, name, 0.05) for name in ("ols", "huber")}
        per_seed.append(
            {
                "response_seed": response_seed,
                "clean_rmse": clean,
                "clean_degradation_percent": (clean["huber"] / clean["ols"] - 1.0) * 100.0,
                "contaminated_rmse": contaminated,
                "contaminated_improvement_percent": (
                    1.0 - contaminated["huber"] / contaminated["ols"]
                )
                * 100.0,
            }
        )
    clean_ratios = sorted(item["clean_degradation_percent"] for item in per_seed)
    improvements = sorted(item["contaminated_improvement_percent"] for item in per_seed)
    median = len(per_seed) // 2
    return {
        "case": (
            "4 factors + 2 squares, 160 formulations, 5-fold grouped CV, "
            "5% gross outliers (20 sigma) in training rows only"
        ),
        "per_seed": per_seed,
        "median_clean_degradation_percent": clean_ratios[median],
        "median_contaminated_improvement_percent": improvements[median],
        "gate_a": {
            "clean_degradation_le_1_percent": clean_ratios[median] <= 1.0,
            "contaminated_improvement_ge_10_percent": improvements[median] >= 10.0,
        },
    }


def uncertainty_and_constraints() -> dict[str, Any]:
    """Reported interval level, PI/CI widths and the sum-100 projection accuracy."""

    from backend.core.contracts.dto import PredictRequest

    dataset = build_dataset(
        factors=[ContinuousFactor("x", 0.0, 10.0, steps=8)],
        responses=[
            SyntheticResponse("y", lambda values: 5.0 + 2.0 * values["x"], noise=0.5),
            SyntheticResponse(
                "organic",
                lambda values: 40.0 + 6.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
            ),
            SyntheticResponse(
                "inorganic",
                lambda values: 45.0 - 4.0 * values["x"],
                constraint_type=ConstraintType.SUM_100_GROUP,
                group_id="cured",
            ),
        ],
        n_formulations=8,
    )
    engine = _engine(dataset)
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(
            algorithm="ols",
            response_ids=list(dataset.response_ids.values()),
            hyperparameters={"constraints": {"sum_100_correction": "bounded"}},
        ),
    )
    record = engine.predict(
        model.model_version_id, PredictRequest(factor_values={dataset.factor_ids["x"]: 10.0})
    )
    group_ids = [dataset.response_ids["organic"], dataset.response_ids["inorganic"]]
    widths = {}
    for response_id, point in record.predicted_values.items():
        widths[response_id] = {
            "prediction_interval_width": record.prediction_interval_upper[response_id]
            - record.prediction_interval_lower[response_id],
            "confidence_interval_width": record.confidence_interval_upper[response_id]
            - record.confidence_interval_lower[response_id],
            "contains_point": record.prediction_interval_lower[response_id]
            <= point
            <= record.prediction_interval_upper[response_id],
        }
    return {
        "case": "8 formulations, one response + a 2-member sum-100 group, bounded constraint policy",
        "interval_level": record.interval_level,
        "widths": widths,
        "group_sum": sum(record.predicted_values[response_id] for response_id in group_ids),
        "group_sum_deviation": abs(
            sum(record.predicted_values[response_id] for response_id in group_ids) - 100.0
        ),
        "constraint_applied": record.constraint_applied,
        "constraint_violations": len(record.constraint_violation),
        "holdout_interval_coverage_by_response": (
            engine.get_training_diagnostics(model.model_version_id)["holdout"].get(
                "interval_coverage"
            )
        ),
    }


def main() -> None:
    report = {
        "engine": ENGINE_VERSION,
        "algorithm_scope": ["ols", "ridge", "lasso", "huber"],
        "results": [
            coefficient_recovery(),
            algorithm_comparison(),
            degree_comparison(),
            interaction_recovery(),
            collinearity_handling(),
            constraint_policy(),
            robust_comparison(),
            uncertainty_and_constraints(),
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
