"""Lifecycle overlay at the API layer (WO-0002 registry + WO-0003 authority).

WO-0002 owns model artifacts and returns every trained model with
``status=CANDIDATE``; WO-0003 owns the operational lifecycle, so ``promote`` /
``reject`` / ``rollback`` only change the adaptive state record (the frozen contract
gives WO-0002 no status setter). Without an overlay, ``GET /models/{id}`` and
``GET /projects/{id}/models`` would tell the Workbench that a promoted model is still
a candidate — the exact defect the WO-0003 technical note warns about (§6).

The routers therefore read through this module:

* single model — WO-0002 record + WO-0003 status/promotion decision;
* list — the same overlay, and ``?status=`` filters on the *overlaid* status (the
  contract's ``status`` query is what the Workbench uses to find the active model).

Nothing here changes the frozen contract: the wire shape is still ``ModelVersion``,
and both engines keep their own storage.
"""

from __future__ import annotations

from backend.core.contracts.dto import Page
from backend.core.contracts.entities import ModelVersion
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.modules.adaptive import AdaptiveLearningEngine
from backend.modules.regression import RegressionEngine

__all__ = ["overlay_model", "list_models", "get_model", "active_model_version_id"]

_PAGE_LIMIT = 500


def overlay_model(adaptive: AdaptiveLearningEngine, model: ModelVersion) -> ModelVersion:
    """Return the model version with the WO-0003 status / promotion decision applied.

    The reference mock engine already stores the lifecycle status on the model version
    itself (``MockAdaptiveEngine`` mutates the fixture record), so it has no overlay
    manager and the model is returned unchanged.
    """

    manager = getattr(adaptive, "lifecycle", None)
    if manager is None:
        return model
    return manager.view(model)


def get_model(
    regression: RegressionEngine, adaptive: AdaptiveLearningEngine, model_version_id: str
) -> ModelVersion:
    return overlay_model(adaptive, regression.get_model(model_version_id))


def active_model_version_id(
    adaptive: AdaptiveLearningEngine, project_id: str
) -> str | None:
    """The ACTIVE model of a project, as recorded by WO-0003.

    The pointer is read from the adaptive state instead of
    ``adaptive.get_active_model()`` so this stays a pure read: the project detail
    route may already hold a WO-0001 read transaction, and the engine method
    re-enters ``data.get_project`` (and, for an injected data engine, would look the
    project up in the wrong engine). Promotion and rollback write this pointer
    atomically, so it is the authoritative answer.
    """

    state = getattr(adaptive, "state", None)
    if state is not None and hasattr(state, "active"):
        return state.active.get(project_id)
    model = adaptive.get_active_model(project_id)  # reference mock path
    return None if model is None else model.model_version_id


def list_models(
    regression: RegressionEngine,
    adaptive: AdaptiveLearningEngine,
    project_id: str,
    *,
    status: ModelLifecycleStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Page[ModelVersion]:
    if status is None:
        page = regression.list_models(project_id, limit=limit, offset=offset)
        return page.model_copy(
            update={"items": [overlay_model(adaptive, item) for item in page.items]}
        )

    every: list[ModelVersion] = []
    position = 0
    while True:
        page = regression.list_models(project_id, limit=_PAGE_LIMIT, offset=position)
        every.extend(page.items)
        position += len(page.items)
        if not page.items or position >= page.total:
            break
    matching = [model for model in every if overlay_model(adaptive, model).status is status]
    return Page(
        items=matching[offset : offset + limit],
        total=len(matching),
        limit=limit,
        offset=offset,
    )
