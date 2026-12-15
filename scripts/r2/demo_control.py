#!/usr/bin/env python3
"""ADOP0003 R2 B0.1 — sample (합성) data control for the demo store.

Operator-facing entry point for WO-R2-B01-0004 §2:

    python3 scripts/r2/demo_control.py paths                      # where demo vs operating data live
    python3 scripts/r2/demo_control.py init   --home var/r2       # load the fixture into the demo DB
    python3 scripts/r2/demo_control.py reset  --home var/r2       # 샘플 초기화
    python3 scripts/r2/demo_control.py verify --home var/r2       # audit: counts + DB->fixture round trip
    python3 scripts/r2/demo_control.py status --json

Every command refuses to write outside ``<home>/demo``; the operating database
(``<home>/ops/adop0003-r2-ops.sqlite3``) is never touched by this script.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from r2.backend.mock import demo_db  # noqa: E402


def _emit(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    for key, value in payload.items():
        if isinstance(value, dict):
            print(f"{key}:")
            for inner, inner_value in value.items():
                print(f"  {inner}: {inner_value}")
        else:
            print(f"{key}: {value}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADOP0003 R2 B0.1 sample data control")
    parser.add_argument("command", choices=("paths", "init", "reset", "reload", "verify", "status", "export"))
    parser.add_argument("--home", default="", help="data root (default R2_DATA_HOME or <repo>/var/r2)")
    parser.add_argument("--db", default="", help="demo DB file (default <home>/demo/demo.sqlite3)")
    parser.add_argument("--fixture", default="", help="fixture JSON (default r2/backend/mock/fixtures/dataset.json)")
    parser.add_argument("--out", default="", help="export target")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    paths = demo_db.demo_paths(home=args.home or None, demo_db=args.db or None)
    fixture = Path(args.fixture) if args.fixture else None
    try:
        if args.command == "paths":
            payload = {
                "data_home": str(paths.home),
                "demo_dir": str(paths.demo_dir),
                "demo_db": str(paths.demo_db),
                "operating_db": str(paths.operating_db),
                "snapshot": str(paths.snapshot),
                "separated": paths.separated,
            }
        elif args.command == "init":
            payload = demo_db.load_fixture(paths.demo_db, fixture_path=fixture, action="init").as_dict()
        elif args.command == "reload":
            payload = demo_db.load_fixture(paths.demo_db, fixture_path=fixture, action="reload").as_dict()
        elif args.command == "reset":
            payload = demo_db.reset_demo(paths.demo_db, fixture_path=fixture).as_dict()
        elif args.command == "verify":
            payload = demo_db.verify(paths.demo_db, fixture_path=fixture)
        elif args.command == "export":
            target = demo_db.export_snapshot(paths.demo_db, out=args.out or None)
            payload = {"snapshot": str(target), "sha256": demo_db.sha256_file(target)}
        else:
            payload = demo_db.status(paths.demo_db)
    except demo_db.DemoDatabaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if args.command in ("init", "reload", "reset"):
        demo_db.export_snapshot(paths.demo_db)
    _emit(payload, args.json)
    if args.command == "verify":
        failures = [check for check in payload.get("checks", []) if not check["ok"]]
        if failures:
            print(f"verify: {len(failures)} check(s) failed", file=sys.stderr)
        return 0 if payload.get("ok") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
