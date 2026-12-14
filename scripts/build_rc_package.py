#!/usr/bin/env python3
"""Build the ADOP0003 R1.0 RC closed-network package from a fixed product SHA.

What the archive contains (nothing is fetched from the network at build or run time
except the wheels that are bundled inside it):

    app/                 product tree at the candidate SHA (git archive, byte-identical)
    web/                 frontend/dist built from the same SHA
    wheels/              every cp312 linux_x86_64 runtime wheel, pinned
    requirements.lock.txt  fully pinned runtime set (no dev/test dependencies)
    server.py            launcher: API + built UI on one loopback origin
    install.sh start.sh  offline install / start scripts
    rc/                  closed-network smoke driver + network guard (verification tooling)
    RC_INFO.json         product SHA, build facts
    MANIFEST.md          package contents and how it was built
    SHA256SUMS.txt       checksum of every packaged file
    USER_MANUAL.md       operator manual

Usage:

    python3 scripts/build_rc_package.py \
        --sha 20e96fc8af5ed12cb0ef2cddc75813f50e07d953 \
        --wheels /path/to/wheels --requirements /path/to/requirements.lock.txt \
        --web-dist /path/to/frontend/dist --outdir /path/to/output

``--web-dist`` may be omitted when Node is available; the script then builds
``frontend/dist`` from the same SHA in a temporary worktree (npm ci --offline is not
assumed, so ``frontend/node_modules`` must already exist for the build host).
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

REPO = Path(__file__).resolve().parent.parent
VERSION = "R1.0-rc"
PLATFORM_TAG = "linux-x86_64-py312"


def run(command: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        command, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise SystemExit(f"command failed ({result.returncode}): {' '.join(command)}\n{result.stderr}")
    return result.stdout.strip()


def git(*args: str) -> str:
    return run(["git", *args], cwd=REPO)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_web(sha: str) -> Path:
    """Build frontend/dist from the candidate SHA in a throwaway worktree."""
    node = shutil.which("node")
    if node is None:
        raise SystemExit("--web-dist not given and node is not on PATH")
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("--web-dist not given and npm is not on PATH")
    worktree = Path(tempfile.mkdtemp(prefix="adop0003-rc-web-"))
    run(["git", "worktree", "add", "--detach", str(worktree), sha], cwd=REPO)
    try:
        modules = REPO / "frontend" / "node_modules"
        if not modules.is_dir():
            raise SystemExit("frontend/node_modules is missing; pass --web-dist instead")
        (worktree / "frontend" / "node_modules").symlink_to(modules)
        env = dict(os.environ)
        env["PATH"] = f"{Path(node).parent}:{env.get('PATH', '')}"
        run(["npm", "run", "build"], cwd=worktree / "frontend", env=env)
        target = Path(tempfile.mkdtemp(prefix="adop0003-rc-dist-")) / "dist"
        shutil.copytree(worktree / "frontend" / "dist", target)
        return target
    finally:
        run(["git", "worktree", "remove", "--force", str(worktree)], cwd=REPO)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the ADOP0003 R1.0 RC offline package")
    parser.add_argument("--sha", required=True, help="product candidate commit")
    parser.add_argument("--wheels", required=True, help="directory with the pinned cp312 wheels")
    parser.add_argument("--requirements", required=True, help="fully pinned requirements file")
    parser.add_argument("--web-dist", default="", help="prebuilt frontend/dist for the same SHA")
    parser.add_argument("--outdir", required=True, help="where the archive is written")
    parser.add_argument(
        "--verify-env",
        default="",
        help="optional virtualenv whose pip freeze must match --requirements",
    )
    args = parser.parse_args(argv)

    sha = git("rev-parse", args.sha)
    short = sha[:7]
    package_name = f"adop0003-amre-{VERSION}-{short}-{PLATFORM_TAG}"
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix="adop0003-rc-stage-"))
    stage = staging_root / package_name

    try:
        (stage / "app").mkdir(parents=True)
        archive = staging_root / "product.tar"
        with archive.open("wb") as handle:
            subprocess.run(
                ["git", "archive", "--format=tar", sha],
                cwd=str(REPO),
                stdout=handle,
                check=True,
            )
        with tarfile.open(archive) as tar:
            tar.extractall(stage / "app", filter="data")
        archive.unlink()

        web_dist = Path(args.web_dist).resolve() if args.web_dist else build_web(sha)
        if not (web_dist / "index.html").is_file():
            raise SystemExit(f"--web-dist has no index.html: {web_dist}")
        shutil.copytree(web_dist, stage / "web")

        wheels = Path(args.wheels).resolve()
        wheel_files = sorted(wheels.glob("*.whl"))
        if not wheel_files:
            raise SystemExit(f"no wheels in {wheels}")
        shutil.copytree(wheels, stage / "wheels")
        shutil.copy2(Path(args.requirements).resolve(), stage / "requirements.lock.txt")

        shutil.copy2(REPO / "scripts" / "offline_server.py", stage / "server.py")
        rc_dir = stage / "rc"
        (rc_dir / "netguard").mkdir(parents=True)
        shutil.copy2(REPO / "scripts" / "rc" / "rc_smoke.py", rc_dir / "rc_smoke.py")
        shutil.copy2(REPO / "scripts" / "rc" / "rc_ui_check.py", rc_dir / "rc_ui_check.py")
        shutil.copy2(REPO / "scripts" / "rc" / "socket_audit.py", rc_dir / "socket_audit.py")
        shutil.copy2(REPO / "scripts" / "rc" / "verify_offline.sh", rc_dir / "verify_offline.sh")
        os.chmod(rc_dir / "verify_offline.sh", 0o755)
        for name in ("rc_smoke.py", "rc_ui_check.py", "socket_audit.py"):
            os.chmod(rc_dir / name, 0o755)
        shutil.copy2(
            REPO / "scripts" / "rc" / "netguard" / "sitecustomize.py",
            rc_dir / "netguard" / "sitecustomize.py",
        )
        for name in ("install.sh", "start.sh", "README-OFFLINE.md"):
            shutil.copy2(REPO / "release" / "package" / name, stage / name)
        os.chmod(stage / "install.sh", 0o755)
        os.chmod(stage / "start.sh", 0o755)
        shutil.copy2(REPO / "release" / "USER_MANUAL.md", stage / "USER_MANUAL.md")

        if args.verify_env:
            frozen = run([f"{Path(args.verify_env).resolve()}/bin/python", "-m", "pip", "freeze"])
            expected = {
                line.split("==")[0].strip().lower().replace("_", "-")
                for line in Path(args.requirements).read_text(encoding="utf-8").splitlines()
                if "==" in line
            }
            actual = {
                line.split("==")[0].strip().lower().replace("_", "-")
                for line in frozen.splitlines()
                if "==" in line
            }
            if expected != actual:
                raise SystemExit(
                    f"requirements file and {args.verify_env} disagree: "
                    f"missing={sorted(expected - actual)} extra={sorted(actual - expected)}"
                )

        info = {
            "product": "ADOP0003 AMRE",
            "release": VERSION,
            "product_sha": sha,
            "product_short_sha": short,
            "package": f"{package_name}.tar.gz",
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "build_platform": f"{platform.system()} {platform.machine()} / CPython "
            f"{platform.python_version()}",
            "runtime_requirements": "CPython 3.12.x, Linux x86_64 (glibc), no network",
            "frontend_build": f"frontend/dist built from {sha}",
            "wheels": [wheel.name for wheel in wheel_files],
        }
        (stage / "RC_INFO.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        manifest_lines = [
            f"# ADOP0003 AMRE {VERSION} — package manifest",
            "",
            f"- Product SHA: `{sha}`",
            f"- Package: `{package_name}.tar.gz`",
            f"- Built: {info['built_at']} ({info['build_platform']})",
            f"- Runtime: {info['runtime_requirements']}",
            "",
            "## Contents",
            "",
            "| Path | What it is |",
            "| --- | --- |",
            "| `app/` | Product tree at the candidate SHA (`git archive`), unchanged |",
            "| `web/` | `frontend/dist` built from the same SHA |",
            f"| `wheels/` | {len(wheel_files)} runtime wheels, pinned in `requirements.lock.txt` |",
            "| `server.py` | Launcher: API + UI on one loopback origin (release tooling) |",
            "| `install.sh` / `start.sh` | Offline install / start |",
            "| `rc/` | Closed-network smoke driver, UI check, socket audit, network guard |",
            "| `USER_MANUAL.md` | Operator manual |",
            "",
            "## Build",
            "",
            "```",
            "python3 scripts/build_rc_package.py \\",
            f"    --sha {sha} \\",
            "    --wheels <wheels> --requirements <requirements.lock.txt> \\",
            "    --web-dist <frontend/dist> --outdir <outdir>",
            "```",
            "",
            "The product tree comes from `git archive`; only launcher/install/manual files are added,",
            "so `app/` can be compared file-by-file with the candidate commit.",
        ]
        (stage / "MANIFEST.md").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

        sums = []
        for path in sorted(stage.rglob("*")):
            if path.is_file() and path.name != "SHA256SUMS.txt":
                sums.append(f"{sha256(path)}  {path.relative_to(stage).as_posix()}")
        (stage / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

        archive_path = outdir / f"{package_name}.tar.gz"
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(stage, arcname=package_name)
        archive_sha = sha256(archive_path)
        (outdir / f"{package_name}.tar.gz.sha256").write_text(
            f"{archive_sha}  {archive_path.name}\n", encoding="utf-8"
        )

        print(f"package   {archive_path}")
        print(f"size      {archive_path.stat().st_size / (1024 * 1024):.1f} MiB")
        print(f"sha256    {archive_sha}")
        print(f"files     {len(sums)}")
        print(f"product   {sha}")
        return 0
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
