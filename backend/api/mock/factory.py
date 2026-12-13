"""Reference (mock) engine set as an injectable app factory.

The product path builds the real engines (``backend/api/engines.py``). The contract
suite, however, is written against the shared synthetic fixture document
(``samples/mock_fixtures/fixtures.json``) with its committed identifiers, and those
tests are the frozen acceptance evidence for the wire contract — they are not part of
Gate B integration and must not be rewritten to chase a different dataset.

``create_mock_engine_bundle`` therefore exposes the pre-existing mock wiring through
the same ``EngineBundle`` shape ``create_app()`` consumes, so ``tests/conftest.py``
can keep testing the exact fixture application while ``create_app()`` itself serves
the real engines. Nothing here is used by product code.
"""

from __future__ import annotations

from pathlib import Path

from backend.api.engines import EngineBundle, EnginePaths

from .adaptive_engine import MockAdaptiveEngine
from .data_engine import InMemoryDataEngine
from .regression_engine import MockRegressionEngine
from .seed import seed_store
from .store import Store

__all__ = ["create_mock_engine_bundle"]

_MEMORY = Path(":memory:")


def create_mock_engine_bundle(seed: bool = True) -> EngineBundle:
    store = Store()
    if seed:
        seed_store(store)
    data = InMemoryDataEngine(store)
    regression = MockRegressionEngine(store, data)
    adaptive = MockAdaptiveEngine(store, data, regression)
    return EngineBundle(
        data=data,  # type: ignore[arg-type]
        regression=regression,  # type: ignore[arg-type]
        adaptive=adaptive,  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        paths=EnginePaths(
            database=_MEMORY,
            adaptive_state=_MEMORY,
            model_registry=_MEMORY,
            artifacts=_MEMORY,
        ),
    )
