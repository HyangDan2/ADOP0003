#!/usr/bin/env python3
"""R1.1 workload probe — the reference measurement Gate A fixes targets against.

``ADOP0003-CO-0003`` asks WO-R11-0003 to benchmark synthetic 10k combinations /
100k measurements through the real API/UI path with recorded hardware, and requires
quantitative targets *before* tuning. This probe produces the in-process reference
that those targets are expressed against: it builds a deterministic synthetic design,
fits the current (R1.0/R1.1) regression engine and prints the timings, the design
shape and the peak RSS, together with the software versions and the CPU.

It is measurement only: it writes nothing into the repository, touches no product
state (artifacts go to a temporary directory) and does not contact the network.

Usage::

    python3 scripts/r11_workload_probe.py                       # 10k formulations / 70k measurements
    python3 scripts/r11_workload_probe.py --formulations 14300  # 100k measurements (target workload)
    python3 scripts/r11_workload_probe.py --cv-folds 5 --json out.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import resource
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.contracts.dto import FitModelRequest  # noqa: E402
from backend.modules.regression import (  # noqa: E402
    CategoricalFactor,
    ContinuousFactor,
    RegressionEngine,
    StaticDatasetSource,
    SyntheticResponse,
    build_dataset,
)

PROJECT = "prj_00000000000000000001"
CATEGORY_LEVELS = ("L0", "L1", "L2", "L3")


def _formulations(count: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    return [
        {
            "x0": round(rng.uniform(0.0, 10.0), 3),
            "x1": round(rng.uniform(0.0, 10.0), 3),
            "x2": round(rng.uniform(0.0, 10.0), 3),
            "x3": round(rng.uniform(0.0, 10.0), 3),
            "cat": rng.choice(CATEGORY_LEVELS),
        }
        for _ in range(count)
    ]


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:  # not Linux
        pass
    return platform.processor() or platform.machine()


def probe(*, formulations: int, responses: int, cv_folds: int | None, seed: int) -> dict[str, Any]:
    factors: list[Any] = [ContinuousFactor(f"x{index}", 0.0, 10.0) for index in range(4)]
    factors.append(CategoricalFactor("cat", CATEGORY_LEVELS))
    synthetic = [
        SyntheticResponse(
            f"y{index}",
            (lambda offset: lambda values: 10.0 + 2.0 * values["x0"] - 1.5 * values["x1"]
             + 0.5 * values["x2"] + 1.0 * (values["cat"] == "L1") + offset)(index),
            noise=0.5,
        )
        for index in range(responses)
    ]

    start = time.perf_counter()
    dataset = build_dataset(
        factors=factors,
        responses=synthetic,
        formulations=_formulations(formulations, seed),
        seed=seed,
    )
    build_seconds = time.perf_counter() - start

    workdir = Path(tempfile.mkdtemp(prefix="amre-r11-probe-"))
    engine = RegressionEngine(StaticDatasetSource(dataset.bundle), artifact_dir=workdir)
    response_ids = list(dataset.response_ids.values())

    start = time.perf_counter()
    model = engine.fit_model(
        PROJECT,
        FitModelRequest(algorithm="ols", response_ids=response_ids, cv_folds=cv_folds),
    )
    fit_seconds = time.perf_counter() - start

    columns = sum(len(entry.columns) for entry in model.feature_schema)
    return {
        "workload": {
            "formulations": len(dataset.bundle.combinations),
            "measurements": len(dataset.bundle.combinations) * responses,
            "responses": responses,
            "design_columns": columns,
            "cv_folds": cv_folds,
        },
        "timing": {
            "dataset_build_seconds": round(build_seconds, 3),
            "fit_seconds": round(fit_seconds, 3),
        },
        "memory": {"peak_rss_mb": _peak_rss_mb()},
        "environment": {
            "python": platform.python_version(),
            "cpu": _cpu_model(),
            "cpu_count": os.cpu_count(),
            "platform": platform.platform(),
        },
        "note": (
            "in-process RegressionEngine.fit_model — the API/UI path and the target "
            "hardware are measured by WO-R11-0003, not by this probe"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formulations", type=int, default=10_000)
    parser.add_argument("--responses", type=int, default=7)
    parser.add_argument("--cv-folds", type=int, default=None)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--json", type=Path, default=None, help="write the report to this path")
    parser.add_argument(
        "--target-workload",
        action="store_true",
        help="use the CO-0003 target workload: 100k measurements (14,300 formulations x 7)",
    )
    args = parser.parse_args()

    formulations = 14_300 if args.target_workload else args.formulations
    report = probe(
        formulations=formulations,
        responses=args.responses,
        cv_folds=args.cv_folds,
        seed=args.seed,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json is not None:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
