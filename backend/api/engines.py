"""Product engine wiring — the real WO-0001/0002/0003 engines behind the frozen API.

Before Gate B the FastAPI app ran the in-memory reference mock engines
(``backend/api/mock/``). This module replaces them in the product path:

* **WO-0001** ``SqliteDataEngine`` — projects, schema, design, measurements,
  import/export, snapshots on one SQLite file (WAL).
* **WO-0002** ``RegressionEngine`` — fitted, evaluated model versions persisted in a
  durable JSON registry (``JsonModelRepository``) with artifacts on disk.
* **WO-0003** ``AdaptiveLearningEngine`` — update jobs, promotion gate and rollback,
  with its state document on disk.

The three engines only know each other through the frozen protocols. Cross-module
facts the protocol cannot express are handed to WO-0001 as optional ``EngineHooks``
(model scope for PREDICTED rows, "is this factor/response in use by a model?" for
destructive deletes, and the ACTIVE model shown on project summaries). The active
model comes from WO-0003, never from ``regression.list_models(status=ACTIVE)``: WO-0002
returns ``CANDIDATE`` because the lifecycle overlay is owned by WO-0003.

Paths (closed network, everything under the working directory by default):

===================================  ===================================
``AMRE_DATA_DB``                     SQLite file (default ``var/amre.sqlite3``)
``AMRE_ADAPTIVE_STATE``              adaptive state JSON (default ``<db dir>/adaptive/state.json``)
``AMRE_MODEL_REGISTRY``              model registry JSON (default ``<db dir>/models/registry.json``)
``AMRE_ARTIFACT_DIR``                model artifacts (default ``<db dir>/artifacts``)
``AMRE_PROMOTION_POLICY``            optional ``PromotionPolicy`` JSON file
``AMRE_SEED``                        ``1`` seeds the synthetic sample project (default)
===================================  ===================================

``create_app(seed=True)`` seeds one deterministic synthetic sample project (5 factors,
108 formulations, real ACTUAL measurements, 2 exclusions, one snapshot) only when the
database has no project yet; ``seed=False`` never writes seed data.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from backend.core.contracts.entities import ModelVersion
from backend.modules.adaptive import AdaptiveLearningEngine, PromotionPolicy
from backend.modules.data import (
    Database,
    EngineHooks,
    ModelScope,
    SampleProject,
    SqliteDataEngine,
    create_sample_project,
)
from backend.modules.regression import ModelRepository, RegressionEngine

from .model_registry import JsonModelRepository

__all__ = [
    "EngineBundle",
    "ServiceStatus",
    "create_engine_bundle",
    "engine_paths",
]

DEFAULT_DB_PATH = "var/amre.sqlite3"


class ServiceStatus:
    """What ``GET /health`` reports (the mock's ``Store`` exposed the same two facts)."""

    def __init__(self) -> None:
        self.started_at = time.monotonic()
        self.seeded = False

    def uptime_seconds(self) -> float:
        return max(0.0, round(time.monotonic() - self.started_at, 3))


@dataclass
class EnginePaths:
    database: Path
    adaptive_state: Path
    model_registry: Path
    artifacts: Path
    policy: Path | None = None


@dataclass
class EngineBundle:
    """The three engines plus the health/seed bookkeeping the app uses.

    ``create_app`` only requires ``data`` / ``regression`` / ``adaptive`` and a
    ``store`` that answers ``seeded`` and ``uptime_seconds()``; the path bookkeeping
    and the closer are extra facts for the product path (mock bundles leave them out).
    """

    data: SqliteDataEngine
    regression: RegressionEngine
    adaptive: AdaptiveLearningEngine
    store: ServiceStatus
    paths: EnginePaths
    registry: ModelRepository | None = None
    sample: SampleProject | None = None
    closer: Callable[[], None] | None = None
    _closed: bool = field(default=False, init=False)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.closer is not None:
            self.closer()


def engine_paths() -> EnginePaths:
    database = Path(os.environ.get("AMRE_DATA_DB", DEFAULT_DB_PATH)).expanduser()
    base = database.parent
    return EnginePaths(
        database=database,
        adaptive_state=Path(
            os.environ.get("AMRE_ADAPTIVE_STATE", str(base / "adaptive" / "state.json"))
        ).expanduser(),
        model_registry=Path(
            os.environ.get("AMRE_MODEL_REGISTRY", str(base / "models" / "registry.json"))
        ).expanduser(),
        artifacts=Path(os.environ.get("AMRE_ARTIFACT_DIR", str(base / "artifacts"))).expanduser(),
        policy=(
            Path(os.environ["AMRE_PROMOTION_POLICY"]).expanduser()
            if os.environ.get("AMRE_PROMOTION_POLICY")
            else None
        ),
    )


def create_engine_bundle(seed: bool = True) -> EngineBundle:
    """Build the real engine trio for the FastAPI app."""

    paths = engine_paths()
    database = Database(paths.database)
    data = SqliteDataEngine(database)
    registry = JsonModelRepository(paths.model_registry)
    regression = RegressionEngine(
        data,
        snapshot_reader=data.get_snapshot_payload,
        repository=registry,
        artifact_dir=paths.artifacts,
    )
    if regression.repository is not registry:  # pragma: no cover - wiring guard
        raise RuntimeError("the regression engine did not accept the durable model registry")
    policy = (
        PromotionPolicy.from_file(paths.policy).validate() if paths.policy else PromotionPolicy()
    )
    adaptive = AdaptiveLearningEngine(
        data,
        regression,
        state_path=paths.adaptive_state,
        policy=policy,
    )
    status = ServiceStatus()
    bundle = EngineBundle(
        data=data,
        regression=regression,
        adaptive=adaptive,
        store=status,
        paths=paths,
        registry=registry,
        closer=data.close,
    )

    # Seed *before* installing the hooks: the synthetic sample deliberately records
    # PREDICTED rows against an unregistered model id to prove provenance isolation
    # (WO-0001 `sample.py`), while the hooks below enforce model scope for the API.
    already_populated = data.list_projects(limit=1).total > 0
    if seed and not already_populated:
        bundle.sample = create_sample_project(data, name="AMRE synthetic demo")
    status.seeded = already_populated or bundle.sample is not None

    # Cross-module facts the frozen protocols do not carry (WO-0001 EngineHooks).
    data.hooks = EngineHooks(
        model_scope=lambda model_version_id: _model_scope(regression, model_version_id),
        factor_referenced=lambda factor_id: _referenced(registry, "factor", factor_id),
        response_referenced=lambda response_id: _referenced(registry, "response", response_id),
        active_model=lambda project_id: _active_model_id(adaptive, registry, project_id),
    )
    return bundle


# ---------------------------------------------------------------------------
# hook helpers
# ---------------------------------------------------------------------------
def _model_scope(regression: RegressionEngine, model_version_id: str) -> ModelScope | None:
    try:
        model = regression.get_model(model_version_id)
    except Exception:  # unknown / malformed id — treated as "not a model of mine"
        return None
    return ModelScope(
        project_id=model.project_id,
        response_ids=frozenset(entry.response_id for entry in model.response_schema),
    )


def _referenced(registry: ModelRepository | None, kind: str, entity_id: str) -> bool:
    if registry is None:
        return False
    models: list[ModelVersion]
    collector: Callable[[], list[ModelVersion]] | None = getattr(registry, "models", None)
    models = collector() if collector is not None else []
    for model in models:
        if kind == "factor":
            if any(entry.factor_id == entity_id for entry in model.feature_schema):
                return True
        elif any(entry.response_id == entity_id for entry in model.response_schema):
            return True
    return False


def _active_model_id(
    adaptive: AdaptiveLearningEngine,
    registry: ModelRepository | None,
    project_id: str,
) -> str | None:
    """The ACTIVE model id shown on project summaries (WO-0003 owns the lifecycle).

    ``AdaptiveLearningEngine.get_active_model()`` cannot be used here: the data engine
    calls this hook from inside its own read transaction (``list_projects``), and the
    engine method re-enters ``data.get_project`` on the same connection. The adaptive
    state already holds the authoritative pointer (written atomically on promotion and
    rollback), so the pointer is read directly and only accepted when the referenced
    model version still exists in the registry.
    """
    pointer = adaptive.state.active.get(project_id)
    if not pointer:
        return None
    if registry is not None and registry.get(pointer) is None:
        return None
    return pointer
