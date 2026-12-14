"""Synthetic R1.1 workload benchmark through the real API/DB path (WO-R11-0003).

This lives at the API layer on purpose: it drives ``create_app()`` end to end, and the
WO-0001 data module must stay free of API/FastAPI imports (a conformance test enforces
that). The measured code path is still the real one — HTTP handlers, routers, engines,
SQLite — because the app is built exactly as the product builds it.

Gate A §6.4/§6.19 fixed the targets this script measures, and CO-0003 §2 requires the
numbers to come from the *actual API/DB path*, not from an in-process engine call:

=========================================  ==========================================
100k measurements / 7 responses, fit p95   ≤ 30 s
single prediction p95                      ≤ 100 ms
batch of 1,000 predictions                 ≤ 5 s
10k combinations + 100k measurement import ≤ 10 min (5,000-row batches)
peak RSS over the workload                 ≤ 1,024 MB
=========================================  ==========================================

The workload is synthetic (in memory, deterministic): a 4-factor grid of
``11×10×10×13 = 14,300`` combinations with 7 continuous responses, i.e. 100,100
measurements — the same shape as the Gate A baseline in
``docs/collaboration/pickle/PICKLE-R11-GATE-A-CONTRACT-DIFF.md`` §7.

Run it from the repository root::

    python3 -m backend.api.benchmark                       # default workload
    python3 -m backend.api.benchmark --json-out var/r11_workload.json
    python3 -m backend.api.benchmark --no-cv5 --fits 1     # quick check

Every run uses a throw-away workspace (``--workdir``), so no product data is touched.
``AMRE_SEED`` is forced to ``0``: the benchmark must not pay for the demo project.
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import os
import platform
import resource
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

__all__ = ["DEFAULT_GRID", "DEFAULT_RESPONSES", "BATCH_ROWS", "run_workload", "main"]

DEFAULT_GRID: tuple[int, ...] = (11, 10, 10, 13)  # 14,300 combinations
DEFAULT_RESPONSES = 7  # 100,100 measurements
BATCH_ROWS = 5_000
API = "/api/v1"

TARGET_FIT_P95_SECONDS = 30.0
TARGET_SINGLE_PREDICT_MS = 100.0
TARGET_BATCH_1000_SECONDS = 5.0
TARGET_IMPORT_SECONDS = 600.0
TARGET_PEAK_RSS_MB = 1024.0

_ENV_KEYS = (
    "AMRE_DATA_DB",
    "AMRE_ADAPTIVE_STATE",
    "AMRE_MODEL_REGISTRY",
    "AMRE_ARTIFACT_DIR",
    "AMRE_SEED",
    "AMRE_PROMOTION_POLICY",
)


# ---------------------------------------------------------------------------
# environment facts
# ---------------------------------------------------------------------------
def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def hardware_info() -> dict[str, Any]:
    cpu = ""
    for line in _read("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break
    memory_kb = 0
    for line in _read("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            memory_kb = int(line.split()[1])
            break
    return {
        "cpu": cpu or platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "memory_total_mb": round(memory_kb / 1024.0, 1) if memory_kb else None,
        "machine": platform.machine(),
        "platform": platform.platform(),
    }


def environment_info() -> dict[str, Any]:
    import numpy
    import pandas
    import pydantic
    import scipy
    import sklearn

    import fastapi

    return {
        "python": sys.version.split()[0],
        "fastapi": fastapi.__version__,
        "pydantic": pydantic.VERSION,
        "numpy": numpy.__version__,
        "pandas": pandas.__version__,
        "scipy": scipy.__version__,
        "scikit_learn": sklearn.__version__,
    }


def peak_rss_mb() -> float:
    """Peak resident set size of this process (KB on Linux)."""

    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(-(-len(ordered) * fraction // 1)) - 1))
    return ordered[index]


# ---------------------------------------------------------------------------
# synthetic workload
# ---------------------------------------------------------------------------
@dataclass
class Workload:
    grid: tuple[int, ...] = DEFAULT_GRID
    responses: int = DEFAULT_RESPONSES
    seed: float = 0.0
    factor_ids: list[str] = field(default_factory=list)
    response_ids: list[str] = field(default_factory=list)

    @property
    def combinations(self) -> int:
        total = 1
        for levels in self.grid:
            total *= levels
        return total

    @property
    def measurements(self) -> int:
        return self.combinations * self.responses

    @property
    def factor_count(self) -> int:
        return len(self.grid)

    @property
    def header(self) -> list[str]:
        columns = ["combination_id", "exclusion_status", "exclusion_reason"]
        columns.extend(f"f{index}" for index in range(self.factor_count))
        for index in range(self.responses):
            columns.extend(
                [
                    f"y{index}",
                    f"y{index}__type",
                    f"y{index}__model",
                    f"y{index}__note",
                ]
            )
        return columns

    def factor_values(self, flat: int) -> list[float]:
        digits: list[int] = []
        rest = flat
        for levels in reversed(self.grid):
            digits.append(rest % levels)
            rest //= levels
        digits.reverse()
        return [float(index * 100 + digit) for index, digit in enumerate(digits)]

    def response_value(self, values: Sequence[float], index: int) -> float:
        base = 100.0 + self.seed
        weights = (3.0, 5.0, 7.0, 11.0, 13.0, 17.0)
        total = base
        for weight, value in zip(weights, values):
            total += weight * value
        return round(total + index * 2.5, 6)

    def rows(self, start: int, stop: int) -> Iterator[dict[str, Any]]:
        for flat in range(start, stop):
            values = self.factor_values(flat)
            row: dict[str, Any] = {
                "combination_id": "",
                "exclusion_status": "included",
                "exclusion_reason": "",
            }
            for index, value in enumerate(values):
                row[f"f{index}"] = value
            for index in range(self.responses):
                row[f"y{index}"] = self.response_value(values, index)
            yield row

    def csv_batch(self, start: int, stop: int) -> str:
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=self.header)
        writer.writeheader()
        for row in self.rows(start, stop):
            writer.writerow(row)
        return buffer.getvalue()


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------
def _apply_workspace(workdir: Path) -> dict[str, str | None]:
    saved = {key: os.environ.get(key) for key in _ENV_KEYS}
    os.environ["AMRE_DATA_DB"] = str(workdir / "amre.sqlite3")
    os.environ["AMRE_ADAPTIVE_STATE"] = str(workdir / "adaptive" / "state.json")
    os.environ["AMRE_MODEL_REGISTRY"] = str(workdir / "models" / "registry.json")
    os.environ["AMRE_ARTIFACT_DIR"] = str(workdir / "artifacts")
    os.environ["AMRE_SEED"] = "0"
    os.environ.pop("AMRE_PROMOTION_POLICY", None)
    return saved


def _restore_env(saved: dict[str, str | None]) -> None:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:  # pragma: no cover - best effort
                continue
    return total


def run_workload(
    *,
    grid: tuple[int, ...] = DEFAULT_GRID,
    responses: int = DEFAULT_RESPONSES,
    workdir: str | Path | None = None,
    fit_samples: int = 2,
    cv5: bool = True,
    predict_samples: int = 3,
    batch_size: int = 1000,
    keep: bool = False,
) -> dict[str, Any]:
    """Run the workload through ``create_app()`` and return the measured report."""

    from fastapi.testclient import TestClient

    from backend.api.main import create_app

    workload = Workload(grid=tuple(grid), responses=responses)
    if workdir is None:
        base = Path(tempfile.mkdtemp(prefix="r11-workload-"))
    else:
        base = Path(workdir)
        base.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    saved = _apply_workspace(base)
    report: dict[str, Any] = {
        "workload": {
            "synthetic": True,
            "grid": list(workload.grid),
            "factors": workload.factor_count,
            "responses": workload.responses,
            "combinations": workload.combinations,
            "measurements": workload.measurements,
            "batch_rows": BATCH_ROWS,
        },
        "hardware": hardware_info(),
        "environment": environment_info(),
        "workspace": str(base),
    }
    app = None
    try:
        app = create_app(seed=False)
        client = TestClient(app, raise_server_exceptions=False)
        report["runtime"] = app.state.engines.runtime_status()

        # -- schema ---------------------------------------------------
        schema_started = time.perf_counter()
        project = client.post(f"{API}/projects", json={"name": "R1.1 workload benchmark"})
        _expect(project, 201, "project create")
        project_id = project.json()["project_id"]
        workload.factor_ids = []
        for index, levels in enumerate(workload.grid):
            values = [float(index * 100 + level) for level in range(levels)]
            created = client.post(
                f"{API}/projects/{project_id}/factors",
                json={
                    "name": f"f{index}",
                    "display_name": f"F{index}",
                    "factor_type": "continuous",
                    "range": {"min": values[0], "max": values[-1], "step": 1.0},
                    "discrete_values": values,
                },
            )
            _expect(created, 201, f"factor {index}")
            workload.factor_ids.append(created.json()["factor_id"])
        for index in range(workload.responses):
            created = client.post(
                f"{API}/projects/{project_id}/responses",
                json={
                    "name": f"y{index}",
                    "display_name": f"Y{index}",
                    "constraint_type": "continuous",
                },
            )
            _expect(created, 201, f"response {index}")
            workload.response_ids.append(created.json()["response_id"])
        schema_seconds = time.perf_counter() - schema_started

        # -- import: 5,000-row batches, each row carries every response ----
        batches: list[dict[str, Any]] = []
        import_started = time.perf_counter()
        imported_measurements = 0
        for start in range(0, workload.combinations, BATCH_ROWS):
            stop = min(start + BATCH_ROWS, workload.combinations)
            payload = {
                "format": "csv",
                "data_base64": base64.b64encode(
                    workload.csv_batch(start, stop).encode("utf-8")
                ).decode("ascii"),
                "create_snapshot": False,
            }
            batch_started = time.perf_counter()
            imported = client.post(
                f"{API}/projects/{project_id}/dataset/import", json=payload
            )
            seconds = time.perf_counter() - batch_started
            _expect(imported, 200, f"import batch {start}")
            body = imported.json()
            imported_measurements = max(imported_measurements, body["imported_combinations"])
            batches.append(
                {
                    "rows": stop - start,
                    "seconds": round(seconds, 3),
                    "combinations_seen": body["imported_combinations"],
                    "measurements_seen": body["imported_measurements"],
                    "is_valid": body["validation"]["is_valid"],
                }
            )
        import_seconds = time.perf_counter() - import_started
        detail = client.get(f"{API}/projects/{project_id}/detail").json()
        counts = detail["counts"]
        _expect_count(counts, workload)

        # -- fits -------------------------------------------------------
        fit_seconds: list[float] = []
        fit_cpu_seconds: list[float] = []
        model_id: str | None = None
        for _ in range(max(1, fit_samples)):
            body = {
                "algorithm": "ols",
                "response_ids": workload.response_ids,
                "preprocessing": {"polynomial_degree": 1},
                "cv_folds": None,
            }
            cpu_started = time.process_time()
            fit_started = time.perf_counter()
            fitted = client.post(f"{API}/projects/{project_id}/models/fit", json=body)
            fit_seconds.append(time.perf_counter() - fit_started)
            fit_cpu_seconds.append(time.process_time() - cpu_started)
            _expect(fitted, 201, "fit")
            model_id = fitted.json()["model_version_id"]

        cv5_seconds: list[float] = []
        if cv5 and model_id is not None:
            body = {
                "algorithm": "ols",
                "response_ids": workload.response_ids,
                "preprocessing": {"polynomial_degree": 1},
                "cv_folds": 5,
            }
            cv5_started = time.perf_counter()
            fitted = client.post(f"{API}/projects/{project_id}/models/fit", json=body)
            cv5_seconds.append(time.perf_counter() - cv5_started)
            _expect(fitted, 201, "fit with 5-fold CV")

        # -- predictions ------------------------------------------------
        combination_ids: list[str] = []
        page_size = 500  # CombinationQuery limit is capped by the frozen contract
        while len(combination_ids) < batch_size:
            page = client.get(
                f"{API}/projects/{project_id}/combinations"
                f"?limit={page_size}&offset={len(combination_ids)}"
            )
            _expect(page, 200, "combination page")
            items = page.json()["items"]
            if not items:
                break
            combination_ids.extend(item["combination_id"] for item in items)
        single: list[float] = []
        if model_id is not None:
            for combination_id in combination_ids[:predict_samples]:
                predict_started = time.perf_counter()
                predicted = client.post(
                    f"{API}/models/{model_id}/predict", json={"combination_id": combination_id}
                )
                single.append((time.perf_counter() - predict_started) * 1000.0)
                _expect(predicted, 201, "predict")
            batch_started = time.perf_counter()
            batched = client.post(
                f"{API}/models/{model_id}/predict/batch",
                json={"items": [{"combination_id": cid} for cid in combination_ids]},
            )
            batch_seconds = time.perf_counter() - batch_started
            _expect(batched, 201, "batch predict")
        else:  # pragma: no cover - fit always yields a model
            batch_seconds = 0.0

        db_path = Path(os.environ["AMRE_DATA_DB"])
        report["timings"] = {
            "schema_seconds": round(schema_seconds, 3),
            "import_seconds": round(import_seconds, 3),
            "import_batches": batches,
            "fit_seconds": [round(value, 3) for value in fit_seconds],
            "fit_cpu_seconds": [round(value, 3) for value in fit_cpu_seconds],
            "fit_p95_seconds": round(percentile(fit_seconds, 0.95), 3),
            "fit_mean_seconds": round(statistics.fmean(fit_seconds), 3),
            "fit_cv5_seconds": [round(value, 3) for value in cv5_seconds],
            "single_predict_ms": {
                "samples": len(single),
                "p50": round(percentile(single, 0.5), 2),
                "p95": round(percentile(single, 0.95), 2),
                "max": round(max(single), 2) if single else 0.0,
            },
            "batch_size": batch_size,
            "batch_seconds": round(batch_seconds, 3),
            "total_seconds": round(time.perf_counter() - started, 3),
        }
        report["counts"] = counts
        wal_path = db_path.with_name(db_path.name + "-wal")
        report["storage"] = {
            "database_bytes": db_path.stat().st_size if db_path.exists() else 0,
            "wal_bytes": wal_path.stat().st_size if wal_path.exists() else 0,
            "artifact_dir_bytes": _dir_bytes(Path(os.environ["AMRE_ARTIFACT_DIR"])),
            "model_registry_bytes": (
                Path(os.environ["AMRE_MODEL_REGISTRY"]).stat().st_size
                if Path(os.environ["AMRE_MODEL_REGISTRY"]).exists()
                else 0
            ),
        }
        report["memory"] = {"peak_rss_mb": peak_rss_mb(), "source": "ru_maxrss (process peak)"}
        report["assessments"] = _assess(report)
        return report
    finally:
        if app is not None:
            try:
                app.state.engines.close()
            except Exception:  # pragma: no cover - best effort
                pass
        _restore_env(saved)
        if workdir is None and not keep:
            _remove_tree(base)


def _assess(report: dict[str, Any]) -> dict[str, Any]:
    timings = report.get("timings", {})
    memory = report.get("memory", {})
    checks = {
        "fit_p95_le_30s": timings.get("fit_p95_seconds", float("inf")) <= TARGET_FIT_P95_SECONDS,
        "single_predict_p95_le_100ms": (
            timings.get("single_predict_ms", {}).get("p95", float("inf"))
            <= TARGET_SINGLE_PREDICT_MS
        ),
        "batch_1000_le_5s": timings.get("batch_seconds", float("inf")) <= TARGET_BATCH_1000_SECONDS,
        "import_100k_le_10min": timings.get("import_seconds", float("inf")) <= TARGET_IMPORT_SECONDS,
        "peak_rss_le_1024mb": memory.get("peak_rss_mb", float("inf")) <= TARGET_PEAK_RSS_MB,
    }
    return {
        "targets": {
            "fit_p95_seconds": TARGET_FIT_P95_SECONDS,
            "single_predict_p95_ms": TARGET_SINGLE_PREDICT_MS,
            "batch_1000_seconds": TARGET_BATCH_1000_SECONDS,
            "import_seconds": TARGET_IMPORT_SECONDS,
            "peak_rss_mb": TARGET_PEAK_RSS_MB,
        },
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def _expect(response, status: int, what: str) -> None:  # type: ignore[no-untyped-def]
    if response.status_code != status:
        raise RuntimeError(f"{what} failed: {response.status_code} {response.text[:400]}")


def _expect_count(counts: dict[str, Any], workload: Workload) -> None:
    if counts["combination_count"] != workload.combinations:
        raise RuntimeError(
            f"expected {workload.combinations} combinations, got {counts['combination_count']}"
        )
    if counts["measurement_actual"] != workload.measurements:
        raise RuntimeError(
            f"expected {workload.measurements} ACTUAL measurements, "
            f"got {counts['measurement_actual']}"
        )


def _remove_tree(path: Path) -> None:
    import shutil

    try:
        shutil.rmtree(path)
    except OSError:  # pragma: no cover - best effort
        pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="R1.1 synthetic workload benchmark through the real API/DB path"
    )
    parser.add_argument(
        "--grid",
        default=",".join(str(value) for value in DEFAULT_GRID),
        help="comma-separated factor level counts (default 11,10,10,13 = 14,300)",
    )
    parser.add_argument("--responses", type=int, default=DEFAULT_RESPONSES)
    parser.add_argument("--fits", type=int, default=2, help="no-CV fit samples (p95 source)")
    parser.add_argument("--no-cv5", action="store_true", help="skip the default 5-fold CV fit")
    parser.add_argument("--predict-samples", type=int, default=3)
    parser.add_argument("--workdir", default=None, help="workspace directory (kept)")
    parser.add_argument("--json-out", default=None, help="write the JSON report here")
    parser.add_argument("--quiet", action="store_true", help="do not print the JSON report")
    args = parser.parse_args(list(argv) if argv is not None else None)

    grid = tuple(int(part) for part in str(args.grid).split(",") if part.strip())
    report = run_workload(
        grid=grid,
        responses=args.responses,
        workdir=args.workdir,
        fit_samples=args.fits,
        cv5=not args.no_cv5,
        predict_samples=args.predict_samples,
        keep=args.workdir is not None,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    if not args.quiet:
        print(payload)
    checks = report["assessments"]["checks"]
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
