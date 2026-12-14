#!/usr/bin/env python3
"""Generate or verify docs/architecture/CONTRACT_MANIFEST.json.

The manifest pins the exact contract artifacts of the contract revision in force. Any
edit to a contract file, the OpenAPI spec or a shared fixture requires an intentional
manifest refresh, which is part of the change procedure in CONTRACT_LOCK.md.

``contract_version`` is the wire version the API reports (unchanged since R1.0);
``contract_revision`` names the additive revision currently pinned (R1.1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.contracts.version import (  # noqa: E402
    CONTRACT_REVISION,
    CONTRACT_VERSION,
    OPENAPI_VERSION,
    SCHEMA_VERSION,
)

MANIFEST = ROOT / "docs" / "architecture" / "CONTRACT_MANIFEST.json"

CONTRACT_FILES = sorted(
    [path for path in (ROOT / "backend" / "core" / "contracts").glob("*.py") if path.name != "__pycache__"]
) + [
    ROOT / "docs" / "architecture" / "API_SPEC.json",
    ROOT / "samples" / "mock_fixtures" / "fixtures.json",
    ROOT / "samples" / "mock_fixtures" / "r11_fixtures.json",
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build() -> dict:
    entries = {
        str(path.relative_to(ROOT)): digest(path)
        for path in CONTRACT_FILES
        if path.is_file()
    }
    aggregate = hashlib.sha256(
        "\n".join(f"{name}:{hash_}" for name, hash_ in sorted(entries.items())).encode("utf-8")
    ).hexdigest()
    return {
        "contract_version": CONTRACT_VERSION,
        "contract_revision": CONTRACT_REVISION,
        "schema_version": SCHEMA_VERSION,
        "openapi_version": OPENAPI_VERSION,
        "aggregate_sha256": aggregate,
        "files": entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify instead of writing")
    args = parser.parse_args()

    current = build()
    if args.check:
        if not MANIFEST.is_file():
            print("CONTRACT_MANIFEST.json is missing")
            return 1
        recorded = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if recorded != current:
            print("CONTRACT_MANIFEST.json is stale — run python3 scripts/contract_manifest.py")
            recorded_files = recorded.get("files", {})
            for name, hash_ in current["files"].items():
                if recorded_files.get(name) != hash_:
                    print(f"  changed: {name}")
            for name in set(recorded_files) - set(current["files"]):
                print(f"  removed: {name}")
            return 1
        print(f"manifest OK ({len(current['files'])} files, {current['aggregate_sha256'][:16]}…)")
        return 0

    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {MANIFEST.relative_to(ROOT)} ({len(current['files'])} files)")
    print(f"aggregate {current['aggregate_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
