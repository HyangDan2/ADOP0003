"""ADOP0003 R2 — Cost Intelligence & Adaptive Pricing Engine (R2 B0.1).

This package is the R2 B0.1 product tree. It is deliberately separate from the
frozen R1.x tree at the repository root (``backend/``, ``frontend/``, ``tests/``):
CO-0005 REV.01 requires the R2 program and data directories to be fully
disjoint from R1.0/R1.1, so nothing under ``r2/`` imports or writes into R1.x.
"""

from .backend.core.contracts.version import (  # noqa: F401
    API_PREFIX,
    CONTRACT_VERSION,
    PRODUCT_GENERATION,
    PRODUCT_VERSION,
    SCHEMA_VERSION,
)
