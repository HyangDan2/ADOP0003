"""Error contract: stable machine-readable codes, domain exceptions, HTTP mapping.

Every REST error body has the same shape (``ErrorResponse``), and every engine
raises ``AMREError`` subclasses. WO-0001 ~ 0003 must not invent ad-hoc codes; add
a code here in an additive contract revision instead.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Final

from .base import ContractModel, UtcDatetime

from . import version


class ErrorCode(str, Enum):
    """Stable error codes. Values are part of the API contract."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    IMMUTABLE_RESOURCE = "IMMUTABLE_RESOURCE"
    CONSTRAINT_VIOLATION = "CONSTRAINT_VIOLATION"
    VALUE_TYPE_MIXING = "VALUE_TYPE_MIXING"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    OUT_OF_DOMAIN = "OUT_OF_DOMAIN"
    MODEL_NOT_ACTIVE = "MODEL_NOT_ACTIVE"
    SNAPSHOT_MISMATCH = "SNAPSHOT_MISMATCH"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    IMPORT_FORMAT_ERROR = "IMPORT_FORMAT_ERROR"
    ARTIFACT_UNAVAILABLE = "ARTIFACT_UNAVAILABLE"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


HTTP_STATUS_BY_CODE: Final[dict[ErrorCode, int]] = {
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.IMMUTABLE_RESOURCE: 409,
    ErrorCode.CONSTRAINT_VIOLATION: 422,
    ErrorCode.VALUE_TYPE_MIXING: 422,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.OUT_OF_DOMAIN: 422,
    ErrorCode.MODEL_NOT_ACTIVE: 409,
    ErrorCode.SNAPSHOT_MISMATCH: 409,
    ErrorCode.INSUFFICIENT_DATA: 422,
    ErrorCode.IMPORT_FORMAT_ERROR: 422,
    ErrorCode.ARTIFACT_UNAVAILABLE: 409,
    ErrorCode.PAYLOAD_TOO_LARGE: 413,
    ErrorCode.INTERNAL_ERROR: 500,
}


class ErrorDetail(ContractModel):
    """Where and why a single field or rule failed."""

    field: str | None = None
    reason: str


class ErrorResponse(ContractModel):
    """The only error body shape the API ever returns."""

    code: ErrorCode
    message: str
    details: list[ErrorDetail] = []
    request_id: str | None = None
    timestamp: UtcDatetime
    contract_version: str = version.CONTRACT_VERSION


def error_response(
    code: ErrorCode,
    message: str,
    *,
    details: list[ErrorDetail] | None = None,
    request_id: str | None = None,
) -> ErrorResponse:
    return ErrorResponse(
        code=code,
        message=message,
        details=details or [],
        request_id=request_id,
        timestamp=datetime.now(timezone.utc),
    )


class AMREError(Exception):
    """Base domain error carried across module boundaries."""

    code: ErrorCode = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str,
        *,
        details: list[ErrorDetail] | None = None,
        code: ErrorCode | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []
        if code is not None:
            self.code = code

    @property
    def http_status(self) -> int:
        return HTTP_STATUS_BY_CODE[self.code]

    def to_response(self, request_id: str | None = None) -> ErrorResponse:
        return error_response(
            self.code, self.message, details=self.details, request_id=request_id
        )


class ValidationError(AMREError):
    code = ErrorCode.VALIDATION_ERROR


class NotFoundError(AMREError):
    code = ErrorCode.NOT_FOUND


class ConflictError(AMREError):
    code = ErrorCode.CONFLICT


class ImmutableResourceError(AMREError):
    code = ErrorCode.IMMUTABLE_RESOURCE


class ConstraintViolationError(AMREError):
    code = ErrorCode.CONSTRAINT_VIOLATION


class ValueTypeMixingError(AMREError):
    code = ErrorCode.VALUE_TYPE_MIXING


class InvalidStateTransitionError(AMREError):
    code = ErrorCode.INVALID_STATE_TRANSITION


class OutOfDomainError(AMREError):
    code = ErrorCode.OUT_OF_DOMAIN


class ModelNotActiveError(AMREError):
    code = ErrorCode.MODEL_NOT_ACTIVE


class SnapshotMismatchError(AMREError):
    code = ErrorCode.SNAPSHOT_MISMATCH


class InsufficientDataError(AMREError):
    code = ErrorCode.INSUFFICIENT_DATA


class ImportFormatError(AMREError):
    code = ErrorCode.IMPORT_FORMAT_ERROR


class ArtifactUnavailableError(AMREError):
    code = ErrorCode.ARTIFACT_UNAVAILABLE


class PayloadTooLargeError(AMREError):
    code = ErrorCode.PAYLOAD_TOO_LARGE


def not_found(resource: str, identifier: str) -> NotFoundError:
    return NotFoundError(f"{resource} not found: {identifier}")


def detail(field: str | None, reason: str) -> ErrorDetail:
    return ErrorDetail(field=field, reason=reason)


def error_body_example(code: ErrorCode = ErrorCode.NOT_FOUND) -> dict[str, Any]:
    """Example used for OpenAPI documentation of the error envelope."""
    return {
        "code": code.value,
        "message": "project not found: prj_00000000000000000001",
        "details": [{"field": "project_id", "reason": "no project with this id"}],
        "request_id": "req_0000000000",
        "timestamp": "2026-01-01T00:00:00Z",
        "contract_version": version.CONTRACT_VERSION,
    }
