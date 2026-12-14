"""Contract version constants for ADOP0003 (AMRE).

Any change to a name, field, enum member, or protocol signature inside
``backend/core/contracts`` requires a contract revision (see CONTRACT_LOCK.md).
"""

from __future__ import annotations

from typing import Final

CONTRACT_VERSION: Final[str] = "R1.0"
#: Additive contract revision on top of :data:`CONTRACT_VERSION` (ADOP0003-CO-0003).
#:
#: R1.1 only adds optional fields and enum members, so the wire version string stays
#: ``R1.0``: R1.0 clients keep parsing every existing payload, R1.0 records already on
#: disk keep their ``contract_version``, and the frozen R1.0 pins
#: (``tests/contracts``, ``frontend``) stay meaningful. The revision is carried here,
#: in ``docs/architecture/CONTRACT_MANIFEST.json`` and in ``CONTRACT_LOCK.md`` §7.
CONTRACT_REVISION: Final[str] = "R1.1"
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
