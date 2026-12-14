"""Dataset access for the WO-0002 regression engine.

WO-0002 never owns dataset storage. It reads a frozen, project-scoped view of the
canonical dataset through :class:`DatasetSource`:

* :class:`DataEngineDatasetSource` adapts the frozen ``DataEngineProtocol`` (WO-0001)
  to that seam, including immutable dataset snapshots.
* :class:`StaticDatasetSource` serves both hand-built bundles (numerical tests,
  synthetic datasets) and snapshot bundles without touching WO-0001.

Training rows are built per *formulation*: one row per combination (``combination_id``),
with each response value aggregated as the mean of its ACTUAL measurements (and of
the repeats inside a measurement). Repeated measurements therefore never become
extra regression rows, which is what keeps the 1차/2차 group split leak-free.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from backend.core.contracts.dto import CombinationQuery, MeasurementQuery
from backend.core.contracts.entities import (
    Combination,
    DatasetSnapshot,
    Factor,
    Measurement,
    Response,
)
from backend.core.contracts.enums import DataValueType, ExclusionStatus
from backend.core.contracts.errors import (
    AMREError,
    ArtifactUnavailableError,
    SnapshotMismatchError,
    ValidationError,
    not_found,
)
from backend.core.contracts.ids import content_hash
from backend.core.contracts.protocols import DataEngineProtocol

COMBINATION_PAGE_LIMIT = 500
MEASUREMENT_PAGE_LIMIT = 1000


@dataclass(frozen=True)
class DatasetBundle:
    """One immutable view of a project's dataset (live or from a snapshot)."""

    project_id: str
    factors: tuple[Factor, ...] = ()
    responses: tuple[Response, ...] = ()
    combinations: tuple[Combination, ...] = ()
    measurements: tuple[Measurement, ...] = ()
    snapshot_id: str | None = None
    snapshot_label: str = ""

    @property
    def factor_by_id(self) -> dict[str, Factor]:
        return {factor.factor_id: factor for factor in self.factors}

    @property
    def response_by_id(self) -> dict[str, Response]:
        return {response.response_id: response for response in self.responses}

    @property
    def combination_by_id(self) -> dict[str, Combination]:
        return {combo.combination_id: combo for combo in self.combinations}

    def included_combinations(self) -> tuple[Combination, ...]:
        return tuple(
            combo
            for combo in self.combinations
            if combo.exclusion_status is ExclusionStatus.INCLUDED
        )

    def with_snapshot(self, snapshot: DatasetSnapshot, label: str = "") -> "DatasetBundle":
        return DatasetBundle(
            project_id=self.project_id,
            factors=self.factors,
            responses=self.responses,
            combinations=self.combinations,
            measurements=self.measurements,
            snapshot_id=snapshot.snapshot_id,
            snapshot_label=label or snapshot.label,
        )


class DatasetSource(Protocol):
    """The only dataset seam the regression engine depends on.

    ``load`` is the full training view. Prediction needs far less: one formulation's
    factor values (``load_combination``) or the design index without any measurement
    rows (``load_combinations``). Those two exist so a single-row prediction never has
    to pull a 100k-measurement dataset through the WO-0001 page API (Gate B, WO-R11-0003
    §4.2: request-time full load made p95 5.99 s at the 100k workload).
    """

    def load(self, project_id: str, snapshot_id: str | None = None) -> DatasetBundle: ...

    def load_combination(self, project_id: str, combination_id: str) -> Combination | None: ...

    def load_combinations(self, project_id: str) -> dict[str, Combination]: ...


# ---------------------------------------------------------------------------
# Static source (tests, synthetic data, pre-built snapshot bundles)
# ---------------------------------------------------------------------------


