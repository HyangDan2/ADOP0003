#!/usr/bin/env python3
"""Export docs/architecture/API_SPEC.json from the FastAPI app (deterministic)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.contracts.openapi import DEFAULT_SPEC_PATH, write_spec  # noqa: E402


def main() -> int:
    target = write_spec(DEFAULT_SPEC_PATH)
    print(f"wrote {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
