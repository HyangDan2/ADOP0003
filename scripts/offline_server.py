#!/usr/bin/env python3
"""ADOP0003 AMRE RC — closed-network server (API + built Workbench UI, one origin).

This launcher is release tooling, not product code. It does not modify the frozen
product: it imports ``create_app()`` exactly as the product ships it (real WO-0001/0002/0003
engines), and only adds a static mount for the prebuilt frontend so the browser talks to
``/api/v1/...`` on the same origin — the closed network has no Vite dev proxy.

Layout it expects (the RC archive)::

    <package>/app/          # product tree at the fixed candidate SHA
    <package>/web/          # frontend/dist built from the same SHA
    <package>/server.py     # this file
    <package>/RC_INFO.json  # product SHA and build facts

Run from a repo checkout instead (``python scripts/offline_server.py --web-dir frontend/dist``)
and it resolves ``app`` to the repository root.

Environment: the product's own variables still apply (``AMRE_DATA_DB``,
``AMRE_ADAPTIVE_STATE``, ``AMRE_MODEL_REGISTRY``, ``AMRE_ARTIFACT_DIR``, ``AMRE_SEED``,
``AMRE_PROMOTION_POLICY``). ``AMRE_HOST`` / ``AMRE_PORT`` / ``AMRE_WEB_DIST`` /
``AMRE_LOG_LEVEL`` are read by this launcher.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _resolve_app_dir(here: Path) -> Path:
    # RC package: <pkg>/server.py + <pkg>/app/.  Repository checkout: <repo>/scripts/offline_server.py.
    for candidate in (here / "app", here, here.parent):
        if (candidate / "backend" / "api" / "main.py").is_file():
            return candidate
    raise SystemExit(
        "server.py: cannot find the product tree. Expected ./app/backend/api/main.py "
        "inside the RC package, or a repository checkout."
    )


def _resolve_web_dir(here: Path, explicit: str) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates += [here / "web", here / "frontend" / "dist", here.parent / "frontend" / "dist"]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def _print_info(here: Path, app_dir: Path, web_dir: Path | None, host: str, port: int) -> None:
    info: dict[str, object] = {}
    info_path = here / "RC_INFO.json"
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}

    release = info.get("release", "unknown release")
    print(f"ADOP0003 AMRE — {release} (closed network)")
    if info:
        print(f"  package          {info.get('package', '-')}")
        print(f"  product SHA      {info.get('product_sha', '-')}")
        print(f"  contract         {info.get('contract_version', '-')} "
              f"(revision {info.get('contract_revision', '-')})")
        print(f"  built            {info.get('built_at', '-')} on {info.get('build_platform', '-')}")
        targets = info.get("targets") or {}
        if targets:
            print("  targets          " + ", ".join(f"{name}={status}" for name, status in targets.items()))
    print(f"  product tree     {app_dir}")
    print(f"  database         {os.environ.get('AMRE_DATA_DB', 'var/amre.sqlite3')}")
    print(f"  model registry   {os.environ.get('AMRE_MODEL_REGISTRY', '<db dir>/models/registry.json')}")
    print(f"  adaptive state   {os.environ.get('AMRE_ADAPTIVE_STATE', '<db dir>/adaptive/state.json')}")
    if web_dir is None:
        print("  workbench UI     NOT MOUNTED (no web/index.html found) — API only")
    print(f"  API docs         http://{host}:{port}/docs")
    if web_dir is not None:
        print(f"  workbench UI     http://{host}:{port}/  ({web_dir})")
    print("  offline          no outbound network is used; everything is served from this process")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="ADOP0003 AMRE R1.0 RC closed-network server")
    parser.add_argument("--host", default=os.environ.get("AMRE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AMRE_PORT", "8000")))
    parser.add_argument("--web-dir", default=os.environ.get("AMRE_WEB_DIST", ""))
    parser.add_argument(
        "--log-level", default=os.environ.get("AMRE_LOG_LEVEL", "info"), help="uvicorn log level"
    )
    args = parser.parse_args(argv)

    app_dir = _resolve_app_dir(here)
    sys.path.insert(0, str(app_dir))

    import uvicorn
    from fastapi.staticfiles import StaticFiles

    from backend.api.main import create_app
    from backend.core.contracts.version import CONTRACT_VERSION

    app = create_app()
    web_dir = _resolve_web_dir(here, args.web_dir)
    if web_dir is not None:
        # Mounted last: /api/v1, /docs and /openapi.json are matched before this catch-all.
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="workbench")

    _print_info(here, app_dir, web_dir, args.host, args.port)
    try:
        from backend.core.contracts.version import CONTRACT_REVISION
    except ImportError:  # older product tree without the additive revision marker
        CONTRACT_REVISION = "-"
    print(f"  contract version {CONTRACT_VERSION} (revision {CONTRACT_REVISION})")
    if CONTRACT_REVISION not in ("R1.0", "-"):
        print(
            "  upgrade          one-way: this build writes the additive R1.1 keys (as null), and an\n"
            "                   R1.0 binary rejects those records. Keep R1.1 data with R1.1."
        )
    sys.stdout.flush()

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        access_log=True,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