class StaticDatasetSource:
    """Serve pre-built bundles keyed by project and optional snapshot id."""

    def __init__(self, bundles: DatasetBundle | Iterable[DatasetBundle]) -> None:
        if isinstance(bundles, DatasetBundle):
            bundles = [bundles]
        self._bundles: dict[tuple[str, str | None], DatasetBundle] = {}
        for bundle in bundles:
            self._bundles[(bundle.project_id, bundle.snapshot_id)] = bundle

    def register(self, bundle: DatasetBundle) -> None:
        self._bundles[(bundle.project_id, bundle.snapshot_id)] = bundle

    def load_combination(self, project_id: str, combination_id: str) -> Combination | None:
        for bundle in self._bundles.values():
            combination = bundle.combination_by_id.get(combination_id)
            if combination is not None:
                return combination
        return None

    def load_combinations(self, project_id: str) -> dict[str, Combination]:
        bundle = self._bundles.get((project_id, None))
        if bundle is None:
            candidates = [
                item for (pid, _snap), item in self._bundles.items() if pid == project_id
            ]
            if len(candidates) == 1:
                bundle = candidates[0]
        if bundle is None:
            return {}
        return dict(bundle.combination_by_id)

    def load(self, project_id: str, snapshot_id: str | None = None) -> DatasetBundle:
        bundle = self._bundles.get((project_id, snapshot_id))
        if bundle is None and snapshot_id is None:
            # Fall back to any registered bundle of that project (test convenience).
            candidates = [
                item
                for (pid, _snap), item in self._bundles.items()
                if pid == project_id
            ]
            if len(candidates) == 1:
                bundle = candidates[0]
        if bundle is None:
            if snapshot_id is not None:
                raise not_found("snapshot", snapshot_id)
            raise not_found("project", project_id)
        return bundle


# ---------------------------------------------------------------------------
# WO-0001 adapter
# ---------------------------------------------------------------------------


class DataEngineDatasetSource:
    """Read the canonical dataset through ``DataEngineProtocol`` (WO-0001).

    Snapshot payloads are not part of the protocol surface (the snapshot entity only
    carries a ``storage_ref`` and a ``content_hash``). The adapter accepts an explicit
    ``snapshot_payload_reader`` and otherwise falls back to the in-memory reference
    implementation (``data.snapshot_payloads`` / ``data.store.snapshot_payloads``).
    A production WO-0001 passes its own reader; nothing here writes dataset records.
    """

    def __init__(
        self,
        data: DataEngineProtocol,
        snapshot_payload_reader: Callable[[str], Mapping[str, Any]] | None = None,
    ) -> None:
        self.data = data
        self._reader = snapshot_payload_reader

    # -- public seam ------------------------------------------------------
    def load(self, project_id: str, snapshot_id: str | None = None) -> DatasetBundle:
        if snapshot_id is None:
            return self._live(project_id)
        snapshot = self.data.get_snapshot(snapshot_id)
        if snapshot.project_id != project_id:
            raise SnapshotMismatchError("snapshot belongs to another project")
        document = self._snapshot_payload(snapshot_id)
        actual_hash = content_hash(document)
        if snapshot.content_hash != actual_hash:
            raise SnapshotMismatchError(
                "snapshot payload does not match its recorded content_hash"
            )
        bundle = self._bundle_from_document(project_id, document)
        return bundle.with_snapshot(snapshot)

    # -- prediction-only views (no measurement rows) ----------------------
    def load_combination(self, project_id: str, combination_id: str) -> Combination | None:
        """One formulation, read by its id — the single-row prediction path.

        The project is not filtered here: the engine keeps its own check so a
        combination of another project still fails as a validation error, exactly as
        it did when the whole dataset was loaded.
        """

        try:
            return self.data.get_combination(combination_id)
        except AMREError:
            return None

    def load_combinations(self, project_id: str) -> dict[str, Combination]:
        """The design index (combinations only), for batch prediction."""

        combos = self._collect(
            lambda offset: self.data.query_combinations(
                project_id,
                CombinationQuery(limit=COMBINATION_PAGE_LIMIT, offset=offset),
            )
        )
        return {combo.combination_id: combo for combo in combos}

    # -- live data --------------------------------------------------------
    def _live(self, project_id: str) -> DatasetBundle:
        factors = list(self.data.list_factors(project_id))
        responses = list(self.data.list_responses(project_id))
        combos = self._collect(
            lambda offset: self.data.query_combinations(
                project_id,
                CombinationQuery(limit=COMBINATION_PAGE_LIMIT, offset=offset),
            )
        )
        measurements = self._collect(
            lambda offset: self.data.query_measurements(
                project_id,
                MeasurementQuery(limit=MEASUREMENT_PAGE_LIMIT, offset=offset),
            )
        )
        return DatasetBundle(
            project_id=project_id,
            factors=tuple(factors),
            responses=tuple(responses),
            combinations=tuple(combos),
            measurements=tuple(measurements),
        )

    @staticmethod
    def _collect(fetch: Callable[[int], Any]) -> list[Any]:
        collected: list[Any] = []
        offset = 0
        while True:
            page = fetch(offset)
            items = list(page.items)
            collected.extend(items)
            offset += len(items)
            if not items or offset >= page.total:
                break
        return collected

    # -- snapshots --------------------------------------------------------
    def _snapshot_payload(self, snapshot_id: str) -> Mapping[str, Any]:
        if self._reader is not None:
            return self._reader(snapshot_id)
        for holder in (self.data, getattr(self.data, "store", None)):
            if holder is None:
                continue
            payloads = getattr(holder, "snapshot_payloads", None)
            if isinstance(payloads, Mapping) and snapshot_id in payloads:
                return payloads[snapshot_id]
        raise ArtifactUnavailableError(
            f"snapshot payload is not readable for {snapshot_id}; "
            "pass snapshot_payload_reader when wiring DataEngineDatasetSource"
        )

    @staticmethod
    def _bundle_from_document(project_id: str, document: Mapping[str, Any]) -> DatasetBundle:
        try:
            factors = [Factor.model_validate(item) for item in document["factors"]]
            responses = [Response.model_validate(item) for item in document["responses"]]
            combinations = [
                Combination.model_validate(item) for item in document["combinations"]
            ]
            measurements = [
                Measurement.model_validate(item) for item in document["measurements"]
            ]
        except KeyError as exc:  # pragma: no cover - defensive
            raise ValidationError(f"snapshot payload is missing {exc.args[0]!r}") from exc
        return DatasetBundle(
            project_id=project_id,
            factors=tuple(factors),
            responses=tuple(responses),
            combinations=tuple(combinations),
            measurements=tuple(measurements),
        )


