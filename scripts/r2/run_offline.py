#!/usr/bin/env python3
"""ADOP0003 R2 B0.1 — closed-network launcher (demo mode, one loopback origin).

Release tooling, not product code (WO-R2-B01-0004 §3–§4). It wires the shipped R2
API to the demo (synthetic) database and the prebuilt UI; it adds no endpoint and
fakes no calculation.

Package layout it expects::

    <package>/app/r2/...            product tree at the fixed candidate SHA
    <package>/web/                  frontend/dist built from the same SHA
    <package>/run.py                this file
    <package>/var/r2/               data home created on first start
      ops/                         operating DB directory (NOT created in demo mode)
      demo/demo.sqlite3            demo fixture DB (합성 데이터)
      demo/adop0003-r2-demo.sqlite3  product demo store (SQLite 영속화, 재기동 유지)
      demo/dataset_from_db.json     the dataset the API serves, read back from the demo DB

From a repository checkout (``python3 scripts/r2/run_offline.py --web-dir r2/frontend/dist``)
it resolves ``app`` to the repository root.

Environment: ``R2_DATA_HOME`` (default ``<package>/var/r2``), ``R2_DEMO_DB``,
``R2_OPERATING_DB``, ``R2_HOST``, ``R2_PORT``, ``R2_LOG_LEVEL``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _resolve_app_dir(here: Path) -> Path:
    for candidate in (here / "app", here, here.parent.parent):
        if (candidate / "r2" / "backend" / "api" / "app.py").is_file():
            return candidate
    raise SystemExit(
        "run.py: cannot find the R2 product tree. Expected ./app/r2/backend/api/app.py in the "
        "package or a repository checkout."
    )


def _resolve_web_dir(here: Path, explicit: str) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates += [here / "web", here / "r2" / "frontend" / "dist"]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def _resolve_home(here: Path, explicit: str) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("R2_DATA_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (here / "var" / "r2").resolve()


def _print_banner(
    here: Path, mode, app_dir: Path, web_dir: Path | None, host: str, port: int
) -> None:
    info: dict[str, object] = {}
    info_path = here / "RC_INFO.json"
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
    print("ADOP0003 — R2 B0.1 Cost Intelligence (closed network, demo mode)")
    if info:
        print(f"  package        {info.get('package', '-')}")
        print(f"  product SHA    {info.get('product_sha', '-')}")
        print(f"  built          {info.get('built_at', '-')} on {info.get('build_platform', '-')}")
    print(f"  product tree   {app_dir}")
    print(f"  demo mode      {mode.action} (합성 데이터 — 실제 회사 데이터가 아닙니다)")
    print(f"  demo DB        {mode.db_path}")
    print(f"  data home      {mode.demo_dir.parent}")
    print(f"  operating DB   {mode.operating_db} (demo mode does not open it)")
    print(
        "  sample facts   parts={parts} observations={observations} valid={active_observations}"
        " models={products} bom_lines={bom_lines} scenarios={scenarios}".format(**mode.counts)
    )
    print(f"  dataset id     {mode.dataset_id}")
    print(f"  fixture file sha256    {mode.fixture_file_sha256}")
    print(f"  fixture content sha256 {mode.fixture_content_sha256}")
    print(f"  served data    {mode.snapshot} (sha256 {mode.snapshot_sha256[:16]}…)")
    print(f"  demo DB sha256 {mode.db_sha256}")
    print(f"  API            http://{host}:{port}/api/v2/docs")
    if web_dir is None:
        print("  UI             NOT MOUNTED (no web/index.html) — API only")
    else:
        print(f"  UI             http://{host}:{port}/  ({web_dir})")
    print("  offline        no outbound network is used; everything is served by this process")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="ADOP0003 R2 B0.1 closed-network launcher (demo mode)")
    parser.add_argument("--host", default=os.environ.get("R2_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("R2_PORT", "8000")))
    parser.add_argument("--home", default="", help="data home (default <package>/var/r2)")
    parser.add_argument("--db", default="", help="demo DB file (default <home>/demo/demo.sqlite3)")
    parser.add_argument("--web-dir", default=os.environ.get("R2_WEB_DIST", ""))
    parser.add_argument("--demo-reset", action="store_true", help="샘플 초기화 후 기동")
    parser.add_argument("--log-level", default=os.environ.get("R2_LOG_LEVEL", "info"))
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="prepare the demo database, print the banner and exit (no server)",
    )
    args = parser.parse_args(argv)

    app_dir = _resolve_app_dir(here)
    sys.path.insert(0, str(app_dir))

    from r2.backend.mock.demo_mode import create_demo_app  # noqa: E402

    web_dir = _resolve_web_dir(here, args.web_dir)
    home = _resolve_home(here, args.home)
    app = create_demo_app(
        home=home,
        demo_db_path=args.db or None,
        reset=args.demo_reset,
        web_dir=web_dir,
        serve_ui=True,
    )
    mode = app.state.demo_mode
    _print_banner(here, _ModeView(mode), app_dir, web_dir, args.host, args.port)
    if args.prepare_only:
        return 0

    import uvicorn

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        access_log=True,
        server_header=False,
    )
    return 0


class _ModeView:
    """Attribute view over the demo-mode dict printed by the banner."""

    def __init__(self, payload: dict) -> None:
        self.action = payload.get("action", "reuse")
        self.db_path = payload.get("db_path", "")
        self.demo_dir = Path(payload.get("demo_dir", "."))
        self.operating_db = payload.get("operating_db", "")
        self.dataset_id = payload.get("dataset_id", "")
        self.fixture_content_sha256 = payload.get("fixture_content_sha256", "")
        self.fixture_file_sha256 = payload.get("fixture_file_sha256", "")
        self.snapshot = payload.get("snapshot", "")
        self.snapshot_sha256 = payload.get("snapshot_sha256", "")
        self.db_sha256 = payload.get("db_sha256", "")
        self.counts = payload.get("counts", {})


if __name__ == "__main__":
    raise SystemExit(main())
