"""R2 B0.1 — the reference engine bound to a SQLite store.

``CostIntelligenceEngine`` (``r2/backend/service/engine.py``) implements the four
screens' behaviour — price priority, revision chains, affected-model recalculation,
update history, restore. Gate A kept that behaviour in memory. This subclass keeps
the behaviour and the contract and changes only where the state lives:

* on open, the working state is read from the SQLite file instead of a JSON fixture;
* the learned per-part weights stored in ``pricing_models`` are rehydrated and used
  as-is — a restart does not silently retrain, so ``model_id``/``trained_at`` of a
  price model survive a process restart (evidence for WO-R2-B01-0001 §1 학습 가중치
  영속화 and AC-05);
* every mutating public operation becomes one transaction: the operation runs, its
  complete difference is written by :meth:`SqliteStore.commit_state` inside one
  ``BEGIN IMMEDIATE … COMMIT``, and if anything raises the engine's state is
  re-installed from the file, so a failed write cannot leave a half-applied price,
  BOM or history entry behind (원자적 보존).

Nothing in ``engine.py``, ``pricing.py`` or ``costing.py`` is modified, so the other
workstreams keep their files untouched.
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Iterable, TypeVar

import numpy as np

from ..core.contracts.entities import Part, PriceObservation, PricingModel
from ..core.contracts.enums import ObservationState, UpdateKind
from ..service.engine import CostIntelligenceEngine, UpdateUndo
from ..service.pricing import TrainedPricer, build_layout, canonical_spec, train_pricer
from .paths import DataMode
from .records import EngineState, UndoRecord
from .store import SqliteStore

T = TypeVar("T")


def expected_training_fingerprint(part: Part, observations: Iterable[PriceObservation]) -> str:
    """The fingerprint ``pricing.train_pricer`` stamps on a model for these rows.

    Recomputed without fitting, so a stored model can be validated cheaply.
    """
    usable = sorted(
        obs.observation_id
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and obs.currency == part.default_currency
        and obs.price_unit == part.default_price_unit
    )
    return hashlib.sha256("|".join(usable).encode("utf-8")).hexdigest()[:32]


def rehydrate_pricer(
    part: Part, observations: list[PriceObservation], model: PricingModel
) -> TrainedPricer | None:
    """Rebuild the fitted pricer from stored weights, or ``None`` if it is stale.

    The feature layout is a pure function of the part schema and its confirmed rows,
    so what has to be stored is only the fitted part: coefficients, intercept and
    metrics. ``None`` means the stored model no longer matches the data (or the
    schema) and the part must be retrained.
    """
    usable = [
        obs
        for obs in observations
        if obs.state is ObservationState.ACTIVE
        and obs.currency == part.default_currency
        and obs.price_unit == part.default_price_unit
    ]
    if expected_training_fingerprint(part, observations) != model.training_fingerprint:
        return None
    layout = build_layout(part, usable)
    if tuple(model.feature_keys) != layout.keys or layout.width != model.metrics.n_features:
        return None
    targets: list[float] = []
    for obs in usable:
        if layout.encode(canonical_spec(obs.spec_values)) is None:
            continue
        targets.append(obs.unit_price)
    if not targets:
        return None
    weights = np.asarray([model.coefficients[key] for key in model.feature_keys], dtype=float)
    return TrainedPricer(
        part=part,
        layout=layout,
        weights=weights,
        intercept=model.intercept,
        model=model,
        mean_price=float(np.mean(targets)),
        min_price=float(np.min(targets)),
        max_price=float(np.max(targets)),
        observations=usable,
    )


class PersistentCostIntelligenceEngine(CostIntelligenceEngine):
    """The four-screen engine backed by :class:`SqliteStore`."""

    def __init__(
        self,
        store: SqliteStore,
        dataset: dict[str, Any] | None = None,
        *,
        seed_if_empty: bool = True,
    ) -> None:
        self.store = store
        self._scope_depth = 0
        state = store.load_state()
        seeded = False
        if seed_if_empty and not state.parts and dataset is not None and store.mode is DataMode.DEMO:
            state = store.import_dataset(dataset)
            seeded = True
        self._install(state)
        if self._restore_pricers() or seeded:
            # Newly fitted weights (a fresh demo seed, or a model the file does not
            # have yet) are written immediately so the next open reads them.
            store.commit_state(self._state())

    # ------------------------------------------------------------------
    # state installation
    # ------------------------------------------------------------------
    def _install(self, state: EngineState) -> None:
        self.dataset_meta = self.store.engine_dataset_meta()
        self.parts = state.parts
        self.observations = state.observations
        self.products = state.products
        self.bom = state.bom
        self.updates = state.updates
        self.snapshots = state.snapshots
        self.undo = {
            update_id: UpdateUndo(**record.as_kwargs()) for update_id, record in state.undo.items()
        }
        self.pending_rows = state.pending_rows
        self.pending_label = state.pending_label
        self._pricers = {}
        for part_id, part in self.parts.items():
            stored = state.pricers.get(part_id)
            rehydrated = None
            if stored is not None:
                rehydrated = rehydrate_pricer(part, self._observations_of(part_id), stored)
            self._pricers[part_id] = rehydrated
        self._rebuild_cost_cache()

    def _restore_pricers(self) -> bool:
        """Fit every part the file has no usable weights for; report if any changed."""
        changed = False
        for part_id, pricer in list(self._pricers.items()):
            if pricer is not None:
                continue
            trained = train_pricer(self.parts[part_id], self._observations_of(part_id))
            if trained is not None:
                self._pricers[part_id] = trained
                changed = True
        if changed:
            self._rebuild_cost_cache()
        return changed

    def _rebuild_cost_cache(self) -> None:
        self._cost_cache = {}
        for product_id in self.products:
            self._cost_cache[product_id] = self._compute_cost(product_id)

    def _state(self) -> EngineState:
        return EngineState(
            parts=self.parts,
            observations=self.observations,
            products=self.products,
            bom=self.bom,
            updates=self.updates,
            snapshots=self.snapshots,
            undo={
                update_id: UndoRecord(
                    part_ids=list(undo.part_ids),
                    observations_before=list(undo.observations_before),
                    created_observation_ids=list(undo.created_observation_ids),
                    bom_before=dict(undo.bom_before),
                )
                for update_id, undo in self.undo.items()
            },
            pricers={
                part_id: (pricer.model if pricer is not None else None)
                for part_id, pricer in self._pricers.items()
            },
            pending_rows=self.pending_rows,
            pending_label=self.pending_label,
        )

    def reload_from_store(self) -> None:
        """Discard the working state and re-read the file (used after a failed write)."""
        self._install(self.store.load_state())
        self._restore_pricers()

    # ------------------------------------------------------------------
    # transaction wrapper
    # ------------------------------------------------------------------
    def _atomic(self, operation: Callable[[], T]) -> T:
        if self._scope_depth:
            return operation()
        self._scope_depth += 1
        try:
            try:
                result = operation()
                self.store.commit_state(self._state())
                return result
            except BaseException:
                # The file is authoritative; drop whatever the failed operation left
                # in memory so the next read cannot see an unpersisted change.
                self.reload_from_store()
                raise
        finally:
            self._scope_depth -= 1

    # ------------------------------------------------------------------
    # mutating operations (one transaction each)
    # ------------------------------------------------------------------
    def create_part(self, request):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.create_part(self, request))

    def register_price(self, ref: str, request):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.register_price(self, ref, request))

    def bulk_prices(self, request, *, kind: UpdateKind = UpdateKind.PRICE_BULK):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.bulk_prices(self, request, kind=kind))

    def refresh(self, part_ids: Iterable[str] = (), *, dry_run: bool = False):  # type: ignore[override]
        if dry_run:
            result = CostIntelligenceEngine.refresh(self, part_ids, dry_run=True)
            # 미리보기(저장 없음): base refresh retrains in place, so drop that too.
            self.reload_from_store()
            return result
        return self._atomic(lambda: CostIntelligenceEngine.refresh(self, part_ids, dry_run=False))

    def stage_scenario(self, scenario_id: str):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.stage_scenario(self, scenario_id))

    def clear_pending(self) -> None:  # type: ignore[override]
        self._atomic(lambda: CostIntelligenceEngine.clear_pending(self))

    def replace_bom(self, ref: str, request):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.replace_bom(self, ref, request))

    def create_product(self, request):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.create_product(self, request))

    def restore(self, update_id: str, reason: str = ""):  # type: ignore[override]
        return self._atomic(lambda: CostIntelligenceEngine.restore(self, update_id, reason))

    # ------------------------------------------------------------------
    # storage diagnostics (not part of the frozen wire contract)
    # ------------------------------------------------------------------
    def storage_info(self) -> dict[str, Any]:
        return self.store.stats()


__all__ = [
    "PersistentCostIntelligenceEngine",
    "rehydrate_pricer",
    "expected_training_fingerprint",
]
