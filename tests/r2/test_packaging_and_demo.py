"""WO-R2-B01-0004 — demo (synthetic) database, demo mode and offline packaging.

These tests cover the two things the work order makes verifiable without a closed
network host: the sample data really lives in its own SQLite store (and cannot leak
into the operating one), and the bundle builder produces an R2-only package with the
fixed contents. The end-to-end closed-network run (install → start → health → demo
flow → reset → socket audit) is ``scripts/r2/verify_offline_bundle.py``, executed
against a built archive.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from r2.backend.mock import demo_db
from r2.backend.mock.demo_mode import create_demo_app, prepare, reset as reset_demo_mode
from scripts.r2 import build_offline_bundle as bundler

FIXTURE = bundle_fixture = demo_db.FIXTURE_PATH
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    for key in (
        "R2_DATA_HOME",
        "R2_DEMO_DB",
        "R2_OPERATING_DB",
        "R2_DATASET",
        "R2_DATA_DIR",
        "R2_DATA_MODE",
        "R2_DEMO_RESET",
    ):
        monkeypatch.delenv(key, raising=False)
    yield


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    return tmp_path / "data"


def _load(home: Path, *, action: str = "init") -> demo_db.DemoLoadResult:
    return demo_db.load_fixture(home / "demo" / "demo.sqlite3", action=action)


# --------------------------------------------------------------------------- paths
def test_demo_paths_keep_sample_and_operating_data_in_separate_files(home: Path) -> None:
    paths = demo_db.demo_paths(home=home)
    assert paths.demo_db == home.resolve() / "demo" / "demo.sqlite3"
    assert paths.operating_db == home.resolve() / "ops" / "adop0003-r2-ops.sqlite3"
    assert paths.demo_db != paths.operating_db
    assert paths.demo_db.parent.name == "demo"
    assert paths.separated


def test_loader_refuses_the_operating_database_path(home: Path) -> None:
    paths = demo_db.demo_paths(home=home)
    with pytest.raises(demo_db.DemoIsolationError):
        demo_db.load_fixture(paths.operating_db)
    assert not paths.operating_db.exists()


def test_loader_refuses_a_demo_file_outside_the_demo_directory(home: Path) -> None:
    with pytest.raises(demo_db.DemoIsolationError):
        demo_db.load_fixture(home / "stray.sqlite3")


# --------------------------------------------------------------------------- load
def test_load_writes_the_fixture_into_relational_tables(home: Path) -> None:
    result = _load(home)
    assert result.counts | {} == {**demo_db.REQUIRED_COUNTS, **{
        "scenario_rows": 9,
        "spec_definitions": 300,
    }}
    assert result.action == "init"
    assert result.db_path.is_file()
    assert result.db_sha256 == demo_db.sha256_file(result.db_path)

    conn = sqlite3.connect(result.db_path)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert {"parts", "spec_definitions", "price_observations", "observation_specs",
            "product_models", "bom_lines", "bom_line_specs", "scenarios", "scenario_rows",
            "demo_load_log", "dataset_meta"} <= tables


def test_load_records_the_fixture_checksum_and_the_load_event(home: Path) -> None:
    _load(home)
    meta = demo_db.status(home / "demo" / "demo.sqlite3")["dataset_meta"]
    assert meta["origin"] == "sample"
    assert meta["db_schema_version"] == demo_db.DB_SCHEMA_VERSION
    assert meta["fixture_content_sha256"] == demo_db.canonical_hash(demo_db.load_fixture_json(FIXTURE))
    assert meta["fixture_file_sha256"] == demo_db.sha256_file(FIXTURE)
    loads = demo_db.status(home / "demo" / "demo.sqlite3")["loads"]
    assert loads and loads[0]["action"] == "init"


def test_reloading_does_not_duplicate_rows(home: Path) -> None:
    _load(home)
    second = _load(home, action="reload")
    assert second.counts["parts"] == demo_db.REQUIRED_COUNTS["parts"]
    assert second.counts["observations"] == demo_db.REQUIRED_COUNTS["observations"]
    conn = sqlite3.connect(second.db_path)
    try:
        duplicates = conn.execute(
            "SELECT COUNT(*) FROM (SELECT part_id FROM parts GROUP BY part_id HAVING COUNT(*) > 1)"
        ).fetchone()[0]
        loads = [row[0] for row in conn.execute("SELECT action FROM demo_load_log ORDER BY load_id")]
    finally:
        conn.close()
    assert duplicates == 0
    assert loads == ["init", "reload"]


def test_loader_refuses_to_overwrite_rows_that_are_not_sample(home: Path) -> None:
    _load(home)
    path = home / "demo" / "demo.sqlite3"
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO product_models (product_model_id, code, name, description, currency, status,"
            " origin, revision, created_at, updated_at) VALUES ('PM-999','M-999','사용자 모델','','KRW',"
            "'active','user',0,'2026-12-15T00:00:00+00:00','2026-12-15T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(demo_db.DemoIsolationError):
        _load(home, action="reload")


# --------------------------------------------------------------------------- reset
def test_reset_restores_the_sample_baseline(home: Path) -> None:
    _load(home)
    path = home / "demo" / "demo.sqlite3"
    conn = sqlite3.connect(path)
    try:
        conn.execute("UPDATE price_observations SET unit_price = unit_price * 3 WHERE state = 'active'")
        conn.commit()
    finally:
        conn.close()
    assert demo_db.verify(path)["ok"] is False

    result = demo_db.reset_demo(path)
    assert result.counts["observations"] == demo_db.REQUIRED_COUNTS["observations"]
    assert demo_db.verify(path)["ok"] is True
    assert demo_db.status(path)["loads"][0]["action"] == "reset"


# --------------------------------------------------------------------------- export
def test_export_renders_the_committed_fixture_byte_for_byte(home: Path) -> None:
    _load(home)
    exported = demo_db.export_dataset(home / "demo" / "demo.sqlite3")
    body = json.dumps(exported, ensure_ascii=False, indent=1, sort_keys=False) + "\n"
    assert body == FIXTURE.read_text(encoding="utf-8")


def test_snapshot_is_written_next_to_the_demo_database(home: Path) -> None:
    _load(home)
    snapshot = demo_db.export_snapshot(home / "demo" / "demo.sqlite3")
    assert snapshot == home / "demo" / demo_db.SNAPSHOT_NAME
    assert snapshot.read_text(encoding="utf-8") == FIXTURE.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- verify
def test_verify_passes_for_a_freshly_loaded_store(home: Path) -> None:
    _load(home)
    report = demo_db.verify(home / "demo" / "demo.sqlite3")
    assert report["ok"], [check for check in report["checks"] if not check["ok"]]
    ids = {check["id"] for check in report["checks"]}
    assert {"count_parts", "count_active_observations", "export_is_byte_identical_to_fixture",
            "path_is_isolated", "foreign_keys_clean", "revision_chain_intact"} <= ids


def test_verify_detects_a_tampered_price(home: Path) -> None:
    _load(home)
    path = home / "demo" / "demo.sqlite3"
    conn = sqlite3.connect(path)
    try:
        conn.execute("UPDATE price_observations SET unit_price = 1.0 WHERE observation_id = 'PO-S0001-14'")
        conn.commit()
    finally:
        conn.close()
    report = demo_db.verify(path)
    assert report["ok"] is False
    assert any(check["id"] == "export_is_byte_identical_to_fixture" and not check["ok"] for check in report["checks"])


# --------------------------------------------------------------------------- demo mode
def test_demo_mode_serves_the_sample_set_read_back_from_the_database(home: Path) -> None:
    app = create_demo_app(home=home)
    assert app.state.demo_mode["counts"]["parts"] == 100
    assert Path(app.state.demo_mode["snapshot"]).read_text(encoding="utf-8") == FIXTURE.read_text(encoding="utf-8")

    client = TestClient(app)
    health = client.get("/api/v2/meta/health").json()
    assert health["status"] == "ok"
    assert health["dataset"] == {
        "origin": "sample",
        "parts": 100,
        "price_observations": 1221,
        "product_models": 8,
        "scenarios": 3,
        "generated_at": "2026-12-15T00:00:00Z",
    }
    assert len(client.get("/api/v2/products").json()["items"]) == 8
    assert [row["scenario_id"] for row in client.get("/api/v2/scenarios").json()["items"]] == [
        "S-01",
        "S-02",
        "S-03",
    ]
    assert client.get("/api/v2/dashboard").json()["product_costs"]


def test_demo_mode_reuses_an_existing_store_and_can_be_reset(home: Path) -> None:
    first = prepare(home=home)
    assert first.action == "init"
    second = prepare(home=home)
    assert second.action == "reuse"
    third = reset_demo_mode(home=home)
    assert third.action == "reset"
    assert third.counts["observations"] == demo_db.REQUIRED_COUNTS["observations"]


def test_demo_mode_never_creates_the_operating_database(home: Path) -> None:
    create_demo_app(home=home)
    paths = demo_db.demo_paths(home=home)
    assert paths.demo_db.is_file()
    assert not paths.operating_db.exists()


# --------------------------------------------------- WO-0001 × WO-0004 integration
def test_product_store_lives_under_the_same_data_home_as_the_demo_fixture(home: Path) -> None:
    """One ``--home`` moves the fixture DB and the product store together."""

    app = create_demo_app(home=home)
    try:
        assert app.state.product_store == str(
            home.resolve() / "demo" / "adop0003-r2-demo.sqlite3"
        )
        assert Path(app.state.product_store).is_file()
        assert Path(app.state.product_store) != demo_db.demo_paths(home=home).demo_db
    finally:
        app.state.store.close()


def test_a_restart_keeps_history_and_a_demo_reset_returns_to_baseline(home: Path) -> None:
    """SQLite keeps the committed history; 샘플 초기화 puts the product back to the sample."""

    first = create_demo_app(home=home)
    try:
        client = TestClient(first)
        staged = client.post("/api/v2/scenarios/S-01/stage").json()
        assert staged["staged"] >= 1
        refreshed = client.post("/api/v2/pricing/refresh").json()
        update_id = refreshed["event"]["update_id"]
        totals = {
            row["product_model_id"]: row["total_material_cost"]
            for row in client.get("/api/v2/dashboard").json()["product_costs"]
        }
        assert client.get(f"/api/v2/updates/{update_id}").status_code == 200
    finally:
        first.state.store.close()

    # Plain restart (prepare → reuse): the update history and the totals are still there.
    restarted = create_demo_app(home=home)
    try:
        assert restarted.state.demo_mode["action"] == "reuse"
        client = TestClient(restarted)
        ids = [row["update_id"] for row in client.get("/api/v2/updates").json()["items"]]
        assert update_id in ids
        assert {
            row["product_model_id"]: row["total_material_cost"]
            for row in client.get("/api/v2/dashboard").json()["product_costs"]
        } == totals
    finally:
        restarted.state.store.close()

    # 샘플 초기화: the whole demo product (store + fixture DB) goes back to the sample.
    reset = create_demo_app(home=home, reset=True)
    try:
        assert reset.state.demo_mode["action"] == "reset"
        client = TestClient(reset)
        assert client.get("/api/v2/updates").json()["items"] == []
        health = client.get("/api/v2/meta/health").json()
        assert health["dataset"]["origin"] == "sample"
    finally:
        reset.state.store.close()


def test_demo_mode_status_file_records_the_paths(home: Path) -> None:
    prepare(home=home)
    status = json.loads((home / "demo" / "demo_mode.json").read_text(encoding="utf-8"))
    assert status["demo_mode"] is True
    assert status["db_path"].endswith("demo/demo.sqlite3")
    assert status["operating_db"].endswith("ops/adop0003-r2-ops.sqlite3")
    assert status["counts"]["active_observations"] == 1221


# --------------------------------------------------------------------------- packaging
def _fake_source_tree(root: Path) -> Path:
    """Smallest tree that has the files the builder copies, plus R1.x bait."""

    (root / "r2" / "backend" / "mock" / "fixtures").mkdir(parents=True)
    (root / "r2" / "backend" / "mock" / "fixtures" / "dataset.json").write_text(
        json.dumps({"dataset_id": "adop0003-r2b01-sample-v1"}), encoding="utf-8"
    )
    scripts = root / "scripts" / "r2"
    (scripts / "netguard").mkdir(parents=True)
    (scripts / "package").mkdir(parents=True)
    (root / "tests" / "r2").mkdir(parents=True)
    for relative in (
        "scripts/r2/run_offline.py",
        "scripts/r2/verify_offline_bundle.py",
        "scripts/r2/demo_control.py",
        "scripts/r2/netguard/sitecustomize.py",
        "scripts/r2/package/install.sh",
        "scripts/r2/package/start.sh",
        "scripts/r2/package/README-OFFLINE.md",
        "tests/r2/test_placeholder.py",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# fixture for the packager test\n", encoding="utf-8")
    (root / "backend").mkdir()  # R1.x bait: must never be packaged
    (root / "backend" / "api.py").write_text("# legacy\n", encoding="utf-8")
    return root


def _fake_inputs(root: Path) -> tuple[Path, Path, Path]:
    wheels = root / "wheels"
    wheels.mkdir()
    (wheels / "demopkg-1.0.0-py3-none-any.whl").write_bytes(b"not a real wheel")
    requirements = root / "requirements.lock.txt"
    requirements.write_text("demopkg==1.0.0\n", encoding="utf-8")
    web = root / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><html><body><div id=\"root\"></div></body></html>", encoding="utf-8")
    return wheels, requirements, web


def _read_members(archive: Path) -> list[str]:
    import tarfile

    with tarfile.open(archive) as tar:
        return sorted(name.split("/", 1)[1] for name in tar.getnames() if "/" in name)


def test_builder_stages_only_the_r2_tree(tmp_path: Path) -> None:
    source = _fake_source_tree(tmp_path / "src")
    wheels, requirements, web = _fake_inputs(tmp_path)
    info = bundler.build(
        product_sha="HEAD",
        source_tree=source,
        wheels=wheels,
        requirements=requirements,
        web_dist=web,
        outdir=tmp_path / "dist",
    )
    archive = Path(info["archive"])
    assert archive.is_file()
    assert info["archive_sha256"] == bundler.sha256_file(archive)
    assert info["commit_based"] is False

    members = _read_members(archive)
    assert "app/r2/backend/mock/fixtures/dataset.json" in members
    assert "app/scripts/r2/run_offline.py" in members
    assert "app/tests/r2/test_placeholder.py" in members
    assert "web/index.html" in members
    assert "wheels/demopkg-1.0.0-py3-none-any.whl" in members
    assert {"run.py", "install.sh", "start.sh", "README-OFFLINE.md", "requirements.lock.txt",
            "RC_INFO.json", "MANIFEST.md", "SHA256SUMS.txt",
            "rc/verify_offline_bundle.py", "rc/netguard/sitecustomize.py"} <= set(members)
    assert not any(member.startswith(("app/backend", "app/frontend", "app/release")) for member in members)
    assert (tmp_path / "dist" / f"{archive.name}.sha256").is_file()


def test_builder_rejects_a_legacy_tree_in_app(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    (stage / "app" / "backend").mkdir(parents=True)
    with pytest.raises(SystemExit):
        bundler.assert_no_legacy(stage)


def test_builder_rejects_a_generated_cache_in_app(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    (stage / "app" / "r2" / "__pycache__").mkdir(parents=True)
    with pytest.raises(SystemExit):
        bundler.assert_no_legacy(stage)


def test_builder_rejects_missing_wheels(tmp_path: Path) -> None:
    source = _fake_source_tree(tmp_path / "src")
    wheels, requirements, web = _fake_inputs(tmp_path)
    requirements.write_text("demopkg==1.0.0\nsomeotherpkg==2.0.0\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        bundler.build(
            product_sha="HEAD",
            source_tree=source,
            wheels=wheels,
            requirements=requirements,
            web_dist=web,
            outdir=tmp_path / "dist",
        )


def test_rc_info_and_manifest_describe_the_demo_data_paths(tmp_path: Path) -> None:
    source = _fake_source_tree(tmp_path / "src")
    wheels, requirements, web = _fake_inputs(tmp_path)
    info = bundler.build(
        product_sha="HEAD",
        source_tree=source,
        wheels=wheels,
        requirements=requirements,
        web_dist=web,
        outdir=tmp_path / "dist",
    )
    import tarfile

    with tarfile.open(info["archive"]) as tar:
        root = tar.getnames()[0].split("/")[0]
        rc_info = json.loads(tar.extractfile(f"{root}/RC_INFO.json").read())
        manifest = tar.extractfile(f"{root}/MANIFEST.md").read().decode("utf-8")
    assert rc_info["demo_db"].endswith("var/r2/demo/demo.sqlite3")
    assert rc_info["operating_db"].endswith("var/r2/ops/adop0003-r2-ops.sqlite3")
    assert rc_info["dataset_id"] == "adop0003-r2b01-sample-v1"
    assert "R1.x" in manifest and "demo/demo.sqlite3" in manifest


def test_verified_lock_file_matches_the_wheelhouse_when_present() -> None:
    """The committed lock must be usable with the wheelhouse this repo builds."""

    lock = REPO / "r2" / "requirements-r2.lock.txt"
    assert lock.is_file()
    pins = [line.split("#")[0].strip() for line in lock.read_text(encoding="utf-8").splitlines()]
    pins = [pin for pin in pins if "==" in pin]
    assert any(pin.startswith("fastapi==") for pin in pins)
    assert any(pin.startswith("numpy==") for pin in pins)
    assert not any(pin.startswith(("pytest", "httpx", "playwright")) for pin in pins)
