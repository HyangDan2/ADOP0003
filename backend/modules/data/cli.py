"""Offline CLI for the WO-0001 Data Engine.

No network, no server: everything runs against one SQLite file, which is what a
closed-network deployment needs for sample generation, templates and data repair.

Examples
--------
    python3 -m backend.modules.data.cli init --db ./data/amre.sqlite3
    python3 -m backend.modules.data.cli demo --db ./data/amre.sqlite3 --export-dir ./out
    python3 -m backend.modules.data.cli template --db ./data/amre.sqlite3 \
        --project prj_... --format csv --out ./out/template.csv
    python3 -m backend.modules.data.cli import --db ./data/amre.sqlite3 \
        --project prj_... --file ./out/dataset.csv --dry-run
    python3 -m backend.modules.data.cli validate --db ./data/amre.sqlite3 --project prj_...
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from backend.core.contracts.dto import (
    DatasetExportRequest,
    DatasetImportRequest,
    SnapshotCreateRequest,
)
from backend.core.contracts.enums import DatasetFormat

from .engine import SqliteDataEngine
from .sample import create_sample_project

DEFAULT_DB = "data/amre.sqlite3"


def _format(value: str | DatasetFormat) -> DatasetFormat:
    if isinstance(value, DatasetFormat):
        return value
    try:
        return DatasetFormat(value.lower())
    except ValueError as exc:
        raise SystemExit(f"unknown format: {value}") from exc


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _engine(args: argparse.Namespace) -> SqliteDataEngine:
    return SqliteDataEngine(args.db)


def _open_project(engine: SqliteDataEngine, identifier: str) -> str:
    """Resolve a project id or exact name to a project id."""
    if identifier.startswith("prj_"):
        return identifier
    page = engine.list_projects(limit=500, include_archived=True)
    for summary in page.items:
        if summary.name == identifier:
            return summary.project_id
    raise SystemExit(f"project not found: {identifier}")


def _parse_mapping(raw: Sequence[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in raw:
        if "=" not in item:
            raise SystemExit(f"--map expects SOURCE=TARGET, got {item!r}")
        source, target = item.split("=", 1)
        mapping[source] = target
    return mapping


def cmd_init(args: argparse.Namespace) -> int:
    engine = _engine(args)
    _print(engine.storage_summary())
    engine.close()
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    engine = _engine(args)
    sample = create_sample_project(
        engine,
        name=args.name,
        with_measurements=not args.no_measurements,
        with_snapshot=not args.no_snapshot,
    )
    payload = sample.as_dict()
    if args.export_dir:
        target = Path(args.export_dir)
        target.mkdir(parents=True, exist_ok=True)
        files: dict[str, str] = {}
        for fmt in (DatasetFormat.CSV, DatasetFormat.XLSX, DatasetFormat.JSON):
            exported = engine.export_dataset(
                sample.project_id,
                DatasetExportRequest(format=fmt, include_excluded=True, include_predicted=True),
            )
            path = target / exported.filename
            path.write_bytes(base64.b64decode(exported.content_base64))
            files[fmt.value] = str(path)
        for fmt in (DatasetFormat.CSV, DatasetFormat.XLSX):
            template = engine.build_import_template(sample.project_id, format=fmt)
            path = target / f"template.{fmt.value}"
            path.write_bytes(template)
            files[f"template_{fmt.value}"] = str(path)
        payload["files"] = files
    _print(payload)
    engine.close()
    return 0


def cmd_template(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    content = engine.build_import_template(
        project_id,
        format=_format(args.format),
        include_example_row=not args.header_only,
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_bytes(content)
    print(f"{args.out} ({len(content)} bytes)")
    engine.close()
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    exported = engine.export_dataset(
        project_id,
        DatasetExportRequest(
            format=_format(args.format),
            include_predicted=args.include_predicted,
            include_excluded=args.include_excluded,
        ),
    )
    content = base64.b64decode(exported.content_base64)
    out = Path(args.out or exported.filename)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(content)
    _print(
        {
            "path": str(out),
            "rows": exported.row_count,
            "sha256": exported.sha256,
            "format": exported.format.value,
        }
    )
    engine.close()
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    raw = Path(args.file).read_bytes()
    request = DatasetImportRequest(
        format=_format(args.format),
        data_base64=base64.b64encode(raw).decode("ascii"),
        dry_run=args.dry_run,
        create_snapshot=not args.no_snapshot,
        column_mapping=_parse_mapping(args.map),
    )
    if args.preview:
        _print(engine.preview_import(project_id, request, row_limit=args.preview_rows).model_dump(mode="json"))
        engine.close()
        return 0
    result = engine.import_dataset(project_id, request)
    _print(result.model_dump(mode="json"))
    engine.close()
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    report = engine.validate_dataset(project_id, snapshot_id=args.snapshot)
    _print(report.model_dump(mode="json"))
    engine.close()
    return 0 if report.is_valid else 1


def cmd_history(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    page = engine.get_history(project_id, limit=args.limit, offset=args.offset)
    _print(page.model_dump(mode="json"))
    engine.close()
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    engine = _engine(args)
    _print(engine.storage_summary())
    engine.close()
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    snapshot = engine.create_snapshot(project_id, SnapshotCreateRequest(label=args.label))
    _print(snapshot.model_dump(mode="json"))
    engine.close()
    return 0


def cmd_train_frame(args: argparse.Namespace) -> int:
    engine = _engine(args)
    project_id = _open_project(engine, args.project)
    frame = engine.build_training_frame(project_id, snapshot_id=args.snapshot)
    payload = frame.model_dump(mode="json")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{args.out} ({len(frame.rows)} rows)")
    else:
        _print(payload)
    engine.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m backend.modules.data.cli",
        description="WO-0001 Data & Combination Engine — offline CLI",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help=f"SQLite file (default {DEFAULT_DB})")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="create/migrate the database")
    init.set_defaults(func=cmd_init)

    demo = subparsers.add_parser("demo", help="create the synthetic demo project")
    demo.add_argument("--name", default="AMRE synthetic demo")
    demo.add_argument("--export-dir", default=None)
    demo.add_argument("--no-measurements", action="store_true")
    demo.add_argument("--no-snapshot", action="store_true")
    demo.set_defaults(func=cmd_demo)

    template = subparsers.add_parser("template", help="write an import template")
    template.add_argument("--project", required=True)
    template.add_argument("--format", default="csv")
    template.add_argument("--out", required=True)
    template.add_argument("--header-only", action="store_true")
    template.set_defaults(func=cmd_template)

    export = subparsers.add_parser("export", help="export a dataset")
    export.add_argument("--project", required=True)
    export.add_argument("--format", default="csv")
    export.add_argument("--out", default=None)
    export.add_argument("--include-predicted", action="store_true")
    export.add_argument("--include-excluded", action="store_true")
    export.set_defaults(func=cmd_export)

    importer = subparsers.add_parser("import", help="import a dataset")
    importer.add_argument("--project", required=True)
    importer.add_argument("--file", required=True)
    importer.add_argument("--format", default=None)
    importer.add_argument("--map", action="append", default=[], metavar="SOURCE=TARGET")
    importer.add_argument("--dry-run", action="store_true")
    importer.add_argument("--no-snapshot", action="store_true")
    importer.add_argument("--preview", action="store_true")
    importer.add_argument("--preview-rows", type=int, default=20)
    importer.set_defaults(func=cmd_import)

    validate = subparsers.add_parser("validate", help="validate the stored dataset")
    validate.add_argument("--project", required=True)
    validate.add_argument("--snapshot", default=None)
    validate.set_defaults(func=cmd_validate)

    history = subparsers.add_parser("history", help="print the change history")
    history.add_argument("--project", required=True)
    history.add_argument("--limit", type=int, default=20)
    history.add_argument("--offset", type=int, default=0)
    history.set_defaults(func=cmd_history)

    summary = subparsers.add_parser("summary", help="print storage facts")
    summary.set_defaults(func=cmd_summary)

    snapshot = subparsers.add_parser("snapshot", help="create an immutable snapshot")
    snapshot.add_argument("--project", required=True)
    snapshot.add_argument("--label", default="")
    snapshot.set_defaults(func=cmd_snapshot)

    frame = subparsers.add_parser("train-frame", help="write the ACTUAL-only training frame")
    frame.add_argument("--project", required=True)
    frame.add_argument("--snapshot", default=None)
    frame.add_argument("--out", default=None)
    frame.set_defaults(func=cmd_train_frame)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "format", None) is None and args.command == "import":
        guess = Path(args.file).suffix.lstrip(".").lower()
        args.format = guess if guess in {"csv", "xlsx", "json"} else "csv"
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
