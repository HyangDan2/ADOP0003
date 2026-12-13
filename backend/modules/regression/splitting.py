"""Leak-free splitting for WO-0002 (REV.01 §2).

A *formulation* is a ``combination_id``. Splits are computed over formulation ids and
rows inherit their formulation's side, so repeated measurements of one formulation can
never sit in both train and validation. Both the 1차/2차 comparison and the holdout
evaluation use these functions, and the chosen ids are recorded in the training
diagnostics so the zero-overlap property is auditable after the fact.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from backend.core.contracts.errors import InsufficientDataError


@dataclass(frozen=True)
class GroupSplit:
    train_ids: tuple[str, ...]
    validation_ids: tuple[str, ...]

    @property
    def overlap(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.train_ids) & set(self.validation_ids)))

    def is_disjoint(self) -> bool:
        return not self.overlap

    def as_dict(self) -> dict[str, list[str]]:
        return {
            "train_formulation_ids": list(self.train_ids),
            "validation_formulation_ids": list(self.validation_ids),
        }


def unique_ids(ids: Sequence[str]) -> list[str]:
    return sorted({str(value) for value in ids})


def group_holdout(
    ids: Sequence[str], test_size: float, seed: int
) -> GroupSplit:
    """Hold out whole formulations; never fewer than one on either side."""

    unique = unique_ids(ids)
    if len(unique) < 2:
        raise InsufficientDataError(
            "at least 2 formulations are required to build a train/validation split"
        )
    if not 0.0 < float(test_size) < 1.0:
        raise InsufficientDataError("test_size must be strictly between 0 and 1")
    shuffled = _shuffled(unique, seed)
    validation_count = min(
        max(1, int(round(len(unique) * float(test_size)))), len(unique) - 1
    )
    validation = tuple(sorted(shuffled[:validation_count]))
    train = tuple(sorted(shuffled[validation_count:]))
    return GroupSplit(train_ids=train, validation_ids=validation)


def group_kfold(ids: Sequence[str], folds: int, seed: int) -> list[GroupSplit]:
    """Fold ``k`` of a formulation-grouped k-fold CV (deterministic)."""

    unique = unique_ids(ids)
    if folds < 2:
        raise InsufficientDataError("cross validation requires at least 2 folds")
    if len(unique) < folds * 2:
        raise InsufficientDataError(
            f"{len(unique)} formulations are too few for {folds} grouped folds"
        )
    shuffled = _shuffled(unique, seed)
    buckets: list[list[str]] = [[] for _ in range(folds)]
    for index, formulation in enumerate(shuffled):
        buckets[index % folds].append(formulation)
    splits: list[GroupSplit] = []
    for bucket in buckets:
        validation = tuple(sorted(bucket))
        train = tuple(sorted(set(unique) - set(validation)))
        splits.append(GroupSplit(train_ids=train, validation_ids=validation))
    return splits


def assign(rows: Sequence[object], split: GroupSplit, *, attribute: str = "combination_id"):
    """Return ``(train_rows, validation_rows)`` by the row's formulation id."""

    train_set = set(split.train_ids)
    train: list[object] = []
    validation: list[object] = []
    for row in rows:
        identifier = getattr(row, attribute)
        if identifier in train_set:
            train.append(row)
        else:
            validation.append(row)
    return train, validation


def _shuffled(values: Sequence[str], seed: int) -> list[str]:
    order = list(values)
    rng = np.random.default_rng(int(seed))
    indices = np.arange(len(order))
    rng.shuffle(indices)
    return [order[int(index)] for index in indices]


def split_signature(split: GroupSplit) -> dict[str, object]:
    """Small, comparable description of a split for diagnostics/reports."""

    return {
        "train_formulations": len(split.train_ids),
        "validation_formulations": len(split.validation_ids),
        "overlap": len(split.overlap),
        **split.as_dict(),
    }


def mean_or_none(values: Sequence[float | None]) -> float | None:
    kept = [value for value in values if value is not None and math.isfinite(value)]
    if not kept:
        return None
    return float(np.mean(kept))


__all__ = [
    "GroupSplit",
    "unique_ids",
    "group_holdout",
    "group_kfold",
    "assign",
    "split_signature",
    "mean_or_none",
]
