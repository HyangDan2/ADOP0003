#!/usr/bin/env python3
"""Export the R2 B0.1 OpenAPI 3.1 document (deterministic).

The frozen contract is what Gate A freezes; this file is its machine-readable
form for the Acting PO's review and for the frontend type check.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from r2.backend.api.app import create_app  # noqa: E402

SPEC_PATH = ROOT / "r2" / "docs" / "openapi-r2-b01.json"


def build_spec() -> dict:
    app = create_app(serve_ui=False)
    spec = app.openapi()
    spec["info"]["version"] = "R2 B0.1"
    spec["info"]["x-contract-version"] = "ADOP0003-R2-B01-CONTRACT-1"
    return spec


def main() -> int:
    spec = build_spec()
    SPEC_PATH.parent.mkdir(parents=True, exist_ok=True)
    SPEC_PATH.write_text(
        json.dumps(spec, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"wrote {SPEC_PATH.relative_to(ROOT)} ({len(spec['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
