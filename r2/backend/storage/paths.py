"""R2 B0.1 — physical separation of the operational and demo (synthetic) database.

Requirement (PO-GATE_A-PASS-20261215-001 / WO-R2-B01-0004 §2): "실제 운영 데이터와
demo 데이터 경로를 물리적으로 분리" — not a flag inside one database, not a table
prefix, two different files in two different directories, so demo data can never be
read by, written by, or joined with operational data.

Layout (``<data_dir>`` defaults to ``R2_DATA_DIR`` or ``<repo>/var/r2``)::

    var/r2/demo/adop0003-r2-demo.sqlite3     합성(샘플) 데이터 전용
    var/r2/ops/adop0003-r2-ops.sqlite3       실제 운영 데이터 전용

Three independent guards:

1. :func:`StoragePaths.resolve` refuses a configuration where the two paths collapse
   onto the same file/directory, and refuses any path whose directory is not the one
   belonging to that mode (``…/demo/…`` for demo, ``…/ops/…`` for ops).
2. The database file itself records its mode on creation (``dataset_meta.data_mode``);
   opening a demo file in ops mode — or the reverse — raises
   :class:`~r2.backend.storage.store.DataModeMismatchError`.
3. The sample dataset may only be seeded into a demo database;
   :meth:`~r2.backend.storage.store.SqliteStore.import_dataset` refuses it in ops mode,
   and the demo database refuses a dataset that is not labelled synthetic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

DEMO_DATABASE_NAME = "adop0003-r2-demo.sqlite3"
OPS_DATABASE_NAME = "adop0003-r2-ops.sqlite3"

DATA_DIR_ENV = "R2_DATA_DIR"
DATA_MODE_ENV = "R2_DATA_MODE"


class DataMode(StrEnum):
    """Which physically separate database this instance serves."""

    DEMO = "demo"
    OPS = "ops"


class StoragePathError(ValueError):
    """The requested data layout would let demo and operational data mix."""


@dataclass(frozen=True)
class StoragePaths:
    data_dir: Path
    mode: DataMode
    database: Path
    demo_database: Path
    ops_database: Path

    @property
    def directory(self) -> Path:
        return self.database.parent

    @property
    def other_database(self) -> Path:
        return self.ops_database if self.mode is DataMode.DEMO else self.demo_database

    def as_dict(self) -> dict[str, str]:
        return {
            "mode": self.mode.value,
            "data_dir": str(self.data_dir),
            "database": str(self.database),
            "demo_database": str(self.demo_database),
            "ops_database": str(self.ops_database),
        }

    @classmethod
    def resolve(
        cls,
        data_dir: str | Path | None = None,
        mode: str | DataMode | None = None,
    ) -> "StoragePaths":
        root = Path(data_dir or os.environ.get(DATA_DIR_ENV) or REPO_ROOT / "var" / "r2")
        root = root.expanduser().resolve()
        raw_mode = mode if mode is not None else os.environ.get(DATA_MODE_ENV) or DataMode.DEMO
        try:
            resolved_mode = DataMode(str(raw_mode).strip().lower())
        except ValueError as error:
            raise StoragePathError(f"알 수 없는 데이터 모드입니다: {raw_mode!r} (demo|ops)") from error

        demo_database = (root / DataMode.DEMO.value / DEMO_DATABASE_NAME).resolve()
        ops_database = (root / DataMode.OPS.value / OPS_DATABASE_NAME).resolve()
        cls._assert_separate(demo_database, ops_database)

        database = demo_database if resolved_mode is DataMode.DEMO else ops_database
        # The file must live in the directory that belongs to its mode: a demo
        # instance can never be pointed at the operational file by configuration.
        if database.parent.name != resolved_mode.value:
            raise StoragePathError(
                f"{resolved_mode.value} 데이터베이스는 '{resolved_mode.value}' 디렉터리에 있어야 합니다: {database}"
            )
        return cls(
            data_dir=root,
            mode=resolved_mode,
            database=database,
            demo_database=demo_database,
            ops_database=ops_database,
        )

    @staticmethod
    def _assert_separate(demo_database: Path, ops_database: Path) -> None:
        if demo_database == ops_database:
            raise StoragePathError("demo와 운영 데이터베이스 경로가 같습니다 — 물리 분리가 깨집니다.")
        if demo_database.parent == ops_database.parent:
            raise StoragePathError("demo와 운영 데이터베이스가 같은 디렉터리에 있습니다 — 물리 분리가 깨집니다.")
        if demo_database.name == ops_database.name:
            raise StoragePathError("demo와 운영 데이터베이스 파일명이 같습니다 — 물리 분리가 깨집니다.")
        for left, right in ((demo_database, ops_database), (ops_database, demo_database)):
            try:
                left.parent.relative_to(right.parent)
            except ValueError:
                continue
            raise StoragePathError(f"데이터베이스 경로가 다른 모드 디렉터리에 포함됩니다: {left} ⊂ {right.parent}")


__all__ = [
    "DataMode",
    "StoragePaths",
    "StoragePathError",
    "DEMO_DATABASE_NAME",
    "OPS_DATABASE_NAME",
    "REPO_ROOT",
]
