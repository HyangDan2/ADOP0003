"""Durable model registry for the product path (integration layer).

``RegressionEngine`` owns trained model versions and accepts a ``ModelRepository``
(``save`` / ``get`` / ``list_for_project``). The reference mock keeps them in memory;
the product path needs them to survive a process restart so that

* the Workbench still lists trained models after ``uvicorn`` restarts, and
* the WO-0003 adaptive state (its own file) keeps pointing at a real model version
  (``AdaptiveLearningEngine.get_active_model`` reads it through this registry).

The registry is a single JSON document written with the same atomic replace pattern
the adaptive state uses (temp file → fsync → ``os.replace``). A corrupt document is
quarantined as ``registry.corrupt-<timestamp>.json`` instead of being deleted, so no
trained model is silently lost. Numeric/content-bearing values are stored by
``ModelVersion`` itself (Pydantic JSON), so this class adds no schema of its own.

This file lives in ``backend/api`` on purpose: the frozen ``backend/core/contracts``
and the WO-0002 module stay untouched, and the engine only sees the protocol.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from backend.core.contracts.entities import ModelVersion

__all__ = ["JsonModelRepository"]


class JsonModelRepository:
    """Thread-safe, file-backed ``ModelRepository`` (one JSON document per product)."""

    DOCUMENT_VERSION = 1

    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self.path = None if path is None else Path(path)
        self._models: dict[str, ModelVersion] = {}
        if self.path is not None:
            self._models = self._load()

    # ------------------------------------------------------------------
    # ModelRepository protocol
    # ------------------------------------------------------------------
    def save(self, model: ModelVersion) -> None:
        with self._lock:
            self._models[model.model_version_id] = model
            self._persist()

    def get(self, model_version_id: str) -> ModelVersion | None:
        with self._lock:
            return self._models.get(model_version_id)

    def list_for_project(self, project_id: str) -> list[ModelVersion]:
        with self._lock:
            return [
                model for model in self._models.values() if model.project_id == project_id
            ]

    # ------------------------------------------------------------------
    # integration helpers (not part of the protocol)
    # ------------------------------------------------------------------
    def models(self) -> list[ModelVersion]:
        with self._lock:
            return list(self._models.values())

    def count(self) -> int:
        with self._lock:
            return len(self._models)

    def __bool__(self) -> bool:  # a repository is always truthy, even when empty
        return True

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------
    def _load(self) -> dict[str, ModelVersion]:
        assert self.path is not None
        if not self.path.is_file():
            return {}
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            items = document.get("models", [])
            return {
                model.model_version_id: model
                for model in (ModelVersion.model_validate(item) for item in items)
            }
        except (OSError, ValueError, TypeError):
            self._quarantine()
            return {}

    def _quarantine(self) -> None:
        assert self.path is not None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}")
        try:
            os.replace(self.path, target)
        except OSError:
            pass

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "version": self.DOCUMENT_VERSION,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "models": [
                json.loads(model.model_dump_json())
                for model in self._sorted(list(self._models.values()))
            ],
        }
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        payload = json.dumps(document, ensure_ascii=False)
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)

    @staticmethod
    def _sorted(models: Iterable[ModelVersion]) -> list[ModelVersion]:
        return sorted(models, key=lambda model: (model.created_at, model.model_version_id))
