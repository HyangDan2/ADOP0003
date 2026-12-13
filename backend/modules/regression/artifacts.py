"""Model artifact serialization (WO-0002 R08).

Artifacts are plain JSON — never pickle, never a loader for executable payloads — and
carry a SHA-256 checksum over the canonical payload. ``restore_model`` re-validates the
whole record, checks the checksum, and proves the feature schema is reproducible from
the factors and preprocessing config before anything is registered. An artifact that
fails any of those checks is rejected with ``VALIDATION_ERROR``; a foreign serializer
version is not attempted at all.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.contracts.dto import ModelArtifact
from backend.core.contracts.entities import ModelVersion
from backend.core.contracts.enums import ModelLifecycleStatus
from backend.core.contracts.errors import ValidationError
from backend.core.contracts.ids import new_id
from backend.core.contracts.version import CONTRACT_VERSION

from .features import FeatureLayout, build_rules, factor_specs
from backend.core.contracts.entities import PreprocessingConfig

SERIALIZER_VERSION = "amre-regression-artifact/1.0"
ARTIFACT_FORMAT = "json"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def canonical_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


@dataclass(frozen=True)
class ArtifactStore:
    """Where trained artifacts live (default ``AMRE_ARTIFACT_DIR``/``var/artifacts``)."""

    directory: Path

    @classmethod
    def default(cls) -> "ArtifactStore":
        configured = os.environ.get("AMRE_ARTIFACT_DIR")
        if configured:
            return cls(Path(configured))
        return cls(Path.cwd() / "var" / "artifacts")

    def path_for(self, project_id: str, model_version_id: str) -> Path:
        return self.directory / project_id / f"{model_version_id}.json"

    def write(self, project_id: str, model_version_id: str, payload: Mapping[str, Any]) -> str:
        target = self.path_for(project_id, model_version_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return str(target)

    def read(self, path: str | Path) -> dict[str, Any]:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValidationError("model artifact must be a JSON object")
        return document


def artifact_payload(
    model: ModelVersion, diagnostics: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    layout_columns = [column for entry in model.feature_schema for column in entry.columns]
    return {
        "contract_version": CONTRACT_VERSION,
        "serializer_version": SERIALIZER_VERSION,
        "format": ARTIFACT_FORMAT,
        "model": model.model_dump(mode="json"),
        "design_columns": [stat.column for stat in model.feature_stats],
        "factor_columns": layout_columns,
        "dropped_columns": [
            column
            for column in _generated_columns(model)
            if column not in {stat.column for stat in model.feature_stats}
        ],
        "diagnostics": dict(diagnostics or {}),
        "trust": {
            "external_serialization": False,
            "loader": "json+checksum",
        },
    }


def _generated_columns(model: ModelVersion) -> list[str]:
    """All columns the recorded factors/config would generate, in design order."""

    specs = factor_specs(list(model.feature_schema))
    config = PreprocessingConfig(
        encoder=model.preprocessing_config.encoder,
        missing_policy=str(model.preprocessing_config.missing_policy),
        standardize=model.preprocessing_config.standardize,
        polynomial_degree=model.preprocessing_config.polynomial_degree,
        include_interactions=model.preprocessing_config.include_interactions,
        random_seed=model.preprocessing_config.random_seed,
    )
    return FeatureLayout.build(specs, config).column_names


def build_artifact(
    model: ModelVersion, diagnostics: Mapping[str, Any] | None = None
) -> ModelArtifact:
    payload = artifact_payload(model, diagnostics)
    return ModelArtifact(
        model_version_id=model.model_version_id,
        serializer_version=SERIALIZER_VERSION,
        created_at=utcnow(),
        checksum=canonical_digest(payload),
        payload=payload,
    )


def restore_model(
    artifact: ModelArtifact,
    *,
    project_id: str,
    version_label: str | None = None,
    next_version_label=None,
) -> tuple[ModelVersion, dict[str, Any]]:
    """Validate an artifact and build a new CANDIDATE model version from it."""

    if artifact.serializer_version != SERIALIZER_VERSION:
        raise ValidationError(
            f"unsupported serializer version {artifact.serializer_version!r}; "
            f"expected {SERIALIZER_VERSION!r}"
        )
    document = artifact.payload
    if not isinstance(document, Mapping):
        raise ValidationError("model artifact payload must be an object")
    if document.get("serializer_version") != SERIALIZER_VERSION:
        raise ValidationError("artifact payload serializer version does not match")
    if canonical_digest(document) != artifact.checksum:
        raise ValidationError("artifact checksum does not match its payload")
    if "model" not in document:
        raise ValidationError("artifact payload does not contain a model record")
    try:
        original = ModelVersion.model_validate(document["model"])
    except Exception as exc:  # noqa: BLE001 - pydantic error detail is not contract output
        raise ValidationError("artifact model record is not a valid ModelVersion") from exc
    if original.project_id != project_id:
        raise ValidationError("artifact belongs to another project")

    stats_columns = [stat.column for stat in original.feature_stats]
    if not stats_columns:
        raise ValidationError("artifact has no feature statistics to replay")
    specs = factor_specs(list(original.feature_schema))
    try:
        build_rules(specs, stats_columns)
    except ValidationError as exc:
        raise ValidationError(
            "artifact feature statistics do not match its feature schema: " + exc.message
        ) from exc
    recorded_dropped = list(document.get("dropped_columns") or [])
    if set(recorded_dropped) & set(stats_columns):
        raise ValidationError("artifact lists a design column as both used and dropped")
    if recorded_dropped:
        try:
            build_rules(specs, recorded_dropped)
        except ValidationError as exc:
            raise ValidationError(
                "artifact dropped columns do not match its feature schema: " + exc.message
            ) from exc
    if list(document.get("design_columns") or stats_columns) != stats_columns:
        raise ValidationError("artifact design columns do not match its feature statistics")

    expected_responses = {entry.response_id for entry in original.response_schema}
    if set(original.coefficients.intercept if original.coefficients else {}) != expected_responses:
        raise ValidationError("artifact intercepts do not cover every response")
    for term in original.coefficients.terms if original.coefficients else []:
        if term.term not in set(stats_columns):
            raise ValidationError(
                f"artifact coefficient term {term.term!r} is not a design column"
            )

    now = utcnow()
    label = version_label or (next_version_label(project_id) if next_version_label else "v1")
    restored = original.model_copy(
        update={
            "model_version_id": new_id("mdl"),
            "version_label": label,
            "status": ModelLifecycleStatus.CANDIDATE,
            "parent_model_version_id": original.model_version_id,
            "promotion_decision": None,
            "artifact_path": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    diagnostics = dict(document.get("diagnostics") or {})
    return restored, diagnostics
