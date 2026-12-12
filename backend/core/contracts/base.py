"""Base model, identifier aliases and timezone handling for all contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from .ids import ID_PATTERN


def _ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware (UTC is expected)")
    return value.astimezone(timezone.utc)


#: A timezone-aware datetime, normalised to UTC.
UtcDatetime = Annotated[datetime, AfterValidator(_ensure_aware_utc)]

#: An opaque identifier produced by :mod:`backend.core.contracts.ids`.
IdStr = Annotated[str, StringConstraints(pattern=ID_PATTERN)]

#: Machine-readable name of a factor or response: lower_snake, max 64 chars.
NameStr = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]

#: Human-readable single line text.
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]

#: Free-form text (descriptions, notes, reasons).
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]

#: SHA-256 hex digest.
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ContractModel(BaseModel):
    """Base for every DTO and entity.

    ``extra="forbid"`` is intentional: an unknown field means the caller and the
    contract disagree, and silently dropping it would corrupt a dataset.
    """

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=False,
        ser_json_timedelta="iso8601",
    )


class EntityModel(ContractModel):
    """Base for persisted entities (mutable records)."""


class ImmutableModel(ContractModel):
    """Base for frozen records such as snapshots and prediction records."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=False,
        frozen=True,
    )


# Re-exported so entity modules only import from ``base``.
__all__ = [
    "ContractModel",
    "EntityModel",
    "ImmutableModel",
    "Field",
    "UtcDatetime",
    "IdStr",
    "NameStr",
    "ShortText",
    "LongText",
    "Sha256Hex",
]
