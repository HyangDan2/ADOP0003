"""R2 B0.1 — demo mode wiring (synthetic data served from the isolated demo DB).

Demo mode is the "최초 실행 즉시 샘플 데이터로 시작" path of WO-R2-B01-0004 §2:

1. the committed fixture is loaded into the demo SQLite store
   (:mod:`r2.backend.mock.demo_db`) — a real database, physically separate from the
   operating one;
2. the dataset the API serves is *read back out of that database*
   (``var/r2/demo/dataset_from_db.json``), so the running product shows what the
   demo store actually holds;
3. ``--demo-reset`` / :func:`reset` restores the sample state by deleting the demo
   database and reloading the fixture.

The calculation path is untouched: no response is faked here. The reference service
still computes every price and total from the data it is handed (an unknown spec is
``needs_review``, never an invented number).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import demo_db
from .demo_db import DemoPaths, demo_paths

DEMO_STATUS_NAME = "demo_mode.json"
MODE_FILE_KEY = "demo_mode"


@dataclass(frozen=True)
class DemoMode:
    """What the launcher/app needs to know about the demo store it is serving."""

    enabled: bool
    db_path: Path
    snapshot: Path
    operating_db: Path
    demo_dir: Path
    dataset_id: str
    fixture_content_sha256: str
    fixture_file_sha256: str
    snapshot_sha256: str
    db_sha256: str
    counts: dict[str, int]
    prepared_at: str
    action: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "demo_mode": self.enabled,
            "action": self.action,
            "db_path": str(self.db_path),
            "demo_dir": str(self.demo_dir),
            "operating_db": str(self.operating_db),
            "snapshot": str(self.snapshot),
            "dataset_id": self.dataset_id,
            "fixture_content_sha256": self.fixture_content_sha256,
            "fixture_file_sha256": self.fixture_file_sha256,
            "snapshot_sha256": self.snapshot_sha256,
            "db_sha256": self.db_sha256,
            "counts": self.counts,
            "prepared_at": self.prepared_at,
            "isolation": "demo DB lives under <data home>/demo; the operating DB is a separate file",
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def prepare(
    *,
    home: str | Path | None = None,
    demo_db_path: str | Path | None = None,
    reset: bool = False,
    fixture_path: str | Path | None = None,
) -> DemoMode:
    """Make the demo store usable and return its facts (initialise, reuse or reset)."""

    paths: DemoPaths = demo_paths(home=home, demo_db=demo_db_path)
    target = demo_db.assert_demo_target(paths.demo_db, paths)
    action: str
    if reset:
        result = demo_db.reset_demo(target, fixture_path=fixture_path)
        action = "reset"
    elif not target.exists() or not demo_db.schema_present(target):
        result = demo_db.load_fixture(target, fixture_path=fixture_path, action="init")
        action = "init"
    else:
        current = demo_db.status(target)
        counts = current.get("counts", {})
        meta = current.get("dataset_meta", {})
        stale = any(counts.get(key, 0) != minimum for key, minimum in demo_db.REQUIRED_COUNTS.items())
        if meta.get("db_schema_version") != demo_db.DB_SCHEMA_VERSION or stale:
            result = demo_db.load_fixture(target, fixture_path=fixture_path, action="reload")
            action = "reload"
        else:
            result = None
            action = "reuse"
    if result is not None:
        action = result.action
    snapshot = demo_db.export_snapshot(target)
    facts = demo_db.status(target)
    mode = DemoMode(
        enabled=True,
        db_path=target,
        snapshot=snapshot,
        operating_db=paths.operating_db,
        demo_dir=paths.demo_dir,
        dataset_id=facts.get("dataset_meta", {}).get("dataset_id", "unknown"),
        fixture_content_sha256=facts.get("dataset_meta", {}).get("fixture_content_sha256", ""),
        fixture_file_sha256=facts.get("dataset_meta", {}).get("fixture_file_sha256", ""),
        snapshot_sha256=demo_db.sha256_file(snapshot),
        db_sha256=facts.get("db_sha256", ""),
        counts=facts.get("counts", {}),
        prepared_at=_now(),
        action=action,
    )
    status_file = paths.demo_dir / DEMO_STATUS_NAME
    status_file.write_text(json.dumps(mode.as_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # The API factory reads R2_DATASET before any explicit path; point it at the snapshot
    # read back from the demo DB so `uvicorn ...:create_app --factory` in a demo shell
    # serves demo data too.
    os.environ["R2_DATASET"] = str(snapshot)
    return mode


def reset(*, home: str | Path | None = None, demo_db_path: str | Path | None = None) -> DemoMode:
    """샘플 초기화 — restore the demo store to the committed synthetic fixture."""

    return prepare(home=home, demo_db_path=demo_db_path, reset=True)


def status(*, home: str | Path | None = None, demo_db_path: str | Path | None = None) -> dict[str, Any]:
    paths = demo_paths(home=home, demo_db=demo_db_path)
    payload = demo_db.status(paths.demo_db)
    payload["status_file"] = str(paths.demo_dir / DEMO_STATUS_NAME)
    return payload


def create_demo_app(
    *,
    home: str | Path | None = None,
    demo_db_path: str | Path | None = None,
    reset: bool = False,
    web_dir: str | Path | None = None,
    serve_ui: bool = True,
    fixture_path: str | Path | None = None,
):
    """Build the R2 API over the demo database (the offline package entrypoint)."""

    mode = prepare(
        home=home, demo_db_path=demo_db_path, reset=reset, fixture_path=fixture_path
    )
    from ..api.app import create_app  # imported here so the CLI does not need FastAPI

    # The product store lives under the same data home as the demo fixture DB
    # (``<home>/demo/adop0003-r2-demo.sqlite3`` for demo mode), so ``--home`` moves
    # both together. Whenever the fixture DB was (re)written — first use, stale
    # schema, explicit ``--demo-reset`` — the store is re-seeded to the same
    # baseline; a plain restart (``reuse``) keeps the committed history (AC-05/AC-09).
    app = create_app(
        dataset_path=mode.snapshot,
        data_dir=mode.demo_dir.parent,
        data_mode="demo",
        demo_reset=mode.action != "reuse",
        serve_ui=serve_ui and web_dir is None,
    )
    app.state.demo_mode = mode.as_dict()
    app.state.dataset_path = str(mode.snapshot)
    opened_store = app.state.store
    app.state.product_store = str(opened_store.paths.database) if opened_store.paths else None

    if web_dir is not None:
        resolved = Path(web_dir).expanduser().resolve()
        if not (resolved / "index.html").is_file():
            raise FileNotFoundError(f"web dir has no index.html: {resolved}")
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(resolved), html=True), name="ui")
    return app