# ---------------------------------------------------------------------------
# Training rows
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrainingRow:
    combination_id: str
    factor_values: Mapping[str, Any]
    values: Mapping[str, float]


@dataclass(frozen=True)
class PreparedRows:
    rows: tuple[TrainingRow, ...] = ()
    excluded_formulations: int = 0
    incomplete_formulations: int = 0
    duplicate_measurements: int = 0
    warnings: tuple[str, ...] = ()

    def __len__(self) -> int:
        return len(self.rows)


def prepare_training_rows(
    bundle: DatasetBundle, response_ids: Sequence[str]
) -> PreparedRows:
    """Build one complete row per formulation (combination_id).

    A row needs an ACTUAL value for every requested response; ACTUAL measurements of
    one response inside one formulation are averaged (repeats stay in the mean), so
    repeated measurements never multiply rows.
    """

    wanted = tuple(dict.fromkeys(response_ids))
    if not wanted:
        raise ValidationError("at least one response_id is required")

    values: dict[str, dict[str, list[float]]] = {}
    duplicate_measurements = 0
    for measurement in bundle.measurements:
        if measurement.value_type is not DataValueType.ACTUAL:
            continue
        if measurement.response_id not in wanted:
            continue
        value = measurement.effective_value
        if value is None or not math.isfinite(float(value)):
            continue
        slot = values.setdefault(measurement.combination_id, {})
        bucket = slot.setdefault(measurement.response_id, [])
        if bucket:
            duplicate_measurements += 1
        bucket.append(float(value))

    rows: list[TrainingRow] = []
    incomplete = 0
    excluded = 0
    for combo in bundle.combinations:
        if combo.exclusion_status is not ExclusionStatus.INCLUDED:
            excluded += 1
            continue
        found = values.get(combo.combination_id, {})
        if any(response_id not in found for response_id in wanted):
            incomplete += 1
            continue
        rows.append(
            TrainingRow(
                combination_id=combo.combination_id,
                factor_values=dict(combo.factor_values),
                values={
                    response_id: sum(found[response_id]) / len(found[response_id])
                    for response_id in wanted
                },
            )
        )
    rows.sort(key=lambda row: row.combination_id)
    return PreparedRows(
        rows=tuple(rows),
        excluded_formulations=excluded,
        incomplete_formulations=incomplete,
        duplicate_measurements=duplicate_measurements,
    )


def formulation_ids(rows: Sequence[TrainingRow]) -> list[str]:
    return sorted({row.combination_id for row in rows})


__all__ = [
    "COMBINATION_PAGE_LIMIT",
    "MEASUREMENT_PAGE_LIMIT",
    "DatasetBundle",
    "DatasetSource",
    "StaticDatasetSource",
    "DataEngineDatasetSource",
    "TrainingRow",
    "PreparedRows",
    "prepare_training_rows",
    "formulation_ids",
]
