"""Frozen identifiers for the R2 B0.1 contract.

Product version and wire/schema compatibility version are deliberately distinct
(ADOP0003-CO-0005 REV.01 §4): the product is ``R2 B0.1`` while the wire contract
is ``r2.b0.1`` server-side and ``v2`` in the URL prefix.
"""

from __future__ import annotations

from typing import Final

PRODUCT_GENERATION: Final[str] = "R2"
PRODUCT_VERSION: Final[str] = "R2 B0.1"
PRODUCT_NAME_KO: Final[str] = "부품 원가 지능 (Cost Intelligence)"
CONTRACT_VERSION: Final[str] = "ADOP0003-R2-B01-CONTRACT-1"
SCHEMA_VERSION: Final[str] = "r2.b0.1"
API_PREFIX: Final[str] = "/api/v2"

MAX_PAGE_SIZE: Final[int] = 200
DEFAULT_PAGE_SIZE: Final[int] = 50

#: Rounding policy for every monetary value that crosses the contract.
#: Unit prices are stored and returned with 4 decimals, line/total costs with 2.
UNIT_PRICE_DECIMALS: Final[int] = 4
COST_DECIMALS: Final[int] = 2
SHARE_DECIMALS: Final[int] = 6
