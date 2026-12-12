"""Stable identifier scheme shared by every module (contract-locked).

Identifiers are ``<prefix>_<20 lowercase hex chars>`` so they are opaque, sortable
enough for logs, and cheap to validate. ``combination_id`` is *derived* from the
project and its factor values, so regenerating the same design never duplicates a
combination.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Final, Mapping

ID_PREFIXES: Final[tuple[str, ...]] = (
    "prj",
    "fct",
    "lvl",
    "rsp",
    "cmb",
    "msr",
    "snp",
    "mdl",
    "prd",
    "job",
)

ID_PATTERN: Final[str] = r"^(?:prj|fct|lvl|rsp|cmb|msr|snp|mdl|prd|job)_[0-9a-f]{20}$"
ID_REGEX: Final[re.Pattern[str]] = re.compile(ID_PATTERN)


def new_id(prefix: str) -> str:
    """Return a new random identifier. ``prefix`` must be one of ``ID_PREFIXES``."""
    if prefix not in ID_PREFIXES:
        raise ValueError(f"unknown id prefix: {prefix!r}")
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def is_valid_id(value: str) -> bool:
    return bool(ID_REGEX.fullmatch(value))


def canonical_json(value: Any) -> str:
    """Canonical JSON used for hashing: sorted keys, no whitespace, UTF-8 preserved."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def content_hash(value: Any) -> str:
    """SHA-256 hex digest of canonical JSON."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def combination_id(project_id: str, factor_values: Mapping[str, Any]) -> str:
    """Derive the stable combination id from the project and the factor values.

    Factor values are keyed by ``factor_id``; the canonical JSON ordering makes the
    derivation independent of dict insertion order.
    """
    payload = {"project_id": project_id, "factor_values": dict(factor_values)}
    return f"cmb_{content_hash(payload)[:20]}"
