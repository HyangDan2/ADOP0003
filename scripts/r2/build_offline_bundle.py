#!/usr/bin/env python3
"""ADOP0003 R2 B0.1 — build the Linux offline (closed-network) bundle.

R2-only packaging script (WO-R2-B01-0004 §3–§4, reusable method R-07). The R1.x
release tooling in ``scripts/`` is reused as a *method* only and is not modified;
nothing here imports or copies an R1.x product module.

The archive holds exactly what a closed network needs:

    app/r2/            R2 product tree at the pinned commit
    app/scripts/r2/    R2 operator scripts (demo control, launcher, this builder)
    app/tests/r2/      R2 test suite (runs where pytest is available on the host)
    web/               r2/frontend/dist built from the same commit
    wheels/            every cp312 linux_x86_64 runtime wheel, pinned
    requirements.lock.txt
    run.py             launcher: demo DB + API + prebuilt UI on one loopback origin
    install.sh start.sh README-OFFLINE.md
    rc/                offline verification driver + network guard
    RC_INFO.json MANIFEST.md SHA256SUMS.txt

R1.x trees (``backend/``, ``frontend/``, ``tests/modules``, ``release/``, ``samples/``)
are never copied: the product and its data must stay separate (CO-0005 §1).

Usage::

    python3 scripts/r2/build_offline_bundle.py \\
        --sha HEAD \\
        --wheels var/r2/wheels --requirements r2/requirements-r2.lock.txt \\
        --web-dist r2/frontend/dist --outdir var/r2/dist

``--sha`` defaults to ``HEAD``; the commit must already contain this script, so the
normal order is: commit → build → verify. ``--source-tree`` stages an uncommitted
working tree for dry runs and marks the package as such.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RELEASE = "R2 B0.1"
PLATFORM_TAG = f"{sys.platform.replace('linux', 'linux')}-{platform.machine().replace('amd64', 'x86_64')}-py{sys.version_info[0]}{sys.version_info[1]}"
APP_PATHS = ("r2", "scripts/r2", "tests/r2")
LEGACY_PATHS = ("backend", "frontend", "release", "samples", "tests/modules", "docs")
IGNORE = ("__pycache__", "node_modules", "dist", ".pytest_cache", ".mypy_cache")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(command, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"command failed ({result.returncode}): {' '.join(command)}\n{result.stderr}")
    return result.stdout.strip()


def git(*args: str) -> str:
    return run(["git", *args], cwd=REPO)


def package_name(product_sha: str, platform_tag: str = PLATFORM_TAG) -> str:
    return f"adop0003-r2-b01-{product_sha[:7]}-{platform_tag}"


def _copy_tree(source: Path, target: Path) -> None:
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns(*IGNORE),
        ignore_dangling_symlinks=True,
    )


def stage_app_from_commit(product_sha: str, app_dir: Path) -> None:
    """``git archive`` the R2 subtrees only — byte-identical to the commit."""

    app_dir.mkdir(parents=True, exist_ok=True)
    archive = app_dir.parent / "r2-app.tar"
    with archive.open("wb") as handle:
        subprocess.run(
            ["git", "archive", "--format=tar", product_sha, *APP_PATHS],
            cwd=str(REPO),
            stdout=handle,
            check=True,
        )
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        for name in names:
            top = name.split("/")[0]
            if top in {"backend", "frontend", "release", "samples", "docs"}:
                raise SystemExit(f"refusing to package a legacy R1.x path: {name}")
        tar.extractall(app_dir, filter="data")
    archive.unlink()


def stage_app_from_tree(source_root: Path, app_dir: Path) -> None:
    app_dir.mkdir(parents=True, exist_ok=True)
    for relative in APP_PATHS:
        source = source_root / relative
        if not source.is_dir():
            raise SystemExit(f"--source-tree has no {relative}")
        target = app_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_tree(source, target)


def assert_no_legacy(stage: Path) -> list[str]:
    """Fail the build if an R1.x tree or a generated UI/cache sneaked in."""

    problems: list[str] = []
    app_dir = stage / "app"
    for legacy in LEGACY_PATHS:
        if (app_dir / legacy).exists():
            problems.append(f"legacy R1.x path packaged: app/{legacy}")
    for path in app_dir.rglob("*"):
        name = path.name
        if name in ("node_modules", "__pycache__", ".pytest_cache"):
            problems.append(f"generated/cache path packaged: {path.relative_to(stage)}")
        if path.is_dir() and path.name == "dist" and path.parent.name == "frontend":
            problems.append(f"frontend build output packaged inside app/: {path.relative_to(stage)}")
    if problems:
        raise SystemExit("bundle contents rejected:\n  " + "\n  ".join(sorted(set(problems))))
    return []


def demodb_canonical_hash(fixture: Path) -> str:
    """Content hash of the fixture payload (order-independent), matching the demo DB."""

    payload = json.loads(fixture.read_text(encoding="utf-8"))
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _requirement_names(path: Path) -> list[str]:
    names: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        names.append(line.split("==")[0].strip().lower().replace("_", "-"))
    return names


def _wheel_provides(wheel_name: str) -> str:
    return wheel_name.split("-")[0].lower().replace("_", "-")


def check_wheels(wheels_dir: Path, requirements: Path) -> list[Path]:
    wheel_files = sorted(wheels_dir.glob("*.whl"))
    if not wheel_files:
        raise SystemExit(f"no wheels in {wheels_dir}")
    provided = {_wheel_provides(wheel.name) for wheel in wheel_files}
    missing = [name for name in _requirement_names(requirements) if name not in provided]
    if missing:
        raise SystemExit(f"wheels missing for requirements: {missing}")
    return wheel_files


def write_manifest(stage: Path, info: dict) -> None:
    lines = [
        f"# ADOP0003 {RELEASE} — Linux offline bundle (demo mode)",
        "",
        f"- Product SHA: `{info['product_sha']}`" + ("" if info["commit_based"] else " (working tree — dry run)"),
        f"- Package: `{info['package']}.tar.gz`",
        f"- Built: {info['built_at']} ({info['build_platform']})",
        f"- Runtime: {info['runtime_requirements']}",
        f"- Sample dataset: `{info['dataset_id']}` · fixture file sha256 `{info['fixture_file_sha256']}`"
        f" · fixture content sha256 `{info['fixture_content_sha256']}`",
        "",
        "## Contents",
        "",
        "| Path | What it is |",
        "| --- | --- |",
        "| `app/r2/` | R2 B0.1 product tree at the pinned commit (`git archive`), unchanged |",
        "| `app/scripts/r2/` | R2 operator scripts: demo data control, offline launcher, builder |",
        "| `app/tests/r2/` | R2 test suite (needs pytest on the host; not bundled) |",
        "| `web/` | `r2/frontend/dist` built from the same commit |",
        f"| `wheels/` | {info['wheel_count']} runtime wheels, pinned in `requirements.lock.txt` |",
        "| `run.py` | Launcher: demo DB + API + prebuilt UI on one loopback origin |",
        "| `install.sh` / `start.sh` | Offline install (`pip --no-index`) / start |",
        "| `rc/` | Offline verification driver + closed-network guard |",
        "| `README-OFFLINE.md` | Korean operator guide |",
        "",
        "## Deliberately absent",
        "",
        "R1.x trees (`backend/`, `frontend/`, `tests/modules`, `release/`, `samples/`, root `docs/`)",
        "are not packaged: R2 B0.1 keeps its program and data directories separate from R1.x",
        "(CO-0005 §1, WO-R2-B01-0004 §4). The build fails if any of them appears in `app/`.",
        "",
        "## Data paths",
        "",
        f"- demo DB (합성 fixture): `<package>/var/r2/demo/demo.sqlite3`",
        "- product demo store (SQLite 영속화): `<package>/var/r2/demo/adop0003-r2-demo.sqlite3`",
        "- operating DB: `<package>/var/r2/ops/adop0003-r2-ops.sqlite3` (demo mode never opens or creates it)",
        "",
        "## Build",
        "",
        "```",
        "python3 scripts/r2/build_offline_bundle.py \\",
        f"    --sha {info['product_sha']} \\",
        "    --wheels <wheels> --requirements r2/requirements-r2.lock.txt \\",
        "    --web-dist r2/frontend/dist --outdir var/r2/dist",
        "```",
        "",
        "## Verify",
        "",
        "```",
        "python3 rc/verify_offline_bundle.py --archive <archive.tar.gz> --evidence <dir>",
        "```",
        "",
        "The verifier unpacks into a clean directory, checks `SHA256SUMS.txt`, installs with",
        "`PIP_NO_INDEX` and dead proxies, starts the server under `rc/netguard` (non-loopback",
        "connections refused and logged), and records health, demo-mode, price-update/restore,",
        "reset and socket-audit results as `verify-report.json`.",
    ]
    (stage / "MANIFEST.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_sums(stage: Path) -> int:
    lines = []
    for path in sorted(stage.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS.txt":
            lines.append(f"{sha256_file(path)}  {path.relative_to(stage).as_posix()}")
    (stage / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def build(
    *,
    product_sha: str = "HEAD",
    wheels: Path,
    requirements: Path,
    web_dist: Path | None,
    outdir: Path,
    source_tree: Path | None = None,
    platform_tag: str = PLATFORM_TAG,
    keep_staging: bool = False,
) -> dict:
    commit_based = source_tree is None
    sha = git("rev-parse", product_sha) if commit_based else git("rev-parse", "HEAD")
    if not commit_based:
        dirty = bool(git("status", "--porcelain"))
        sha = f"{sha}{'-dirty' if dirty else ''}"
    short = sha[:7]
    name = package_name(sha, platform_tag)
    outdir = Path(outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix="adop0003-r2-stage-"))
    stage = staging_root / name
    try:
        stage.mkdir()
        app_dir = stage / "app"
        if commit_based:
            stage_app_from_commit(product_sha, app_dir)
        else:
            stage_app_from_tree(Path(source_tree).resolve(), app_dir)  # type: ignore[arg-type]
        assert_no_legacy(stage)

        if web_dist is None:
            raise SystemExit("--web-dist is required (build r2/frontend/dist first)")
        web_dist = Path(web_dist).resolve()
        if not (web_dist / "index.html").is_file():
            raise SystemExit(f"--web-dist has no index.html: {web_dist}")
        shutil.copytree(web_dist, stage / "web")

        wheels = Path(wheels).resolve()
        requirements = Path(requirements).resolve()
        wheel_files = check_wheels(wheels, requirements)
        shutil.copytree(wheels, stage / "wheels")
        shutil.copy2(requirements, stage / "requirements.lock.txt")

        scripts = app_dir / "scripts" / "r2"
        shutil.copy2(scripts / "run_offline.py", stage / "run.py")
        rc_dir = stage / "rc"
        (rc_dir / "netguard").mkdir(parents=True)
        shutil.copy2(scripts / "verify_offline_bundle.py", rc_dir / "verify_offline_bundle.py")
        shutil.copy2(scripts / "netguard" / "sitecustomize.py", rc_dir / "netguard" / "sitecustomize.py")
        for name_ in ("install.sh", "start.sh", "README-OFFLINE.md"):
            shutil.copy2(scripts / "package" / name_, stage / name_)
        os.chmod(stage / "install.sh", 0o755)
        os.chmod(stage / "start.sh", 0o755)
        os.chmod(rc_dir / "verify_offline_bundle.py", 0o755)
        shutil.copy2(scripts / "demo_control.py", rc_dir / "demo_control.py")

        fixture = app_dir / "r2" / "backend" / "mock" / "fixtures" / "dataset.json"
        fixture_payload = json.loads(fixture.read_text(encoding="utf-8"))
        info = {
            "product": "ADOP0003 — Cost Intelligence & Adaptive Pricing Engine",
            "release": RELEASE,
            "product_sha": sha,
            "product_short_sha": short,
            "commit_based": commit_based,
            "package": name,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "build_platform": f"{platform.system()} {platform.machine()} / CPython {platform.python_version()}",
            "runtime_requirements": "CPython 3.12.x, Linux x86_64 (glibc), no network",
            "mode": "demo (synthetic data loaded into the demo database)",
            "demo_db": "var/r2/demo/demo.sqlite3",
            "demo_store": "var/r2/demo/adop0003-r2-demo.sqlite3",
            "operating_db": "var/r2/ops/adop0003-r2-ops.sqlite3",
            "dataset_id": fixture_payload["dataset_id"],
            "fixture_file_sha256": sha256_file(fixture),
            "fixture_content_sha256": demodb_canonical_hash(fixture),
            "app_paths": list(APP_PATHS),
            "excluded_legacy_paths": list(LEGACY_PATHS),
            "allowed_reuse": "R-07 method only (own R2 scripts, R1.x files unmodified)",
            "wheel_count": len(wheel_files),
            "wheels": [wheel.name for wheel in wheel_files],
            "requirements": requirements.name,
            "verification": "python3 rc/verify_offline_bundle.py --archive <archive> --evidence <dir>",
        }
        (stage / "RC_INFO.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        write_manifest(stage, info)
        file_count = write_sums(stage)

        archive_path = outdir / f"{name}.tar.gz"
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(stage, arcname=name)
        archive_sha = sha256_file(archive_path)
        (outdir / f"{name}.tar.gz.sha256").write_text(
            f"{archive_sha}  {archive_path.name}\n", encoding="utf-8"
        )
        info.update(
            {
                "archive": str(archive_path),
                "archive_sha256": archive_sha,
                "archive_bytes": archive_path.stat().st_size,
                "files": file_count,
                "stage": str(stage) if keep_staging else "",
            }
        )
        return info
    finally:
        if keep_staging:
            print(f"staging kept: {stage}")
        else:
            shutil.rmtree(staging_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the ADOP0003 R2 B0.1 Linux offline bundle")
    parser.add_argument("--sha", default="HEAD", help="product commit (default HEAD)")
    parser.add_argument("--source-tree", default="", help="stage this working tree instead of a commit (dry run)")
    parser.add_argument("--wheels", required=True, help="directory with cp312 linux wheels")
    parser.add_argument("--requirements", required=True, help="pinned runtime requirements file")
    parser.add_argument("--web-dist", required=True, help="r2/frontend/dist built from the same commit")
    parser.add_argument("--outdir", required=True, help="where the archive is written")
    parser.add_argument("--platform-tag", default=PLATFORM_TAG)
    parser.add_argument("--keep-staging", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the build facts as JSON")
    args = parser.parse_args(argv)

    info = build(
        product_sha=args.sha,
        wheels=Path(args.wheels),
        requirements=Path(args.requirements),
        web_dist=Path(args.web_dist),
        outdir=Path(args.outdir),
        source_tree=Path(args.source_tree) if args.source_tree else None,
        platform_tag=args.platform_tag,
        keep_staging=args.keep_staging,
    )
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    print(f"package   {info['archive']}")
    print(f"size      {info['archive_bytes'] / (1024 * 1024):.1f} MiB")
    print(f"sha256    {info['archive_sha256']}")
    print(f"files     {info['files']}")
    print(f"product   {info['product_sha']}")
    print(f"dataset   {info['dataset_id']} (fixture file {info['fixture_file_sha256'][:16]}…)")
    print(f"wheels    {info['wheel_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
