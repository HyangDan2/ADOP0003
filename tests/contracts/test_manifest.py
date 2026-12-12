"""The manifest pins the exact R1.0 artifacts; a stale manifest fails the lock."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_contract_manifest_matches_current_files() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/contract_manifest.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_manifest_lists_every_contract_module() -> None:
    import json

    manifest = json.loads(
        (ROOT / "docs" / "architecture" / "CONTRACT_MANIFEST.json").read_text(encoding="utf-8")
    )
    files = manifest["files"]
    for name in (
        "backend/core/contracts/entities.py",
        "backend/core/contracts/dto.py",
        "backend/core/contracts/protocols.py",
        "backend/core/contracts/errors.py",
        "backend/core/contracts/enums.py",
        "backend/core/contracts/ids.py",
        "backend/core/contracts/version.py",
        "docs/architecture/API_SPEC.json",
        "samples/mock_fixtures/fixtures.json",
    ):
        assert name in files, name
    assert len(manifest["aggregate_sha256"]) == 64
