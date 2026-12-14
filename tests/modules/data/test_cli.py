"""Offline CLI: init, demo, export, template, import, validate (WO-0001 deliverable)."""

from __future__ import annotations

import json

from backend.modules.data.cli import main


def run(capsys, *argv: str) -> tuple[int, str]:  # type: ignore[no-untyped-def]
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out


def test_init_creates_the_database(tmp_path, capsys) -> None:
    db = tmp_path / "cli.sqlite3"
    code, out = run(capsys, "--db", str(db), "init")
    assert code == 0
    payload = json.loads(out)
    # R1.1 (WO-R11-0003) adds migration 2 (request idempotency table): the schema
    # version is a re-pin, not a weakened assertion — 1 → 2 is the only change.
    assert payload["schema_version"] == 2
    assert payload["journal_mode"] == "wal"
    assert db.exists()


def test_demo_creates_sample_and_exports(tmp_path, capsys) -> None:
    db = tmp_path / "cli.sqlite3"
    out_dir = tmp_path / "out"
    code, out = run(capsys, "--db", str(db), "demo", "--export-dir", str(out_dir), "--no-snapshot")
    assert code == 0
    payload = json.loads(out)
    assert payload["project_id"].startswith("prj_")
    assert payload["combination_count"] > 0
    assert payload["actual_measurements"] > 0
    assert payload["predicted_measurements"] > 0
    assert payload["snapshot_id"] is None
    for key in ("csv", "xlsx", "json", "template_csv", "template_xlsx"):
        assert (out_dir / payload["files"][key].split("/")[-1]).exists()

    validate_code, validate_out = run(capsys, "--db", str(db), "validate", "--project", payload["project_id"])
    assert validate_code == 0
    report = json.loads(validate_out)
    assert report["is_valid"] is True


def test_template_export_import_and_history(tmp_path, capsys) -> None:
    db = tmp_path / "cli.sqlite3"
    _, demo_out = run(capsys, "--db", str(db), "demo", "--no-measurements", "--no-snapshot")
    project_id = json.loads(demo_out)["project_id"]

    template_path = tmp_path / "template.csv"
    code, _ = run(
        capsys,
        "--db",
        str(db),
        "template",
        "--project",
        project_id,
        "--format",
        "csv",
        "--out",
        str(template_path),
    )
    assert code == 0
    header = template_path.read_text(encoding="utf-8").splitlines()[0]
    assert header.startswith("combination_id,exclusion_status,exclusion_reason,binder_ratio")

    # Import the example row back in (dry run first).
    code, out = run(
        capsys,
        "--db",
        str(db),
        "import",
        "--project",
        project_id,
        "--file",
        str(template_path),
        "--dry-run",
    )
    assert code == 0
    result = json.loads(out)
    assert result["dry_run"] is True

    export_path = tmp_path / "export.csv"
    code, out = run(
        capsys,
        "--db",
        str(db),
        "export",
        "--project",
        project_id,
        "--format",
        "csv",
        "--out",
        str(export_path),
        "--include-excluded",
    )
    assert code == 0
    exported = json.loads(out)
    assert exported["rows"] == 108
    assert export_path.exists()

    code, out = run(capsys, "--db", str(db), "history", "--project", project_id, "--limit", "2")
    assert code == 0
    history = json.loads(out)
    assert len(history["items"]) == 2

    code, out = run(capsys, "--db", str(db), "summary")
    assert code == 0
    assert json.loads(out)["tables"]["projects"] == 1


def test_train_frame_command(tmp_path, capsys) -> None:
    db = tmp_path / "cli.sqlite3"
    _, demo_out = run(capsys, "--db", str(db), "demo")
    project_id = json.loads(demo_out)["project_id"]
    frame_path = tmp_path / "frame.json"
    code, out = run(
        capsys,
        "--db",
        str(db),
        "train-frame",
        "--project",
        project_id,
        "--out",
        str(frame_path),
    )
    assert code == 0
    frame = json.loads(frame_path.read_text(encoding="utf-8"))
    assert frame["project_id"] == project_id
    assert frame["rows"]
    assert frame["predicted_measurements_ignored"] > 0


def test_unknown_project_name_is_reported(tmp_path, capsys) -> None:
    db = tmp_path / "cli.sqlite3"
    run(capsys, "--db", str(db), "init")
    try:
        main(["--db", str(db), "validate", "--project", "does-not-exist"])
    except SystemExit as exc:  # argparse/SystemExit path in _open_project
        assert "project not found" in str(exc.code)
    else:  # pragma: no cover - SystemExit is the expected path
        raise AssertionError("unknown project must exit")
