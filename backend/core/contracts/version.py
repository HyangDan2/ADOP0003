"""Contract version constants for ADOP0003 (AMRE).

Any change to a name, field, enum member, or protocol signature inside
``backend/core/contracts`` requires a contract revision (see CONTRACT_LOCK.md).
"""

from __future__ import annotations

from typing import Final

CONTRACT_VERSION: Final[str] = "R1.0"
SCHEMA_VERSION: Final[str] = "1.0.0"
API_VERSION: Final[str] = "v1"
API_PREFIX: Final[str] = f"/api/{API_VERSION}"
OPENAPI_VERSION: Final[str] = "3.1.0"
SERVICE_NAME: Final[str] = "ADOP0003-AMRE"
SERVICE_TITLE: Final[str] = "ADOP0003 — Adaptive Material Ratio Engine (AMRE) API"
SERVICE_DESCRIPTION: Final[str] = (
    "R1.0 contract-locked API for the Adaptive Material Ratio Engine. "
    "Every endpoint is offline-first: no LLM, external API, CDN or font server is contacted."
)
