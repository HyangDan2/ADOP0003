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
``ModelVersion`` itself (Pydantic JSON), so this class adds no schema of its own for
model records.

R1.1 (WO-R11-0003)
------------------
* Document version 2 records ``contract_revision: "R1.1"`` and the registry format.
* An R1.0 document (version 1, or no ``version`` key at all) is migrated **in place on
  open**: the original bytes are kept as ``registry.r1.0-<stamp>.json``, the model
  records are re-serialised with the R1.1 optional keys (``null`` where a model never
  had them), and the migration is reported through :attr:`migration` so the runtime
  report can state what it did. The migration is idempotent — a second open finds a
  version-2 document and touches nothing.
* ``status`` written here is a *mirror* of the WO-0003 lifecycle (see
  ``backend/api/lifecycle_sync.py``); this class never decides a lifecycle move.

This file lives in ``backend/api`` on purpose: the frozen ``backend/core/contracts``
and the WO-0002 module stay untouched, and the engine only sees the protocol.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backend.core.contracts.entities import ModelVersion

__all__ = ["JsonModelRepository"]

REGISTRY_FORMAT = "amre-model-registry"


class JsonModelRepository:
    """Thread-safe, file-backed ``ModelRepository`` (one JSON document per product)."""

    DOCUMENT_VERSION = 2
    R1_0_DOCUMENT_VERSION = 1
    CONTRACT_REVISION = "R1.1"

    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self.path = None if path is None else Path(path)
        self._models: dict[str, ModelVersion] = {}
        #: What the last load did with an older document (``None`` when nothing to do).
        self.migration: dict[str, Any] | None = None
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

    def document_info(self) -> dict[str, Any]:
        """Facts the runtime report / health can state about the stored document."""

        with self._lock:
            return {
                "path": None if self.path is None else str(self.path),
                "document_version": self.DOCUMENT_VERSION,
                "contract_revision": self.CONTRACT_REVISION,
                "models": len(self._models),
                "persistent": self.path is not None,
                "migration": dict(self.migration) if self.migration else None,
            }

    def __bool__(self) -> bool:  # a repository is always truthy, even when empty
        return True

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------
    def _load(self) -> dict[str, ModelVersion]:
        assert self.path is not None
        if not self.path.is_file():
            self.migration = None
            return {}
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            items = document.get("models", [])
            models = {
                model.model_version_id: model
                for model in (ModelVersion.model_validate(item) for item in items)
            }
        except (OSError, ValueError, TypeError):
            self._quarantine()
            self.migration = {"from": None, "to": self.DOCUMENT_VERSION, "result": "corrupt-document-quarantined"}
            return {}
        version = self._document_version(document)
        if version < self.DOCUMENT_VERSION:
            self._migrate_document(version, models)
        else:
            self.migration = None
        return models

    @staticmethod
    def _document_version(document: Any) -> int:
        if not isinstance(document, dict):
            return 0
        raw = document.get("version")
        if raw is None:
            return JsonModelRepository.R1_0_DOCUMENT_VERSION
        try:
            return int(raw)
        except (TypeError, ValueError):
            return JsonModelRepository.R1_0_DOCUMENT_VERSION

    def _migrate_document(self, from_version: int, models: dict[str, ModelVersion]) -> None:
        """R1.0 document → R1.1 document, keeping the original bytes as evidence."""

        assert self.path is not None
        backup = self._backup_path()
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(self.path.read_bytes())
        except OSError:  # pragma: no cover - best effort evidence
            backup = None  # type: ignore[assignment]
        self._models = models
        self._persist()
        self.migration = {
            "from": from_version,
            "to": self.DOCUMENT_VERSION,
            "result": "migrated",
            "models": len(models),
            "backup": None if backup is None else str(backup),
        }

    def _backup_path(self) -> Path:
        assert self.path is not None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        return self.path.with_name(f"{self.path.stem}.r1.0-{stamp}{self.path.suffix}")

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
            "format": REGISTRY_FORMAT,
            "version": self.DOCUMENT_VERSION,
            "contract_version": "R1.0",
            "contract_revision": self.CONTRACT_REVISION,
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
